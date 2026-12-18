/// Pseudo H3 cells for the fake world.
///
/// The fake backend answers with `cell: {h3, resolution}` and a cell
/// centre, like the server, without the native H3 library (it also runs in
/// host-side tests). It snaps points to a square grid per resolution and
/// encodes the grid indexes as a 15-character lowercase hex id starting
/// with `8` and the resolution digit. Fake-only: the ids are not real H3
/// indexes; `fake_h3.dart` gives them hexagon outlines for drawing.
library;

import 'dart:math' as math;

import 'package:circuif/core/models/observation.dart';

/// A generalised cell with its centre.
final class FakeCell {
  /// Creates a cell.
  const FakeCell(this.cell, this.centerLatitude, this.centerLongitude);

  /// The API cell.
  final H3CellOut cell;

  /// Latitude of the centre.
  final double centerLatitude;

  /// Longitude of the centre.
  final double centerLongitude;
}

/// Grid edge in degrees per resolution (roughly the H3 cell size).
double fakeCellEdgeDegrees(int resolution) => switch (resolution) {
  <= 4 => 0.5,
  5 => 0.14,
  6 => 0.055,
  7 => 0.021,
  8 => 0.008,
  _ => 0.003,
};

/// The fake cell containing a point at [resolution].
FakeCell fakeCellFor(double latitude, double longitude, int resolution) {
  final edge = fakeCellEdgeDegrees(resolution);
  final row = ((latitude + 90) / edge).floor();
  final col = ((longitude + 180) / edge).floor();
  final centerLat = -90 + (row + 0.5) * edge;
  final centerLng = -180 + (col + 0.5) * edge;
  final id = fakeCellId(resolution, row, col);
  return FakeCell(
    H3CellOut(h3: id, resolution: resolution),
    double.parse(centerLat.toStringAsFixed(6)),
    double.parse(centerLng.toStringAsFixed(6)),
  );
}

/// The grid cell of a fake id: resolution, row and column; `null` when
/// [id] is not a fake id.
({int resolution, int row, int col})? decodeFakeCell(String id) {
  if (id.length != 15 || !id.startsWith('8')) {
    return null;
  }
  final resolution = int.tryParse(id[1]);
  final packed = int.tryParse(id.substring(2), radix: 16);
  if (resolution == null || packed == null) {
    return null;
  }
  final row = packed ~/ 100000;
  final col = packed % 100000;
  final edge = fakeCellEdgeDegrees(resolution);
  if (row < 0 || row * edge > 180 || col * edge > 360) {
    return null;
  }
  return (resolution: resolution, row: row, col: col);
}

/// The id of the grid cell at [row], [col] of [resolution].
String fakeCellId(int resolution, int row, int col) {
  final packed = (row * 100000 + col).toRadixString(16).padLeft(13, '0');
  return '8$resolution${packed.substring(packed.length - 13)}';
}

/// Centre (latitude, longitude) of a fake cell; `null` for other ids.
(double, double)? fakeCellCenter(String id) {
  final cell = decodeFakeCell(id);
  if (cell == null) {
    return null;
  }
  final edge = fakeCellEdgeDegrees(cell.resolution);
  return (-90 + (cell.row + 0.5) * edge, -180 + (cell.col + 0.5) * edge);
}

/// Six vertices (latitude, longitude) of the hexagon inscribed in a fake
/// cell's square; `null` for other ids.
List<(double, double)>? fakeCellBoundary(String id) {
  final centre = fakeCellCenter(id);
  final cell = decodeFakeCell(id);
  if (centre == null || cell == null) {
    return null;
  }
  final half = fakeCellEdgeDegrees(cell.resolution) / 2;
  final (lat, lng) = centre;
  return [
    for (var i = 0; i < 6; i++)
      (
        lat + half * math.sin(i * math.pi / 3),
        lng + half * math.cos(i * math.pi / 3),
      ),
  ];
}
