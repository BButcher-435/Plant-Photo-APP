/// S10 species encyclopedia.
library;

import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/encyclopedia/presentation/encyclopedia_state.dart';
import 'package:circuif/features/encyclopedia/presentation/species_widgets.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Browse and search the encyclopedia: search field (350 ms debounce, at
/// least 2 letters or digits), category chips with "Tümü" first, "Endemik"
/// and "Koruma altında" filters, species cards opening S11.
///
/// Keys: `species.screen`, `species.search`, `species.searchHint`,
/// `species.category.<code|all>`, `species.filter.endemic`,
/// `species.filter.protected`, `species.item.<id>`,
/// `species.iridescent.<id>`, `species.empty`.
class SpeciesScreen extends ConsumerStatefulWidget {
  /// Creates the screen.
  const SpeciesScreen({super.key});

  /// Search debounce.
  static const Duration debounce = Duration(milliseconds: 350);

  @override
  ConsumerState<SpeciesScreen> createState() => _SpeciesScreenState();
}

class _SpeciesScreenState extends ConsumerState<SpeciesScreen> {
  final TextEditingController _search = TextEditingController();
  Timer? _debounce;
  String _text = '';
  String? _query;
  String? _category;
  bool _endemic = false;
  bool _protected = false;

  @override
  void dispose() {
    _debounce?.cancel();
    _search.dispose();
    super.dispose();
  }

  void _onChanged(String text) {
    _debounce?.cancel();
    setState(() => _text = text);
    _debounce = Timer(SpeciesScreen.debounce, () {
      if (!mounted) {
        return;
      }
      final trimmed = text.trim();
      setState(() => _query = isSearchable(trimmed) ? trimmed : null);
    });
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final categories =
        ref.watch(speciesCategoriesProvider).value ?? const <CategoryOut>[];
    final filter = (
      q: _query,
      category: _category,
      endemic: _endemic,
      protected: _protected,
    );
    final showHint = _text.trim().isNotEmpty && !isSearchable(_text.trim());
    String categoryName(String code) {
      for (final c in categories) {
        if (c.code == code) {
          return c.nameTr;
        }
      }
      return code;
    }

    return Scaffold(
      key: const ValueKey('species.screen'),
      appBar: AppBar(title: Text(l10n.socialSpeciesTitle)),
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(
              CircuifSpacing.lg,
              CircuifSpacing.sm,
              CircuifSpacing.lg,
              0,
            ),
            child: TextField(
              key: const ValueKey('species.search'),
              controller: _search,
              onChanged: _onChanged,
              textInputAction: TextInputAction.search,
              decoration: InputDecoration(
                hintText: l10n.socialSpeciesSearchHint,
                prefixIcon: const Icon(Icons.search_rounded),
              ),
            ),
          ),
          if (showHint)
            Padding(
              padding: const EdgeInsets.symmetric(
                horizontal: CircuifSpacing.lg,
                vertical: CircuifSpacing.xs,
              ),
              child: Align(
                alignment: AlignmentDirectional.centerStart,
                child: Text(
                  l10n.socialSpeciesSearchMin,
                  key: const ValueKey('species.searchHint'),
                  style: theme.textTheme.bodySmall,
                ),
              ),
            ),
          SizedBox(
            height: 56,
            child: ListView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(
                horizontal: CircuifSpacing.lg,
                vertical: CircuifSpacing.sm,
              ),
              children: [
                SelectChip(
                  key: const ValueKey('species.category.all'),
                  label: l10n.socialSpeciesAll,
                  selected: _category == null,
                  onSelected: (_) => setState(() => _category = null),
                ),
                for (final c in categories) ...[
                  const SizedBox(width: CircuifSpacing.sm),
                  SelectChip(
                    key: ValueKey('species.category.${c.code}'),
                    label: c.nameTr,
                    icon: CircuifColors.categoryIcon(c.code),
                    selected: _category == c.code,
                    onSelected: (_) => setState(() => _category = c.code),
                  ),
                ],
              ],
            ),
          ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.lg),
            child: Row(
              children: [
                SelectChip(
                  key: const ValueKey('species.filter.endemic'),
                  label: l10n.socialSpeciesEndemic,
                  selected: _endemic,
                  onSelected: (value) => setState(() => _endemic = value),
                ),
                const SizedBox(width: CircuifSpacing.sm),
                SelectChip(
                  key: const ValueKey('species.filter.protected'),
                  label: l10n.socialSpeciesProtected,
                  selected: _protected,
                  onSelected: (value) => setState(() => _protected = value),
                ),
              ],
            ),
          ),
          Expanded(
            child: PagedListView<SpeciesSummary>(
              provider: speciesPagerProvider(filter),
              keyPrefix: 'species',
              padding: const EdgeInsets.all(CircuifSpacing.md),
              separator: const SizedBox(height: CircuifSpacing.sm),
              errorMessage: (context, error) =>
                  error is ProblemException &&
                      error.code == 'invalid_search_query'
                  ? l10n.socialSpeciesSearchMin
                  : problemMessage(l10n, error),
              empty: EmptyView(
                key: const ValueKey('species.empty'),
                icon: Icons.local_florist_outlined,
                message: _query == null
                    ? l10n.socialSpeciesEmptyBrowse
                    : l10n.socialSpeciesEmptySearch(_query!),
              ),
              itemBuilder: (context, species) => _SpeciesCard(
                species: species,
                categoryName: categoryName(species.categoryCode),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _SpeciesCard extends StatelessWidget {
  const _SpeciesCard({required this.species, required this.categoryName});

  final SpeciesSummary species;
  final String categoryName;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final special = species.isEndemic || species.isProtected;
    final card = CircuifCard(
      key: ValueKey('species.item.${species.id}'),
      padding: const EdgeInsets.all(CircuifSpacing.sm),
      onTap: () => context.push(AppRoutes.speciesDetail(species.id)),
      child: Row(
        children: [
          RemoteImage(
            url: species.coverImageUrl,
            width: 80,
            height: 80,
            categoryCode: species.categoryCode,
            borderRadius: BorderRadius.circular(CircuifRadii.sm),
          ),
          const SizedBox(width: CircuifSpacing.md),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  species.commonNameTr ?? species.scientificName,
                  style: theme.textTheme.titleSmall,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
                ScientificName(
                  species.scientificName,
                  style: theme.textTheme.bodySmall,
                ),
                Text(categoryName, style: theme.textTheme.labelSmall),
                const SizedBox(height: CircuifSpacing.xs),
                Wrap(
                  spacing: CircuifSpacing.xs,
                  runSpacing: CircuifSpacing.xs,
                  children: speciesChips(
                    l10n,
                    endemic: species.isEndemic,
                    protected: species.isProtected,
                    iucn: species.iucnStatus,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
    return special
        ? IridescentBorder(
            key: ValueKey('species.iridescent.${species.id}'),
            child: card,
          )
        : card;
  }
}
