/// H3 services for the fake world: the square-grid cells of
/// `fake_cells.dart` as an [H3Service], and a layered service that asks the
/// native library first and the grid for the fake ids it does not know.
library;

import 'package:circuif/core/h3/h3_service.dart';
import 'package:circuif/fake_api/fake_cells.dart';
import 'package:latlong2/latlong.dart';

/// [H3Service] over the fake square grid. Pure Dart, so it also runs in
/// host-side tests. Boundaries are hexagons inscribed in the grid squares.
final class FakeGridH3Service implements H3Service {
  /// Creates the service.
  const FakeGridH3Service();

  @override
  String? latLngToCell(double latitude, double longitude, int resolution) {
    if (!latitude.isFinite ||
        !longitude.isFinite ||
        latitude.abs() > 90 ||
        longitude.abs() > 180 ||
        resolution < 0 ||
        resolution > 9) {
      return null;
    }
    return fakeCellFor(latitude, longitude, resolution).cell.h3;
  }

  @override
  LatLng? cellToCenter(String cell) {
    final centre = fakeCellCenter(cell);
    return centre == null ? null : LatLng(centre.$1, centre.$2);
  }

  @override
  List<LatLng>? cellToBoundary(String cell) {
    final boundary = fakeCellBoundary(cell);
    return boundary == null
        ? null
        : [for (final (lat, lng) in boundary) LatLng(lat, lng)];
  }

  @override
  int? resolutionOf(String cell) => decodeFakeCell(cell)?.resolution;

  @override
  String? cellToParent(String cell, int resolution) {
    final decoded = decodeFakeCell(cell);
    final centre = fakeCellCenter(cell);
    if (decoded == null ||
        centre == null ||
        resolution < 0 ||
        resolution > decoded.resolution) {
      return null;
    }
    return fakeCellFor(centre.$1, centre.$2, resolution).cell.h3;
  }

  @override
  List<String> gridDisk(String cell, int k) {
    final decoded = decodeFakeCell(cell);
    if (decoded == null || k < 0) {
      return const [];
    }
    return [
      for (var dr = -k; dr <= k; dr++)
        for (var dc = -k; dc <= k; dc++)
          if (decoded.row + dr >= 0 && decoded.col + dc >= 0)
            fakeCellId(decoded.resolution, decoded.row + dr, decoded.col + dc),
    ];
  }

  @override
  bool isValidCell(String cell) => decodeFakeCell(cell) != null;
}

/// Asks [primary] first and [fallback] for the cells [primary] does not
/// know (fake mode: the native library, then the fake grid of the fake
/// world's observation cells).
class LayeredH3Service implements H3Service {
  /// Creates the service.
  const LayeredH3Service(this.primary, this.fallback);

  /// The preferred service.
  final H3Service primary;

  /// The service for cells [primary] rejects.
  final H3Service fallback;

  H3Service _for(String cell) => primary.isValidCell(cell) ? primary : fallback;

  @override
  String? latLngToCell(double latitude, double longitude, int resolution) =>
      primary.latLngToCell(latitude, longitude, resolution) ??
      fallback.latLngToCell(latitude, longitude, resolution);

  @override
  LatLng? cellToCenter(String cell) => _for(cell).cellToCenter(cell);

  @override
  List<LatLng>? cellToBoundary(String cell) => _for(cell).cellToBoundary(cell);

  @override
  int? resolutionOf(String cell) => _for(cell).resolutionOf(cell);

  @override
  String? cellToParent(String cell, int resolution) =>
      _for(cell).cellToParent(cell, resolution);

  @override
  List<String> gridDisk(String cell, int k) => _for(cell).gridDisk(cell, k);

  @override
  bool isValidCell(String cell) =>
      primary.isValidCell(cell) || fallback.isValidCell(cell);
}
