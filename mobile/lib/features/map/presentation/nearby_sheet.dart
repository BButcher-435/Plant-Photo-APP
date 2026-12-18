/// "Burada keşfedilebilir" and "Son gözlemler" of the discovery map
/// (SCREENS.md S06 bottom sheet).
///
/// `near` is the user's resolution-6 cell when "near me" is on, else the
/// cell of the map centre (a viewport is not personal data). Nothing here
/// asks for location; the cell is never shown as text.
library;

import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/h3/h3_providers.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:circuif/core/location/nearby.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/map/domain/map_models.dart';
import 'package:circuif/features/map/map_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:intl/intl.dart';
import 'package:latlong2/latlong.dart';
import 'package:material_ui/material_ui.dart';

/// `GET /map/discoverable` for a cell (the server's current month).
final mapDiscoverableProvider = FutureProvider.autoDispose
    .family<DiscoverableOut, NearCell>(
      (ref, near) => ref.watch(mapRepositoryProvider).discoverable(near),
    );

/// `GET /map/recent` for a cell.
final mapRecentProvider = FutureProvider.autoDispose
    .family<RecentObservationsOut, NearCell>(
      (ref, near) => ref.watch(mapRepositoryProvider).recent(near),
    );

/// Opens the sheet for the map centre [centre].
Future<void> showNearbySheet(BuildContext context, LatLng centre) =>
    showCircuifBottomSheet<void>(
      context,
      builder: (sheetContext) => SizedBox(
        height: MediaQuery.sizeOf(sheetContext).height * 0.7,
        child: NearbySheet(
          centre: centre,
          onOpen: (route) {
            Navigator.of(sheetContext).pop();
            unawaited(context.push(route));
          },
        ),
      ),
    );

/// The two tabs of the sheet.
class NearbySheet extends ConsumerStatefulWidget {
  /// Creates the sheet for the map centre [centre].
  const NearbySheet({super.key, required this.centre, required this.onOpen});

  /// Centre of the visible map.
  final LatLng centre;

  /// Opens a route (species or observation) after closing the sheet.
  final ValueChanged<String> onOpen;

  @override
  ConsumerState<NearbySheet> createState() => _NearbySheetState();
}

class _NearbySheetState extends ConsumerState<NearbySheet> {
  NearCell? _near;
  bool _fromViewport = false;
  bool _farFromViewport = false;
  bool _resolved = false;

  NearCell? get _viewportCell => NearCell.forPoint(
    widget.centre.latitude,
    widget.centre.longitude,
    ref.read(h3ServiceProvider),
  );

  @override
  void initState() {
    super.initState();
    unawaited(_resolve());
  }

  Future<void> _resolve() async {
    final own = await ref.read(nearbyProvider.notifier).current();
    if (!mounted) {
      return;
    }
    final viewport = _viewportCell;
    final h3 = ref.read(h3ServiceProvider);
    setState(() {
      _resolved = true;
      if (own != null) {
        _near = own;
        _fromViewport = false;
        _farFromViewport =
            viewport != null &&
            !h3.gridDisk(own.value, 1).contains(viewport.value);
      } else {
        _near = viewport;
        _fromViewport = true;
      }
    });
  }

  void _useViewport() {
    setState(() {
      _near = _viewportCell;
      _farFromViewport = false;
    });
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final near = _near;
    return DefaultTabController(
      length: 2,
      child: Column(
        key: const ValueKey('map.sheet'),
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          TabBar(
            tabs: [
              Tab(
                key: const ValueKey('map.sheet.discoverable'),
                text: l10n.nearbyDiscoverableTab,
              ),
              Tab(
                key: const ValueKey('map.sheet.recent'),
                text: l10n.nearbyRecentTab,
              ),
            ],
          ),
          if (_resolved && _fromViewport && near != null)
            Padding(
              padding: const EdgeInsets.only(top: CircuifSpacing.sm),
              child: Text(
                l10n.nearbyViewportNotice,
                key: const ValueKey('map.sheet.viewportNotice'),
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ),
          if (_farFromViewport)
            Align(
              alignment: Alignment.centerLeft,
              child: SelectChip(
                key: const ValueKey('map.sheet.useViewport'),
                label: l10n.nearbyUseViewport,
                icon: Icons.center_focus_strong_rounded,
                selected: false,
                onSelected: (_) => _useViewport(),
              ),
            ),
          Expanded(
            child: !_resolved
                ? const Center(child: CircularProgressIndicator())
                : near == null
                ? EmptyView(
                    key: const ValueKey('map.sheet.unsupported'),
                    title: l10n.nearbyUnsupported,
                  )
                : TabBarView(
                    children: [
                      _DiscoverableList(near: near, onOpen: widget.onOpen),
                      _RecentList(near: near, onOpen: widget.onOpen),
                    ],
                  ),
          ),
        ],
      ),
    );
  }
}

