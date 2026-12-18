/// S06 discovery map: heatmap, points and clusters of the viewport with
/// filters, legend, attribution and a list alternative.
library;

import 'dart:async';

import 'package:circuif/app/nav_actions.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/map/application/map_controller.dart';
import 'package:circuif/features/map/domain/map_models.dart';
import 'package:circuif/features/map/domain/map_viewport.dart';
import 'package:circuif/features/map/presentation/map_filter_bar.dart';
import 'package:circuif/features/map/presentation/map_layers.dart';
import 'package:circuif/features/map/presentation/map_list_view.dart';
import 'package:circuif/features/map/presentation/map_sheets.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:latlong2/latlong.dart';
import 'package:material_ui/material_ui.dart';

/// The viewport of [camera] (rotation is disabled on this map). The
/// longitudes are not clamped, so a view across the antimeridian is
/// detected by [MapViewport.tooWide].
MapViewport viewportOfCamera(MapCamera camera) {
  final worldWidth = camera.getWorldWidthAtZoom();
  final lonWidth = worldWidth <= 0
      ? 360.0
      : camera.nonRotatedSize.width * 360 / worldWidth;
  final bounds = camera.visibleBounds;
  final centre = camera.center.longitude;
  return MapViewport(
    west: centre - lonWidth / 2,
    south: bounds.south,
    east: centre + lonWidth / 2,
    north: bounds.north,
    zoom: camera.zoom,
  );
}

/// Tab root "Harita" (S06).
class MapScreen extends ConsumerStatefulWidget {
  /// Creates the screen.
  const MapScreen({super.key});

  /// Initial camera: Turkey at zoom 5 (no device location is used).
  static const LatLng turkey = LatLng(39, 35);

  /// Zoom of [turkey].
  static const double turkeyZoom = 5;

  @override
  ConsumerState<MapScreen> createState() => _MapScreenState();
}

class _MapScreenState extends ConsumerState<MapScreen> {
  final MapController _map = MapController();
  bool _ready = false;
  bool _showList = false;
  HeatmapCellOut? _tappedCell;

  @override
  void dispose() {
    _map.dispose();
    super.dispose();
  }

  MapViewController get _controller => ref.read(mapControllerProvider.notifier);

  void _onCamera(MapCamera camera, {bool gesture = false}) {
    if (camera.nonRotatedSize == MapCamera.kImpossibleSize ||
        camera.nonRotatedSize.width <= 0) {
      return;
    }
    if (gesture && _tappedCell != null) {
      setState(() => _tappedCell = null);
    }
    _controller.onCameraChanged(viewportOfCamera(camera));
  }

  void _onMapTap(TapPosition position, LatLng point) {
    final heatmap = ref.read(mapControllerProvider).heatmap;
    if (heatmap == null || !_ready) {
      setState(() => _tappedCell = null);
      return;
    }
    final camera = _map.camera;
    HeatmapCellOut? hit;
    var best = double.infinity;
    for (final cell in heatmap.cells) {
      final centre = camera.latLngToScreenOffset(
        LatLng(cell.center.latitude, cell.center.longitude),
      );
      final distance = (centre - position.relative!).distance;
      final radius = cellRadiusPx(
        heatmap.resolution,
        cell.center.latitude,
        camera.zoom,
      );
      if (distance <= radius && distance < best) {
        best = distance;
        hit = cell;
      }
    }
    setState(() => _tappedCell = hit);
  }

  void _zoomOnCluster(MapClusterOut cluster) {
    if (!_ready) {
      return;
    }
    final zoom = (_map.camera.zoom + 2).clamp(0.0, 18.0);
    _map.move(LatLng(cluster.center.latitude, cluster.center.longitude), zoom);
    _onCamera(_map.camera);
  }

