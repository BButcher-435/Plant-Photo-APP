/// Pseudo H3 cells for the fake world.
///
/// The device computes no H3 (BRIEF 4). The fake backend still has to
/// answer with `cell: {h3, resolution}` and a cell centre, like the server.
/// It snaps points to a square grid per resolution and encodes the grid
/// indexes as a 15-character lowercase hex id starting with `8` and the
/// resolution digit. Fake-only: the ids are not real H3 indexes.
library;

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
  final packed = (row * 100000 + col).toRadixString(16).padLeft(13, '0');
  final id = '8$resolution${packed.substring(packed.length - 13)}';
  return FakeCell(
    H3CellOut(h3: id, resolution: resolution),
    double.parse(centerLat.toStringAsFixed(6)),
    double.parse(centerLng.toStringAsFixed(6)),
  );
}