class _DiscoverableList extends ConsumerWidget {
  const _DiscoverableList({required this.near, required this.onOpen});

  final NearCell near;
  final ValueChanged<String> onOpen;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final provider = mapDiscoverableProvider(near);
    return ref
        .watch(provider)
        .when(
          loading: () => const Center(child: CircularProgressIndicator()),
          error: (error, _) => Center(
            child: InlineErrorRow(
              key: const ValueKey('map.sheet.discoverable.error'),
              message: problemMessage(l10n, error),
              retryKey: const ValueKey('map.sheet.discoverable.retry'),
              onRetry: () => ref.invalidate(provider),
            ),
          ),
          data: (answer) {
            if (answer.items.isEmpty) {
              return EmptyView(
                key: const ValueKey('map.sheet.discoverable.empty'),
                title: l10n.nearbyDiscoverableEmpty,
              );
            }
            final month = DateFormat.MMMM('tr')
                .format(DateTime.utc(2026, answer.month.clamp(1, 12)));
            return ListView(
              key: const ValueKey('map.sheet.discoverable.list'),
              children: [
                Padding(
                  padding: const EdgeInsets.symmetric(
                    vertical: CircuifSpacing.sm,
                  ),
                  child: Text(
                    l10n.nearbyDiscoverableHeader(month),
                    style: theme.textTheme.titleSmall,
                  ),
                ),
                for (final item in answer.items)
                  ListTile(
                    key: ValueKey('map.sheet.species.${item.species.id}'),
                    contentPadding: EdgeInsets.zero,
                    title: Text(item.species.displayName),
                    subtitle: item.nearbyObservations > 0
                        ? Text(
                            l10n.nearbyNearbyObservations(
                              item.nearbyObservations,
                            ),
                          )
                        : null,
                    trailing: Wrap(
                      spacing: CircuifSpacing.xs,
                      children: [
                        if (item.species.isEndemic) const EndemicChip(),
                        if (item.species.isProtected) const ProtectedChip(),
                        if (item.inHabitat == true)
                          InfoChip(label: l10n.nearbyInHabitat),
                      ],
                    ),
                    onTap: () =>
                        onOpen(AppRoutes.speciesDetail(item.species.id)),
                  ),
              ],
            );
          },
        );
  }
}

class _RecentList extends ConsumerWidget {
  const _RecentList({required this.near, required this.onOpen});

  final NearCell near;
  final ValueChanged<String> onOpen;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final provider = mapRecentProvider(near);
    final now = ref.read(clockProvider).now();
    return ref
        .watch(provider)
        .when(
          loading: () => const Center(child: CircularProgressIndicator()),
          error: (error, _) => Center(
            child: InlineErrorRow(
              key: const ValueKey('map.sheet.recent.error'),
              message: problemMessage(l10n, error),
              retryKey: const ValueKey('map.sheet.recent.retry'),
              onRetry: () => ref.invalidate(provider),
            ),
          ),
          data: (answer) {
            if (answer.items.isEmpty) {
              return EmptyView(
                key: const ValueKey('map.sheet.recent.empty'),
                title: l10n.nearbyRecentEmpty,
              );
            }
            return ListView(
              key: const ValueKey('map.sheet.recent.list'),
              children: [
                for (final item in answer.items)
                  ListTile(
                    key: ValueKey('map.sheet.recent.${item.observationId}'),
                    contentPadding: EdgeInsets.zero,
                    leading: SizedBox.square(
                      dimension: 48,
                      child: RemoteImage(
                        url: item.media.thumbUrl,
                        borderRadius: CircuifRadii.smAll,
                        categoryCode: item.species.categoryCode,
                      ),
                    ),
                    title: Text(item.species.displayName),
                    subtitle: Text(
                      [
                        item.user?.displayName ??
                            item.user?.username ??
                            l10n.commonAnonymousUser,
                        formatRelativeTime(
                          l10n,
                          item.verifiedAt ?? item.observedAt,
                          now,
                        ),
                      ].join(' · '),
                    ),
                    onTap: () =>
                        onOpen(AppRoutes.observationDetail(item.observationId)),
                  ),
              ],
            );
          },
        );
  }
}