  void _fitTurkey() {
    if (!_ready) {
      return;
    }
    _map.move(MapScreen.turkey, MapScreen.turkeyZoom);
    _onCamera(_map.camera);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final state = ref.watch(mapControllerProvider);
    ref.listen<int>(
      mapControllerProvider.select((s) => s.fitTurkeyRequests),
      (previous, next) => _fitTurkey(),
    );
    final split = splitObservations(state.observations);
    final heatmap = state.heatmap;
    return Scaffold(
      key: const ValueKey('map.screen'),
      appBar: AppBar(
        title: Text(l10n.commonMapTitle),
        actions: [
          IconButton(
            key: const ValueKey('map.legendButton'),
            tooltip: l10n.mapLegendButton,
            icon: const Icon(Icons.info_outline_rounded),
            onPressed: () => showMapLegend(context),
          ),
          IconButton(
            key: const ValueKey('map.listToggle'),
            tooltip: _showList ? l10n.mapMapShow : l10n.mapListShow,
            icon: Icon(
              _showList ? Icons.map_outlined : Icons.view_list_rounded,
            ),
            onPressed: () => setState(() => _showList = !_showList),
          ),
          const NavSpeciesAction(),
          const NavNotificationsAction(),
        ],
      ),
      body: Column(
        children: [
          MapFilterBar(state: state),
          SizedBox(
            height: 3,
            child: state.loading
                ? const LinearProgressIndicator(key: ValueKey('map.loading'))
                : null,
          ),
          _Notices(state: state),
          Expanded(
            child: IndexedStack(
              index: _showList ? 1 : 0,
              children: [
                Stack(
                  children: [
                    FlutterMap(
                      key: const ValueKey('map.view'),
                      mapController: _map,
                      options: MapOptions(
                        initialCenter: MapScreen.turkey,
                        initialZoom: MapScreen.turkeyZoom,
                        minZoom: 2,
                        maxZoom: 18,
                        interactionOptions: const InteractionOptions(
                          flags: InteractiveFlag.all & ~InteractiveFlag.rotate,
                        ),
                        onMapReady: () {
                          _ready = true;
                          _onCamera(_map.camera);
                        },
                        onPositionChanged: (camera, hasGesture) =>
                            _onCamera(camera, gesture: hasGesture),
                        onTap: _onMapTap,
                      ),
                      children: [
                        const DiscoveryTileLayer(),
                        if (heatmap != null)
                          HeatmapCellsLayer(heatmap: heatmap),
                        ObservationAreasLayer(
                          points: split.areas,
                          onTap: (point) => showMapPointCard(context, point),
                        ),
                        PointMarkersLayer(
                          points: split.exact,
                          clusters: split.clusters,
                          onPointTap: (point) =>
                              showMapPointCard(context, point),
                          onClusterTap: _zoomOnCluster,
                        ),
                        const DiscoveryMapAttribution(),
                      ],
                    ),
                    if (_tappedCell != null)
                      Positioned(
                        top: CircuifSpacing.md,
                        left: CircuifSpacing.lg,
                        right: CircuifSpacing.lg,
                        child: _CellTooltip(
                          count: _tappedCell!.count,
                          onClose: () => setState(() => _tappedCell = null),
                        ),
                      ),
                    if (state.loaded &&
                        state.isEmpty &&
                        !state.loading &&
                        !state.zoomIn)
                      Positioned(
                        left: CircuifSpacing.lg,
                        right: CircuifSpacing.lg,
                        bottom: CircuifSpacing.x4l,
                        child: _MapBanner(
                          key: const ValueKey('map.empty'),
                          icon: Icons.travel_explore_rounded,
                          text: l10n.mapEmpty,
                        ),
                      ),
                  ],
                ),
                MapListView(
                  state: state,
                  onCluster: (cluster) {
                    setState(() => _showList = false);
                    _zoomOnCluster(cluster);
                  },
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _Notices extends ConsumerWidget {
  const _Notices({required this.state});

  final MapViewState state;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final children = <Widget>[];
    if (state.pointsSuppressed) {
      children.add(
        _MapBanner(
          key: const ValueKey('map.sensitiveInfo'),
          icon: Icons.shield_outlined,
          text: l10n.mapSensitiveInfo,
        ),
      );
    }
    final until = state.rateLimitedUntil;
    if (until != null) {
      final now = ref.read(clockProvider).now();
      final seconds = until.difference(now).inSeconds.clamp(1, 3600);
      children.add(
        _MapBanner(
          key: const ValueKey('map.rateLimited'),
          icon: Icons.hourglass_top_rounded,
          text: rateLimitedMessage(l10n, seconds),
        ),
      );
    }
    if (state.zoomIn) {
      children.add(
        _MapBanner(
          key: const ValueKey('map.zoomIn'),
          icon: Icons.zoom_in_rounded,
          text: l10n.mapZoomIn,
        ),
      );
    }
    final error = state.error;
    if (error != null) {
      children.add(
        InlineErrorRow(
          key: const ValueKey('map.error'),
          message: problemMessage(l10n, error),
          retryKey: const ValueKey('map.error.retry'),
          onRetry: () =>
              unawaited(ref.read(mapControllerProvider.notifier).refresh()),
        ),
      );
    }
    if (children.isEmpty) {
      return const SizedBox.shrink();
    }
    return Padding(
      padding: const EdgeInsets.fromLTRB(
        CircuifSpacing.lg,
        CircuifSpacing.xs,
        CircuifSpacing.lg,
        CircuifSpacing.xs,
      ),
      child: Column(
        children: [
          for (final child in children)
            Padding(
              padding: const EdgeInsets.only(bottom: CircuifSpacing.xs),
              child: child,
            ),
        ],
      ),
    );
  }
}

class _MapBanner extends StatelessWidget {
  const _MapBanner({super.key, required this.icon, required this.text});

  final IconData icon;
  final String text;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Material(
      color: theme.colorScheme.surfaceContainerHighest.withValues(alpha: 0.95),
      borderRadius: CircuifRadii.mdAll,
      child: Padding(
        padding: const EdgeInsets.symmetric(
          horizontal: CircuifSpacing.md,
          vertical: CircuifSpacing.sm,
        ),
        child: Row(
          children: [
            Icon(icon, size: 20, color: theme.colorScheme.primary),
            const SizedBox(width: CircuifSpacing.sm),
            Expanded(child: Text(text, style: theme.textTheme.bodyMedium)),
          ],
        ),
      ),
    );
  }
}

class _CellTooltip extends StatelessWidget {
  const _CellTooltip({required this.count, required this.onClose});

  final int count;
  final VoidCallback onClose;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    return Material(
      key: const ValueKey('map.cellTooltip'),
      elevation: 2,
      color: theme.colorScheme.surface.withValues(alpha: 0.95),
      borderRadius: CircuifRadii.mdAll,
      child: Padding(
        padding: const EdgeInsets.only(left: CircuifSpacing.md),
        child: Row(
          children: [
            Icon(Icons.blur_on_rounded, color: theme.colorScheme.primary),
            const SizedBox(width: CircuifSpacing.sm),
            Expanded(
              child: Text(
                l10n.mapCellTooltip(count),
                style: theme.textTheme.bodyMedium,
              ),
            ),
            IconButton(
              tooltip: l10n.commonClose,
              icon: const Icon(Icons.close_rounded),
              onPressed: onClose,
            ),
          ],
        ),
      ),
    );
  }
}
