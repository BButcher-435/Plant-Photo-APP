/// Host-side [H3Service] for tests (TASK.md 6.7): `flutter test` cannot load
/// the native H3 library, so known vectors of API_NOTES.md 11.4 answer from
/// tables and every other input falls back to the fake square grid of
/// `fake_cells.dart` (the cells the fake world uses).
library;

import 'package:circuif/core/h3/h3_service.dart';
import 'package:circuif/fake_api/fake_h3.dart';
import 'package:latlong2/latlong.dart';

/// Spil Dağı test point (SCREENS.md S05-6).
const spilLatitude = 38.6191;

/// Spil Dağı test point (SCREENS.md S05-6).
const spilLongitude = 27.4289;

/// Resolution-6 cell of the Spil point.
const spilCell6 = '863f6460fffffff';

/// Resolution-5 cell of the Spil point.
const spilCell5 = '853f6463fffffff';

/// Resolution-7 cell of the Spil point.
const spilCell7 = '873f6460affffff';

/// Centre of [spilCell6].
const spilCell6Centre = LatLng(38.644508, 27.432087);

/// Boundary of [spilCell6] (API_NOTES.md 11.4).
const spilCell6Boundary = [
  LatLng(38.673281, 27.404493),
  LatLng(38.640801, 27.386222),
  LatLng(38.612027, 27.413813),
  LatLng(38.615725, 27.459662),
  LatLng(38.648197, 27.477951),
  LatLng(38.676979, 27.450373),
];

/// The vectors of API_NOTES.md 11.4.
final class _VectorH3Service implements H3Service {
  const _VectorH3Service();

  static const _points = <String, String>{
    '38.6191,27.4289,5': spilCell5,
    '38.6191,27.4289,6': spilCell6,
    '38.6191,27.4289,7': spilCell7,
    '39.9334,32.8597,5': '852d3333fffffff',
    '39.9334,32.8597,6': '862d3332fffffff',
    '39.9334,32.8597,7': '872d3332bffffff',
  };

  static const _centres = <String, LatLng>{
    spilCell6: spilCell6Centre,
    '862d3332fffffff': LatLng(39.929328, 32.826555),
  };

  static const _parents = <String, String>{
    '$spilCell7,5': spilCell5,
    '$spilCell7,6': spilCell6,
  };

  @override
  String? latLngToCell(double latitude, double longitude, int resolution) =>
      _points['$latitude,$longitude,$resolution'];

  @override
  LatLng? cellToCenter(String cell) => _centres[cell];

  @override
  List<LatLng>? cellToBoundary(String cell) =>
      cell == spilCell6 ? spilCell6Boundary : null;

  @override
  int? resolutionOf(String cell) =>
      isValidCell(cell) ? int.parse(cell[1]) : null;

  @override
  String? cellToParent(String cell, int resolution) =>
      resolutionOf(cell) == resolution ? cell : _parents['$cell,$resolution'];

  @override
  List<String> gridDisk(String cell, int k) =>
      isValidCell(cell) && k == 0 ? [cell] : const [];

  @override
  bool isValidCell(String cell) => _points.containsValue(cell);
}

/// The test [H3Service]: vectors first, then the fake grid.
class TestH3Service extends LayeredH3Service {
  /// Creates the service.
  const TestH3Service()
    : super(const _VectorH3Service(), const FakeGridH3Service());
}
