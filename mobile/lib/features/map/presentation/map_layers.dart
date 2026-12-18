/// Layers of the discovery map: tiles, heatmap cells, observation areas,
/// point and cluster markers, and the tile attribution.
///
/// Cells are drawn as their H3 hexagons (boundaries computed on the device
/// from the cell ids the API returns, DESIGN_SYSTEM.md 2.8 and 2.10). When
/// a cell has no boundary (the native H3 library could not be loaded) it
/// falls back to a circle around the API's cell centre with the average
/// H3 radius of its resolution. Generalized observations are areas, never
/// pins.
library;

import 'dart:math' as math;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/h3/h3_providers.dart';
import 'package:circuif/core/h3/h3_service.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/map/domain/map_models.dart';
import 'package:circuif/features/map/domain/map_viewport.dart';
import 'package:circuif/features/map/map_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:latlong2/latlong.dart';
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

/// Smallest drawn radius of a heatmap cell in pixels.
const double minCellRadiusPx = 7;

/// Smallest drawn radius of an observation area in pixels.
const double minAreaRadiusPx = 11;

/// Largest drawn radius of an observation area in pixels.
const double maxAreaRadiusPx = 400;

/// The on-screen radius of a cell of [resolution] at [latitude] for
/// [zoom], at least [minPx].
double cellRadiusPx(
  int resolution,
  double latitude,
  double zoom, {
  double minPx = minCellRadiusPx,
}) => math.max(
  cellRadiusMeters(resolution) / metersPerPixel(latitude, zoom),
  minPx,
);

/// Resolution of a generalized map point's cell: the second character of
/// the H3 index is its resolution in hexadecimal; 7 when unknown.
int pointCellResolution(MapPointOut point) {
  final cell = point.cell;
  if (cell == null || cell.length < 2) {
    return 7;
  }
  return int.tryParse(cell[1], radix: 16) ?? 7;
}

/// Raster tiles of `MAP_TILE_URL`, or nothing when tiles are disabled.
class DiscoveryTileLayer extends ConsumerWidget {
  /// Creates the layer.
  const DiscoveryTileLayer({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (!ref.watch(mapTilesEnabledProvider)) {
      return const SizedBox.shrink();
    }
    return TileLayer(
      urlTemplate: Env.mapTileUrl,
      userAgentPackageName: 'org.circuif.circuif',
    );
  }
}

/// The boundaries of [cells] from [h3], or `null` when any cell has none
/// (then every cell is drawn as a circle).
List<List<LatLng>>? cellBoundaries(H3Service h3, Iterable<String> cells) {
  final boundaries = <List<LatLng>>[];
  for (final cell in cells) {
    final boundary = h3.cellToBoundary(cell);
    if (boundary == null || boundary.length < 3) {
      return null;
    }
    boundaries.add(boundary);
  }
  return boundaries;
}

/// Whether [point] lies inside [polygon] (ray casting on latitude and
/// longitude; cells never span the antimeridian at the map's zooms).
bool polygonContains(List<LatLng> polygon, LatLng point) {
  var inside = false;
  for (var i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    final a = polygon[i];
    final b = polygon[j];
    if ((a.latitude > point.latitude) != (b.latitude > point.latitude) &&
        point.longitude <
            (b.longitude - a.longitude) *
                    (point.latitude - a.latitude) /
                    (b.latitude - a.latitude) +
                a.longitude) {
      inside = !inside;
    }
  }
  return inside;
}

/// The heatmap cells as translucent H3 hexagons coloured by intensity
/// (API_NOTES.md 12.5), or circles without an H3 library. No labels; the
/// count shows on tap.
class HeatmapCellsLayer extends ConsumerWidget {
  /// Creates the layer.
  const HeatmapCellsLayer({super.key, required this.heatmap});

