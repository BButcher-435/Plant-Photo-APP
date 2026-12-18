/// S08 my observations.
library;

import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/l10n/enum_labels.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/observations/observations_providers.dart';
import 'package:circuif/features/observations/presentation/observation_sync.dart';
import 'package:circuif/features/observations/presentation/observation_widgets.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Own observations, newest first, per status filter (`null`: all).
final myObservationsProvider = NotifierProvider.autoDispose
    .family<
      CursorPager<ObservationOut>,
      PagedState<ObservationOut>,
      ObservationStatus?
    >(
      (status) => CursorPager<ObservationOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(observationRepositoryProvider);
          return (cursor) => repo.mine(status: status, cursor: cursor);
        },
        idOf: (o) => o.id,
      ),
    );

/// Interval of the automatic refresh while items are pending/processing.
const Duration myObservationsRefreshInterval = Duration(seconds: 15);

/// Longest automatic refresh period.
const Duration myObservationsRefreshLimit = Duration(minutes: 10);

const List<ObservationStatus?> _filters = [
  null,
  ObservationStatus.pending,
  ObservationStatus.processing,
  ObservationStatus.expertReview,
  ObservationStatus.verified,
  ObservationStatus.rejected,
];

/// S08: filter chips, the paged list, swipe to delete and an automatic
/// refresh of page 1 every 15 s while a loaded item is still changing.
class MyObservationsScreen extends ConsumerStatefulWidget {
  /// Creates the screen.
  const MyObservationsScreen({super.key});

  @override
  ConsumerState<MyObservationsScreen> createState() =>
      _MyObservationsScreenState();
}

class _MyObservationsScreenState extends ConsumerState<MyObservationsScreen> {
  ObservationStatus? _filter;
  Timer? _timer;
  int _ticks = 0;
  bool _refreshing = false;

