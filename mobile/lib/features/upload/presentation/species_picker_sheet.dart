/// S26 species picker (modal bottom sheet), used by S07 and the expert
/// panel.
library;

import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Debounce of the search field.
const Duration speciesSearchDebounce = Duration(milliseconds: 350);

/// Whether [text] switches the picker to search mode (at least 2 letters or
/// digits after trimming).
bool isSpeciesSearchText(String text) =>
    RegExp(r'[\p{L}\p{N}]', unicode: true).allMatches(text.trim()).length >= 2;

/// Opens the species picker and resolves to the chosen species, or `null`
/// when dismissed.
///
/// [initialCategory] preselects a category chip. [categoryLock] limits the
/// chips to these categories (no "Tümü"; the first one, or
/// [initialCategory] when it is in the lock, is preselected) and hides
/// results of other categories.
Future<SpeciesSummary?> showSpeciesPicker(
  BuildContext context, {
  String? initialCategory,
  List<String>? categoryLock,
}) => showCircuifBottomSheet<SpeciesSummary>(
  context,
  builder: (context) => SizedBox(
    height: MediaQuery.sizeOf(context).height * 0.85,
    child: SpeciesPicker(
      initialCategory: initialCategory,
      categoryLock: categoryLock,
    ),
  ),
);

/// The picker body: search field, category chips and the result list.
/// Pops the route with the tapped [SpeciesSummary].
class SpeciesPicker extends ConsumerStatefulWidget {
  /// Creates the picker.
  const SpeciesPicker({super.key, this.initialCategory, this.categoryLock});

  /// Preselected category.
  final String? initialCategory;

  /// Allowed categories (expert specialties), or `null` for all.
  final List<String>? categoryLock;

  @override
  ConsumerState<SpeciesPicker> createState() => _SpeciesPickerState();
}

class _SpeciesPickerState extends ConsumerState<SpeciesPicker> {
  final TextEditingController _search = TextEditingController();
  final ScrollController _scroll = ScrollController();
  Timer? _debounce;
  String? _category;
  String _query = '';
  List<SpeciesSummary> _items = const [];
  String? _nextCursor;
  bool _loading = false;
  bool _loadingMore = false;
  Object? _error;
  int _generation = 0;

  List<String>? get _lock {
    final lock = widget.categoryLock;
    return lock == null || lock.isEmpty ? null : lock;
  }

  @override
  void initState() {
    super.initState();
    final lock = _lock;
    final initial = widget.initialCategory;
    _category = lock == null
        ? initial
        : (initial != null && lock.contains(initial) ? initial : lock.first);
    _scroll.addListener(_onScroll);
    unawaited(_load());
  }

  @override
  void dispose() {
    _debounce?.cancel();
    _search.dispose();
    _scroll.dispose();
    super.dispose();
  }

  bool get _searchMode => isSpeciesSearchText(_query);

  void _onQueryChanged(String text) {
    _debounce?.cancel();
    _debounce = Timer(speciesSearchDebounce, () {
      final before = _searchMode;
      _query = text;
      if (_searchMode || before) {
        unawaited(_load());
      }
    });
  }

  void _selectCategory(String? code) {
    if (code == _category) {
      return;
    }
    setState(() => _category = code);
    unawaited(_load());
  }

  void _onScroll() {
    if (!_scroll.hasClients || _searchMode) {
      return;
    }
    if (_scroll.position.extentAfter < 300) {
      unawaited(_loadMore());
    }
  }

  Future<void> _load() async {
    final generation = ++_generation;
    setState(() {
      _loading = true;
      _error = null;
      _items = const [];
      _nextCursor = null;
    });
    final repo = ref.read(speciesRepositoryProvider);
    try {
      final page = _searchMode
          ? await repo.list(
              SpeciesQuery(q: _query.trim(), category: _category),
              limit: 50,
            )
          : await repo.list(SpeciesQuery(category: _category));
      if (!mounted || generation != _generation) {
        return;
      }
      setState(() {
        _loading = false;
        _items = page.items;
        _nextCursor = _searchMode ? null : page.nextCursor;
      });
    } on ApiException catch (e) {
      if (!mounted || generation != _generation) {
        return;
      }
      setState(() {
        _loading = false;
        _error = e;
      });
    }
  }