  /// The heatmap to draw.
  final HeatmapOut heatmap;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final camera = MapCamera.of(context);
    final colors = CircuifColors.of(context);
    final boundaries = cellBoundaries(
      ref.watch(h3ServiceProvider),
      heatmap.cells.map((cell) => cell.h3),
    );
    if (boundaries != null) {
      return PolygonLayer(
        key: const ValueKey('map.heatmap'),
        polygons: [
          for (var i = 0; i < heatmap.cells.length; i++)
            () {
              final t = heatmapIntensity(
                heatmap.cells[i].count,
                heatmap.maxCount,
              );
              final fill = colors.heatmapFill(t);
              return Polygon<Object>(
                points: boundaries[i],
                color: fill,
                borderColor: fill.withValues(alpha: 0.35),
                borderStrokeWidth: 1,
              );
            }(),
        ],
      );
    }
    return CircleLayer(
      key: const ValueKey('map.heatmap'),
      circles: [
        for (final cell in heatmap.cells)
          () {
            final t = heatmapIntensity(cell.count, heatmap.maxCount);
            final fill = colors.heatmapFill(t);
            return CircleMarker(
              point: LatLng(cell.center.latitude, cell.center.longitude),
              radius: cellRadiusPx(
                heatmap.resolution,
                cell.center.latitude,
                camera.zoom,
              ),
              color: fill,
              borderColor: fill.withValues(alpha: 0.35),
              borderStrokeWidth: 1,
            );
          }(),
      ],
    );
  }
}

/// Generalized observations as tappable translucent areas (no pin): the
/// H3 hexagon of the returned cell with a tap target at the cell centre,
/// or a circle without an H3 library.
class ObservationAreasLayer extends ConsumerWidget {
  /// Creates the layer.
  const ObservationAreasLayer({
    super.key,
    required this.points,
    required this.onTap,
  });

  /// Points with `location_visibility` other than `exact`.
  final List<MapPointOut> points;

  /// Opens the point card.
  final ValueChanged<MapPointOut> onTap;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final camera = MapCamera.of(context);
    final colors = CircuifColors.of(context);
    final l10n = AppLocalizations.of(context);
    final h3 = ref.watch(h3ServiceProvider);
    final hexagons = <String, List<LatLng>>{
      for (final point in points)
        if (point.cell case final cell?)
          if (h3.cellToBoundary(cell) case final boundary?
              when boundary.length >= 3)
            point.observationId: boundary,
    };
    final markers = MarkerLayer(
      markers: [
        for (final point in points)
          () {
            final radius = cellRadiusPx(
              pointCellResolution(point),
              point.latitude,
              camera.zoom,
              minPx: minAreaRadiusPx,
            ).clamp(minAreaRadiusPx, maxAreaRadiusPx);
            return Marker(
              point: LatLng(point.latitude, point.longitude),
              width: radius * 2,
              height: radius * 2,
              child: Semantics(
                button: true,
                label: l10n.mapPointSemantics(point.species.displayName),
                child: GestureDetector(
                  key: ValueKey('map.area.${point.observationId}'),
                  behavior: HitTestBehavior.opaque,
                  onTap: () => onTap(point),
                  child: hexagons.containsKey(point.observationId)
                      ? const SizedBox.expand()
                      : DecoratedBox(
                          decoration: BoxDecoration(
                            shape: BoxShape.circle,
                            color: colors.cellFill,
                            border: Border.all(
                              color: colors.cellStroke,
                              width: 1.5,
                            ),
                          ),
                        ),
                ),
              ),
            );
          }(),
      ],
    );
    if (hexagons.isEmpty) {
      return markers;
    }
    return Stack(
      children: [
        PolygonLayer(
          key: const ValueKey('map.areas.hexagons'),
          polygons: [
            for (final boundary in hexagons.values)
              Polygon<Object>(
                points: boundary,
                color: colors.cellFill,
                borderColor: colors.cellStroke,
                borderStrokeWidth: 1.5,
              ),
          ],
        ),
        markers,
      ],
    );
  }
}

/// Exact points (round species thumbnails) and clusters (counts).
class PointMarkersLayer extends StatelessWidget {
  /// Creates the layer.
  const PointMarkersLayer({
    super.key,
    required this.points,
    required this.clusters,
    required this.onPointTap,
    required this.onClusterTap,
  });

  /// Exact points of non-sensitive species.
  final List<MapPointOut> points;

  /// Clusters.
  final List<MapClusterOut> clusters;

  /// Opens the point card.
  final ValueChanged<MapPointOut> onPointTap;

  /// Zooms onto a cluster.
  final ValueChanged<MapClusterOut> onClusterTap;

