/// H3 cell computations on the device (TASK.md 6.7, API_NOTES.md 11.3).
///
/// Cells are lowercase hexadecimal strings as the API uses them. Every
/// method is total: invalid input (an API string that is not a cell, an
/// out-of-range point) gives `null`, `false` or an empty list, never an
/// exception. Coordinates passed in or returned are never logged or
/// stored by the service (the boundary cache holds cell geometry only,
/// which is public map data).
library;

import 'dart:collection';

import 'package:h3_flutter/h3_flutter.dart';
import 'package:latlong2/latlong.dart';

/// The H3 operations the app uses.
abstract interface class H3Service {
  /// The cell of resolution [resolution] (0-15) containing the point, or
  /// `null` for invalid input.
  String? latLngToCell(double latitude, double longitude, int resolution);

  /// The centre of [cell], or `null` when it is not a valid cell.
  LatLng? cellToCenter(String cell);

  /// The boundary vertices of [cell] (6, or 5 for pentagons), or `null`
  /// when it is not a valid cell.
  List<LatLng>? cellToBoundary(String cell);

  /// The resolution of [cell], or `null` when it is not a valid cell.
  int? resolutionOf(String cell);

  /// The ancestor of [cell] at [resolution] (at most the cell's own
  /// resolution), or `null`.
  String? cellToParent(String cell, int resolution);

  /// [cell] and every cell within [k] steps of it; empty for an invalid
  /// cell.
  List<String> gridDisk(String cell, int k);

  /// Whether [cell] is a valid H3 cell index.
  bool isValidCell(String cell);
}

/// Parses an API cell string; `null` when it is not hexadecimal.
BigInt? parseCellIndex(String cell) {
  if (cell.isEmpty || cell.length > 16) {
    return null;
  }
  return BigInt.tryParse(cell.toLowerCase(), radix: 16);
}

/// Lowercase hexadecimal form of an index.
String formatCellIndex(BigInt index) => index.toRadixString(16);

/// [H3Service] on the native H3 library of `h3_flutter`.
final class NativeH3Service implements H3Service {
  /// Wraps a loaded [H3] instance.
  NativeH3Service(this._h3);

  final H3 _h3;

  /// Boundary cache by cell string (API_NOTES.md 12.5).
  final LinkedHashMap<String, List<LatLng>> _boundaries = LinkedHashMap();

  /// Largest number of cached boundaries.
  static const int boundaryCacheSize = 5000;

  BigInt? _valid(String cell) {
    final index = parseCellIndex(cell);
    if (index == null) {
      return null;
    }
    try {
      return _h3.isValidCell(index) ? index : null;
    } on Object {
      return null;
    }
  }

  @override
  String? latLngToCell(double latitude, double longitude, int resolution) {
    if (!latitude.isFinite ||
        !longitude.isFinite ||
        latitude.abs() > 90 ||
        longitude.abs() > 180 ||
        resolution < 0 ||
        resolution > 15) {
      return null;
    }
    try {
      return formatCellIndex(
        _h3.geoToCell(GeoCoord(lon: longitude, lat: latitude), resolution),
      );
    } on Object {
      return null;
    }
  }

  @override
  LatLng? cellToCenter(String cell) {
    final index = _valid(cell);
    if (index == null) {
      return null;
    }
    try {
      final centre = _h3.cellToGeo(index);
      return LatLng(centre.lat, centre.lon);
    } on Object {
      return null;
    }
  }

  @override
  List<LatLng>? cellToBoundary(String cell) {
    final key = cell.toLowerCase();
    final cached = _boundaries.remove(key);
    if (cached != null) {
      _boundaries[key] = cached;
      return cached;
    }
    final index = _valid(key);
    if (index == null) {
      return null;
    }
    try {
      final boundary = List<LatLng>.unmodifiable([
        for (final vertex in _h3.cellToBoundary(index))
          LatLng(vertex.lat, vertex.lon),
      ]);
      _boundaries[key] = boundary;
      if (_boundaries.length > boundaryCacheSize) {
        _boundaries.remove(_boundaries.keys.first);
      }
      return boundary;
    } on Object {
      return null;
    }
  }

  @override
  int? resolutionOf(String cell) {
    final index = _valid(cell);
    if (index == null) {
      return null;
    }
    try {
      return _h3.getResolution(index);
    } on Object {
      return null;
    }
  }

  @override
  String? cellToParent(String cell, int resolution) {
    final index = _valid(cell);
    if (index == null || resolution < 0) {
      return null;
    }
    try {
      if (resolution > _h3.getResolution(index)) {
        return null;
      }
      return formatCellIndex(_h3.cellToParent(index, resolution));
    } on Object {
      return null;
    }
  }

  @override
  List<String> gridDisk(String cell, int k) {
    final index = _valid(cell);
    if (index == null || k < 0) {
      return const [];
    }
    try {
      return [
        for (final neighbour in _h3.gridDisk(index, k))
          if (neighbour != BigInt.zero) formatCellIndex(neighbour),
      ];
    } on Object {
      return const [];
    }
  }

  @override
  bool isValidCell(String cell) => _valid(cell) != null;
}

/// [H3Service] used when the native library cannot be loaded (host-side
/// tests without an override): nothing is a cell, so cells are drawn as
/// circles around the API's centres and no `near` cell exists.
final class UnavailableH3Service implements H3Service {
  /// Creates the service.
  const UnavailableH3Service();

  @override
  String? latLngToCell(double latitude, double longitude, int resolution) =>
      null;

  @override
  LatLng? cellToCenter(String cell) => null;

  @override
  List<LatLng>? cellToBoundary(String cell) => null;

  @override
  int? resolutionOf(String cell) => null;

  @override
  String? cellToParent(String cell, int resolution) => null;

  @override
  List<String> gridDisk(String cell, int k) => const [];

  @override
  bool isValidCell(String cell) => false;
}
