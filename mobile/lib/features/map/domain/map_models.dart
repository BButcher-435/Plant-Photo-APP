/// DTOs of `GET /map/heatmap` and `GET /map/observations`.
///
/// Coordinates in these objects are public map positions (exact points of
/// non-sensitive species or cell centres). They are drawn on the map only;
/// never shown as text, logged or stored.
library;

import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/observation.dart';

/// `CellCenterOut`: the centre of an H3 cell.
final class CellCenterOut {
  /// Creates a centre.
  const CellCenterOut({required this.latitude, required this.longitude});

  /// Parses a `CellCenterOut` document.
  factory CellCenterOut.fromJson(Map<String, Object?> json) => CellCenterOut(
    latitude: json.dbl('latitude'),
    longitude: json.dbl('longitude'),
  );

  /// `latitude`.
  final double latitude;

  /// `longitude`.
  final double longitude;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'latitude': latitude,
    'longitude': longitude,
  };
}

/// `HeatmapCellOut`: verified observations counted in one H3 cell.
final class HeatmapCellOut {
  /// Creates a cell.
  const HeatmapCellOut({
    required this.h3,
    required this.count,
    required this.center,
  });

  /// Parses a `HeatmapCellOut` document.
  factory HeatmapCellOut.fromJson(Map<String, Object?> json) => HeatmapCellOut(
    h3: json.str('h3'),
    count: json.integer('count'),
    center: CellCenterOut.fromJson(json.obj('center')),
  );

  /// `h3`: lowercase hexadecimal H3 index.
  final String h3;

  /// `count`.
  final int count;

  /// `center`.
  final CellCenterOut center;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'h3': h3,
    'count': count,
    'center': center.toJson(),
  };
}

/// `HeatmapOut`: the heatmap of a viewport at [resolution].
final class HeatmapOut {
  /// Creates a heatmap.
  const HeatmapOut({
    required this.resolution,
    required this.cells,
    required this.maxCount,
  });

  /// Parses a `HeatmapOut` document.
  factory HeatmapOut.fromJson(Map<String, Object?> json) => HeatmapOut(
    resolution: json.integer('resolution'),
    cells: json.list('cells', HeatmapCellOut.fromJson),
    maxCount: json.integer('max_count'),
  );

  /// `resolution` of every cell.
  final int resolution;

  /// `cells` (cells without observations are omitted).
  final List<HeatmapCellOut> cells;

  /// `max_count`.
  final int maxCount;

  /// Sum of all cell counts.
  int get totalCount => cells.fold(0, (sum, cell) => sum + cell.count);

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'resolution': resolution,
    'cells': [for (final cell in cells) cell.toJson()],
    'max_count': maxCount,
  };
}

/// `location_visibility` of a map point.
enum MapPointVisibility {
  /// The observer's point.
  exact('exact'),

  /// The centre of the cell `cell`.
  generalized('generalized'),

  /// A value this app does not know; drawn like [generalized].
  unknown('');

  const MapPointVisibility(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static MapPointVisibility fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `MapPointOut`: a verified, public observation of a non-sensitive species
/// at its public point.
final class MapPointOut {
  /// Creates a point.
  const MapPointOut({
    required this.observationId,
    required this.species,
    required this.latitude,
    required this.longitude,
    required this.locationVisibility,
    required this.cell,
    required this.observedAt,
    required this.media,
  });

  /// Parses a `MapPointOut` document.
  factory MapPointOut.fromJson(Map<String, Object?> json) => MapPointOut(
    observationId: json.str('observation_id'),
    species: ObservationSpeciesOut.fromJson(json.obj('species')),
    latitude: json.dbl('latitude'),
    longitude: json.dbl('longitude'),
    locationVisibility: MapPointVisibility.fromWire(
      json.strOrNull('location_visibility'),
    ),
    cell: json.strOrNull('cell'),
    observedAt: json.time('observed_at'),
    media: ObservationMediaOut.fromJson(json.obj('media')),
  );

  /// `observation_id`.
  final String observationId;

  /// `species`.
  final ObservationSpeciesOut species;

  /// `latitude` (public point).
  final double latitude;

  /// `longitude` (public point).
  final double longitude;

  /// `location_visibility`.
  final MapPointVisibility locationVisibility;

  /// `cell`: the generalized cell, `null` for exact points.
  final String? cell;

  /// `observed_at`.
  final DateTime observedAt;

  /// `media`.
  final ObservationMediaOut media;

  /// Whether the point is drawn as an area (no pin).
  bool get isArea => locationVisibility != MapPointVisibility.exact;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'observation_id': observationId,
    'species': species.toJson(),
    'latitude': latitude,
    'longitude': longitude,
    'location_visibility': locationVisibility.wire,
    'cell': cell,
    'observed_at': utcIso(observedAt),
    'media': media.toJson(),
  };
}

/// `MapClusterOut`: [count] points grouped in one H3 cell.
final class MapClusterOut {
  /// Creates a cluster.
  const MapClusterOut({
    required this.h3,
    required this.count,
    required this.center,
  });

  /// Parses a `MapClusterOut` document.
  factory MapClusterOut.fromJson(Map<String, Object?> json) => MapClusterOut(
    h3: json.str('h3'),
    count: json.integer('count'),
    center: CellCenterOut.fromJson(json.obj('center')),
  );

  /// `h3`.
  final String h3;

  /// `count`.
  final int count;

  /// `center`.
  final CellCenterOut center;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'h3': h3,
    'count': count,
    'center': center.toJson(),
  };
}

/// The answer of `GET /map/observations`, discriminated by `mode`.
sealed class MapObservationsOut {
  const MapObservationsOut();

  /// Parses the document by its `mode` (an unknown mode reads as no
  /// points).
  factory MapObservationsOut.fromJson(Map<String, Object?> json) => switch (json
      .strOrNull('mode')) {
    'points' => MapPointsOut(points: json.list('points', MapPointOut.fromJson)),
    'clusters' => MapClustersOut(
      clusters: json.list('clusters', MapClusterOut.fromJson),
    ),
    _ => const MapPointsOut(points: []),
  };

  /// Whether nothing is to be drawn.
  bool get isEmpty;

  /// The JSON document.
  Map<String, Object?> toJson();
}

/// `MapPointsOut` (`mode: "points"`).
final class MapPointsOut extends MapObservationsOut {
  /// Creates a points answer.
  const MapPointsOut({required this.points});

  /// `points`, newest first.
  final List<MapPointOut> points;

  @override
  bool get isEmpty => points.isEmpty;

  @override
  Map<String, Object?> toJson() => {
    'mode': 'points',
    'points': [for (final point in points) point.toJson()],
  };
}

/// `MapClustersOut` (`mode: "clusters"`).
final class MapClustersOut extends MapObservationsOut {
  /// Creates a clusters answer.
  const MapClustersOut({required this.clusters});

  /// `clusters`.
  final List<MapClusterOut> clusters;

  @override
  bool get isEmpty => clusters.isEmpty;

  @override
  Map<String, Object?> toJson() => {
    'mode': 'clusters',
    'clusters': [for (final cluster in clusters) cluster.toJson()],
  };
}
