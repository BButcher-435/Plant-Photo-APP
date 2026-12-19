/// `PublicLocationView`: an `ObservationLocationOut` drawn by the privacy
/// rules (SCREENS.md 0.5, TASK.md P6).
library;

import 'package:circuif/core/h3/h3_providers.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/observations/presentation/map_tiles.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:latlong2/latlong.dart';
import 'package:material_ui/material_ui.dart';

/// What the location view draws.
enum LocationRendering {
  /// "Konum gizli", no map.
  hidden,

  /// The H3 hexagon of the API's cell (a circle around the cell centre
  /// without an H3 library), no pin.
  cell,

  /// "Yaklaşık konum" without a map (the response is not usable as a
  /// cell, for example an exact point of a sensitive species).
  approximateText,

  /// A pin on the exact point.
  marker,
}

/// The privacy decision for [location] (P6 table). [sensitive] is true for
/// endemic, protected or location-sensitive species and for observations
/// whose species is not known yet: those never get a pin.
LocationRendering locationRenderingFor(
  ObservationLocationOut location, {
  required bool sensitive,
}) {
  final hasPoint = location.latitude != null && location.longitude != null;
  switch (location.visibility) {
    case LocationVisibility.hidden:
      return LocationRendering.hidden;
    case LocationVisibility.generalized:
      return hasPoint && location.cell != null
          ? LocationRendering.cell
          : LocationRendering.approximateText;
    case LocationVisibility.exact:
      if (!hasPoint) {
        return LocationRendering.hidden;
      }
      return sensitive
          ? LocationRendering.approximateText
          : LocationRendering.marker;
    case LocationVisibility.unknown:
      return hasPoint && location.cell != null
          ? LocationRendering.cell
          : LocationRendering.hidden;
  }
}

/// Radius in metres of the circle drawn for an H3 cell of [resolution]:
/// the average hexagon edge length, which equals its circumradius.
double cellRadiusMeters(int resolution) => switch (resolution) {
  <= 4 => 26072,
  5 => 9854,
  6 => 3725,
  7 => 1406,
  8 => 531,
  9 => 201,
  _ => 76,
};

/// Highest zoom of the non-interactive observation mini maps (TASK.md P9):
/// tile requests at a higher zoom would reveal the point to the tile server.
const double observationMiniMapMaxZoom = 11;

/// Zoom of the mini map for a cell of [resolution]; never above
/// [observationMiniMapMaxZoom].
double miniMapZoomForResolution(int resolution) => switch (resolution) {
  <= 4 => 7,
  5 => 8.5,
  6 => 10,
  _ => observationMiniMapMaxZoom,
};

/// The location of an observation: a small non-interactive map with a pin
/// (exact, non-sensitive), the cell's H3 hexagon (generalized; sensitive
/// species coarsened to resolution 6, TASK.md P6) or the "Konum gizli"
/// text. Never shows coordinates as text.
class ObservationLocationView extends ConsumerWidget {
  /// Creates the view.
  const ObservationLocationView({
    super.key,
    required this.location,
    required this.sensitive,
    this.height = 180,
    this.keepCellResolution = false,
  });

  /// The location as the API returned it.
  final ObservationLocationOut location;

  /// Whether the species needs the cells-only rule.
  final bool sensitive;

  /// Height of the map.
  final double height;

  /// Draws the returned cell as it is even when [sensitive] (the expert
  /// review region, which the API already sizes).
  final bool keepCellResolution;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final rendering = locationRenderingFor(location, sensitive: sensitive);
    switch (rendering) {
      case LocationRendering.hidden:
        return Row(
          key: const ValueKey('location.hidden'),
          children: [
            Icon(Icons.location_off_outlined, color: scheme.onSurfaceVariant),
            const SizedBox(width: CircuifSpacing.sm),
            Text(l10n.coreLocationHidden),
          ],
        );
      case LocationRendering.approximateText:
        return Row(
          key: const ValueKey('location.approximate'),
          children: [
            Icon(Icons.blur_circular_rounded, color: scheme.primary),
            const SizedBox(width: CircuifSpacing.sm),
            Text(l10n.captureApproximateLocation),
          ],
        );
      case LocationRendering.cell:
      case LocationRendering.marker:
        break;
    }
    var point = LatLng(location.latitude!, location.longitude!);
    final isCell = rendering == LocationRendering.cell;
    var resolution = location.cell?.resolution ?? 6;
    List<LatLng>? hexagon;
    final cellId = location.cell?.h3;
    if (isCell && cellId != null) {
      final h3 = ref.watch(h3ServiceProvider);
      var drawn = cellId;
      var coarsened = false;
      if (sensitive && !keepCellResolution && resolution > kNearResolution) {
        final parent = h3.cellToParent(cellId, kNearResolution);
        if (parent != null) {
          drawn = parent;
          resolution = kNearResolution;
          coarsened = true;
        }
      }
      final boundary = h3.cellToBoundary(drawn);
      if (boundary != null && boundary.length >= 3) {
        hexagon = boundary;
      }
      if (coarsened) {
        // The map (framing and tile requests) is centred on the coarse
        // cell, never on the finer cell the response points at.
        point = h3.cellToCenter(drawn) ?? _centroid(hexagon) ?? point;
      }
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ClipRRect(
          borderRadius: CircuifRadii.mdAll,
          child: SizedBox(
            height: height,
            child: FlutterMap(
              options: MapOptions(
                initialCenter: point,
                initialZoom: isCell
                    ? miniMapZoomForResolution(resolution)
                    : observationMiniMapMaxZoom,
                maxZoom: observationMiniMapMaxZoom,
                interactionOptions: const InteractionOptions(
                  flags: InteractiveFlag.none,
                ),
              ),
              children: [
                const ObservationTileLayer(),
                if (hexagon != null)
                  PolygonLayer(
                    key: const ValueKey('location.cell'),
                    polygons: [
                      Polygon<Object>(
                        points: hexagon,
                        color: scheme.primary.withValues(alpha: 0.22),
                        borderColor: scheme.primary,
                        borderStrokeWidth: 2,
                      ),
                    ],
                  )
                else if (isCell)
                  CircleLayer(
                    key: const ValueKey('location.cell'),
                    circles: [
                      CircleMarker(
                        point: point,
                        radius: cellRadiusMeters(resolution),
                        useRadiusInMeter: true,
                        color: scheme.primary.withValues(alpha: 0.22),
                        borderColor: scheme.primary,
                        borderStrokeWidth: 2,
                      ),
                    ],
                  )
                else
                  MarkerLayer(
                    markers: [
                      Marker(
                        point: point,
                        width: 40,
                        height: 40,
                        alignment: Alignment.topCenter,
                        child: Icon(
                          Icons.location_on_rounded,
                          key: const ValueKey('location.marker'),
                          size: 40,
                          color: scheme.primary,
                        ),
                      ),
                    ],
                  ),
                const MapAttributionLabel(),
              ],
            ),
          ),
        ),
        if (isCell) ...[
          const SizedBox(height: CircuifSpacing.xs),
          Text(
            l10n.captureApproximateLocation,
            style: Theme.of(context).textTheme.bodySmall,
          ),
        ],
      ],
    );
  }
}

/// The mean of [polygon]'s vertices, or `null` without a polygon.
LatLng? _centroid(List<LatLng>? polygon) {
  if (polygon == null || polygon.isEmpty) {
    return null;
  }
  var latitude = 0.0;
  var longitude = 0.0;
  for (final vertex in polygon) {
    latitude += vertex.latitude;
    longitude += vertex.longitude;
  }
  return LatLng(latitude / polygon.length, longitude / polygon.length);
}