  Future<void> _loadMore() async {
    final cursor = _nextCursor;
    if (cursor == null || _loading || _loadingMore || _error != null) {
      return;
    }
    final generation = _generation;
    setState(() => _loadingMore = true);
    try {
      final page = await ref
          .read(speciesRepositoryProvider)
          .list(SpeciesQuery(category: _category), cursor: cursor);
      if (!mounted || generation != _generation) {
        return;
      }
      final seen = {for (final s in _items) s.id};
      setState(() {
        _loadingMore = false;
        _items = [
          ..._items,
          for (final s in page.items)
            if (!seen.contains(s.id)) s,
        ];
        _nextCursor = page.nextCursor;
      });
    } on ApiException {
      if (mounted && generation == _generation) {
        setState(() => _loadingMore = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final categories = ref.watch(speciesCategoriesProvider).value ?? const [];
    final lock = _lock;
    final chips = [
      for (final c in categories)
        if (lock == null || lock.contains(c.code)) c,
    ];
    final visible = [
      for (final s in _items)
        if (lock == null || lock.contains(s.categoryCode)) s,
    ];
    return Column(
      key: const ValueKey('speciesPicker.sheet'),
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.symmetric(vertical: CircuifSpacing.sm),
          child: Text(
            l10n.captureSpeciesPickerTitle,
            style: Theme.of(context).textTheme.titleMedium,
          ),
        ),
        TextField(
          key: const ValueKey('speciesPicker.search'),
          controller: _search,
          onChanged: _onQueryChanged,
          textInputAction: TextInputAction.search,
          decoration: InputDecoration(
            hintText: l10n.captureSpeciesPickerSearchHint,
            prefixIcon: const Icon(Icons.search_rounded),
          ),
        ),
        const SizedBox(height: CircuifSpacing.sm),
        SizedBox(
          height: 56,
          child: ListView(
            scrollDirection: Axis.horizontal,
            children: [
              if (lock == null)
                Padding(
                  padding: const EdgeInsets.only(right: CircuifSpacing.sm),
                  child: SelectChip(
                    key: const ValueKey('speciesPicker.category.all'),
                    label: l10n.captureSpeciesPickerAll,
                    selected: _category == null,
                    onSelected: (_) => _selectCategory(null),
                  ),
                ),
              for (final c in chips)
                Padding(
                  padding: const EdgeInsets.only(right: CircuifSpacing.sm),
                  child: SelectChip(
                    key: ValueKey('speciesPicker.category.${c.code}'),
                    label: c.nameTr,
                    selected: _category == c.code,
                    onSelected: (_) => _selectCategory(c.code),
                  ),
                ),
            ],
          ),
        ),
        Expanded(child: _body(context, l10n, visible)),
      ],
    );
  }

  Widget _body(
    BuildContext context,
    AppLocalizations l10n,
    List<SpeciesSummary> visible,
  ) {
    if (_loading) {
      return const LoadingView(key: ValueKey('speciesPicker.loading'));
    }
    final error = _error;
    if (error != null) {
      return ErrorView(
        key: const ValueKey('speciesPicker.error'),
        message: problemMessage(l10n, error),
        retryKey: const ValueKey('speciesPicker.error.retry'),
        onRetry: isRetryable(error) ? _load : null,
      );
    }
    if (visible.isEmpty) {
      return EmptyView(
        key: const ValueKey('speciesPicker.empty'),
        icon: Icons.search_off_rounded,
        message: l10n.captureSpeciesPickerEmpty,
      );
    }
    return ListView.builder(
      controller: _scroll,
      itemCount: visible.length + (_loadingMore ? 1 : 0),
      itemBuilder: (context, index) {
        if (index >= visible.length) {
          return const Padding(
            padding: EdgeInsets.all(CircuifSpacing.md),
            child: Center(child: CircularProgressIndicator()),
          );
        }
        return _SpeciesRow(species: visible[index]);
      },
    );
  }
}

class _SpeciesRow extends StatelessWidget {
  const _SpeciesRow({required this.species});

  final SpeciesSummary species;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final special = species.isEndemic || species.isProtected;
    final thumb = RemoteImage(
      url: species.coverImageUrl,
      width: 48,
      height: 48,
      borderRadius: CircuifRadii.smAll,
      categoryCode: species.categoryCode,
    );
    return ListTile(
      key: ValueKey('speciesPicker.item.${species.id}'),
      contentPadding: EdgeInsets.zero,
      leading: special
          ? IridescentBorder(
              key: ValueKey('speciesPicker.iridescent.${species.id}'),
              radius: CircuifRadii.sm,
              child: thumb,
            )
          : thumb,
      title: Text(
        species.displayName,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
      ),
      subtitle: species.commonNameTr == null
          ? null
          : ScientificName(species.scientificName),
      trailing: IconButton(
        key: ValueKey('speciesPicker.info.${species.id}'),
        tooltip: l10n.captureSpeciesInfo,
        icon: const Icon(Icons.info_outline_rounded),
        onPressed: () => context.push(AppRoutes.speciesDetail(species.id)),
      ),
      onTap: () => Navigator.of(context).pop(species),
    );
  }
}