  @override
  Widget build(BuildContext context) {
    return MarkerLayer(
      markers: [
        for (final point in points)
          Marker(
            point: LatLng(point.latitude, point.longitude),
            width: 46,
            height: 46,
            child: _PointMarker(point: point, onTap: () => onPointTap(point)),
          ),
        for (final cluster in clusters)
          () {
            final size = clusterMarkerSize(cluster.count);
            return Marker(
              point: LatLng(cluster.center.latitude, cluster.center.longitude),
              width: size,
              height: size,
              child: _ClusterMarker(
                cluster: cluster,
                onTap: () => onClusterTap(cluster),
              ),
            );
          }(),
      ],
    );
  }
}

/// Edge length of a cluster marker for [count] points.
double clusterMarkerSize(int count) => count < 10
    ? 38
    : count < 100
    ? 46
    : 54;

class _PointMarker extends StatelessWidget {
  const _PointMarker({required this.point, required this.onTap});

  final MapPointOut point;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final colors = CircuifColors.of(context);
    final l10n = AppLocalizations.of(context);
    return Semantics(
      button: true,
      label: l10n.mapPointSemantics(point.species.displayName),
      child: GestureDetector(
        key: ValueKey('map.point.${point.observationId}'),
        onTap: onTap,
        child: DecoratedBox(
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: colors.markerRingOuter,
            boxShadow: const [
              BoxShadow(blurRadius: 4, color: Color(0x33000000)),
            ],
          ),
          child: Padding(
            padding: const EdgeInsets.all(3),
            child: DecoratedBox(
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: colors.markerRingInner,
              ),
              child: Padding(
                padding: const EdgeInsets.all(1.5),
                child: ClipOval(
                  child: RemoteImage(
                    url: point.media.thumbUrl,
                    categoryCode: point.species.categoryCode,
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _ClusterMarker extends StatelessWidget {
  const _ClusterMarker({required this.cluster, required this.onTap});

  final MapClusterOut cluster;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final l10n = AppLocalizations.of(context);
    return Semantics(
      button: true,
      label: l10n.mapClusterSemantics(cluster.count),
      excludeSemantics: true,
      child: GestureDetector(
        key: ValueKey('map.cluster.${cluster.h3}'),
        onTap: onTap,
        child: DecoratedBox(
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: scheme.primary.withValues(alpha: 0.88),
            border: Border.all(color: scheme.onPrimary, width: 2),
          ),
          child: Center(
            child: Text(
              '${cluster.count}',
              style: Theme.of(context).textTheme.labelLarge?.copyWith(
                color: scheme.onPrimary,
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The tile attribution, always visible; tapping opens
/// `MAP_TILE_ATTRIBUTION_URL`.
class DiscoveryMapAttribution extends StatelessWidget {
  /// Creates the attribution.
  const DiscoveryMapAttribution({super.key});

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final text = Env.mapTileAttribution.isEmpty
        ? l10n.mapAttributionDefault
        : Env.mapTileAttribution;
    final scheme = Theme.of(context).colorScheme;
    return Align(
      alignment: Alignment.bottomRight,
      child: Material(
        color: scheme.surface.withValues(alpha: 0.88),
        borderRadius: const BorderRadius.only(
          topLeft: Radius.circular(CircuifRadii.xs),
        ),
        child: InkWell(
          key: const ValueKey('map.attribution'),
          onTap: Env.mapTileAttributionUrl.isEmpty
              ? null
              : () => launchUrl(
                  Uri.parse(Env.mapTileAttributionUrl),
                  mode: LaunchMode.externalApplication,
                ),
          child: Padding(
            padding: const EdgeInsets.symmetric(
              horizontal: CircuifSpacing.sm,
              vertical: CircuifSpacing.xs,
            ),
            child: Text(text, style: Theme.of(context).textTheme.labelSmall),
          ),
        ),
      ),
    );
  }
}

/// Splits [answer] into exact points, areas and clusters for drawing.
({
  List<MapPointOut> exact,
  List<MapPointOut> areas,
  List<MapClusterOut> clusters,
})
splitObservations(MapObservationsOut? answer) {
  switch (answer) {
    case MapPointsOut(:final points):
      final visible = [
        for (final point in points)
          if (!point.species.cellsOnly) point,
      ];
      return (
        exact: [
          for (final point in visible)
            if (!point.isArea) point,
        ],
        areas: [
          for (final point in visible)
            if (point.isArea) point,
        ],
        clusters: const [],
      );
    case MapClustersOut(:final clusters):
      return (exact: const [], areas: const [], clusters: clusters);
    case null:
      return (exact: const [], areas: const [], clusters: const []);
  }
}