  @override
  void initState() {
    super.initState();
    _timer = Timer.periodic(myObservationsRefreshInterval, (_) => _tick());
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  bool get _visible {
    final route = ModalRoute.of(context);
    final lifecycle = WidgetsBinding.instance.lifecycleState;
    return (route?.isCurrent ?? true) &&
        (lifecycle == null || lifecycle == AppLifecycleState.resumed);
  }

  Future<void> _tick() async {
    _ticks++;
    if (_ticks * myObservationsRefreshInterval.inSeconds >
        myObservationsRefreshLimit.inSeconds) {
      _timer?.cancel();
      return;
    }
    if (!mounted || !_visible || _refreshing) {
      return;
    }
    final provider = myObservationsProvider(_filter);
    final items = ref.read(provider).items;
    if (!items.any((o) => isTransientStatus(o.status))) {
      return;
    }
    _refreshing = true;
    try {
      final page = await ref
          .read(observationRepositoryProvider)
          .mine(status: _filter);
      if (!mounted) {
        return;
      }
      final pager = ref.read(provider.notifier);
      final known = {for (final o in ref.read(provider).items) o.id};
      for (final o in page.items.reversed) {
        if (known.contains(o.id)) {
          pager.updateItem(o);
        } else {
          pager.prepend(o);
        }
      }
    } on ApiException {
      return;
    } finally {
      _refreshing = false;
    }
  }

  void _setFilter(ObservationStatus? status) {
    if (status == _filter) {
      return;
    }
    setState(() => _filter = status);
  }

  Future<void> _open(ObservationOut o) async {
    await context.push(AppRoutes.observationDetail(o.id));
  }

  Future<bool> _confirmDelete(ObservationOut o) async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await showConfirmDialog(
      context,
      message: l10n.captureDeleteConfirm,
      confirmLabel: l10n.commonDelete,
      destructive: true,
    );
    if (!confirmed || !mounted) {
      return false;
    }
    try {
      await ref.read(observationRepositoryProvider).delete(o.id);
    } on ProblemException catch (e) {
      if (e.code != 'observation_not_found' && mounted) {
        showAppSnackBar(context, problemMessage(l10n, e), isError: true);
        return false;
      }
    } on ApiException catch (e) {
      if (mounted) {
        showAppSnackBar(context, problemMessage(l10n, e), isError: true);
      }
      return false;
    }
    if (mounted) {
      ref
          .read(observationChangesProvider.notifier)
          .emit(ObservationDeleted(o.id));
      showAppSnackBar(context, l10n.captureDeleted);
    }
    return true;
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final provider = myObservationsProvider(_filter);
    ref.listen(observationChangesProvider, (previous, change) {
      final pager = ref.read(provider.notifier);
      switch (change) {
        case ObservationDeleted(:final id):
          pager.removeWhere((o) => o.id == id);
        case ObservationUpdated(:final observation):
          pager.updateItem(observation);
        case null:
          break;
      }
    });
    return Scaffold(
      key: const ValueKey('myObs.screen'),
      appBar: AppBar(title: Text(l10n.captureMyObsTitle)),
      body: Column(
        children: [
          SizedBox(
            height: 60,
            child: ListView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(
                horizontal: CircuifSpacing.lg,
              ),
              children: [
                for (final status in _filters)
                  Padding(
                    padding: const EdgeInsets.only(right: CircuifSpacing.sm),
                    child: SelectChip(
                      key: ValueKey('myObs.filter.${status?.wire ?? 'all'}'),
                      label: status == null
                          ? l10n.captureMyObsAll
                          : observationStatusLabel(l10n, status),
                      selected: _filter == status,
                      onSelected: (_) => _setFilter(status),
                    ),
                  ),
              ],
            ),
          ),
          Expanded(
            child: PagedListView<ObservationOut>(
              key: ValueKey('myObs.list.${_filter?.wire ?? 'all'}'),
              provider: provider,
              keyPrefix: 'myObs',
              padding: const EdgeInsets.symmetric(
                horizontal: CircuifSpacing.lg,
                vertical: CircuifSpacing.sm,
              ),
              separator: const SizedBox(height: CircuifSpacing.sm),
              empty: _filter == null
                  ? EmptyView(
                      key: const ValueKey('myObs.empty'),
                      message: l10n.captureMyObsEmpty,
                      actionLabel: l10n.captureTitle,
                      onAction: () => context.go(AppRoutes.capture),
                    )
                  : EmptyView(
                      key: const ValueKey('myObs.emptyFilter'),
                      icon: Icons.filter_alt_off_outlined,
                      message: l10n.captureMyObsEmptyFilter,
                    ),
              itemBuilder: (context, o) => Dismissible(
                key: ValueKey('myObs.delete.${o.id}'),
                direction: DismissDirection.endToStart,
                background: Container(
                  alignment: Alignment.centerRight,
                  padding: const EdgeInsets.only(right: CircuifSpacing.xl),
                  decoration: BoxDecoration(
                    color: Theme.of(context).colorScheme.errorContainer,
                    borderRadius: CircuifRadii.mdAll,
                  ),
                  child: Icon(
                    Icons.delete_outline_rounded,
                    color: Theme.of(context).colorScheme.onErrorContainer,
                  ),
                ),
                confirmDismiss: (_) => _confirmDelete(o),
                child: _ObservationRow(observation: o, onTap: () => _open(o)),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _ObservationRow extends ConsumerWidget {
  const _ObservationRow({required this.observation, required this.onTap});

  final ObservationOut observation;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final o = observation;
    final theme = Theme.of(context);
    final now = ref.watch(clockProvider).now();
    return CircuifCard(
      key: ValueKey('myObs.item.${o.id}'),
      onTap: onTap,
      padding: const EdgeInsets.all(CircuifSpacing.sm),
      child: Row(
        children: [
          RemoteImage(
            url: o.media.thumbUrl,
            width: 64,
            height: 64,
            borderRadius: CircuifRadii.smAll,
            categoryCode: o.categoryCode,
          ),
          const SizedBox(width: CircuifSpacing.md),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  observationSpeciesTitle(l10n, o),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.titleSmall,
                ),
                const SizedBox(height: CircuifSpacing.xs),
                Row(
                  children: [
                    ObservationStatusChip(status: o.status),
                    if (o.visibility != ContentVisibility.public) ...[
                      const SizedBox(width: CircuifSpacing.sm),
                      Icon(
                        o.visibility == ContentVisibility.private
                            ? Icons.lock_outline_rounded
                            : Icons.group_outlined,
                        size: 18,
                        semanticLabel: l10n.captureNotPublic,
                      ),
                    ],
                  ],
                ),
                const SizedBox(height: CircuifSpacing.xs),
                Text(
                  formatRelativeTime(l10n, o.observedAt, now),
                  style: theme.textTheme.bodySmall,
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
