// The native H3 library (h3_flutter) on the device or desktop against the
// reference vectors of API_NOTES.md 11.4. Host-side `flutter test` cannot
// load it, so this runs as an integration test:
// `xvfb-run -a flutter test integration_test/h3_service_test.dart -d linux`.

import 'package:circuif/core/h3/h3_providers.dart';
import 'package:circuif/core/h3/h3_service.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:latlong2/latlong.dart';

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  test('the native H3 library matches the reference vectors', () {
    final h3 = loadNativeH3Service();
    expect(h3, isA<NativeH3Service>());

    expect(h3.latLngToCell(38.6191, 27.4289, 5), '853f6463fffffff');
    expect(h3.latLngToCell(38.6191, 27.4289, 6), '863f6460fffffff');
    expect(h3.latLngToCell(38.6191, 27.4289, 7), '873f6460affffff');
    expect(h3.latLngToCell(39.9334, 32.8597, 5), '852d3333fffffff');
    expect(h3.latLngToCell(39.9334, 32.8597, 6), '862d3332fffffff');
    expect(h3.latLngToCell(39.9334, 32.8597, 7), '872d3332bffffff');
    expect(NearCell.forPoint(38.6191, 27.4289, h3)?.value, '863f6460fffffff');

    final centre = h3.cellToCenter('863f6460fffffff')!;
    expect(centre.latitude, closeTo(38.644508, 1e-6));
    expect(centre.longitude, closeTo(27.432087, 1e-6));
    final ankara = h3.cellToCenter('862d3332fffffff')!;
    expect(ankara.latitude, closeTo(39.929328, 1e-6));
    expect(ankara.longitude, closeTo(32.826555, 1e-6));

    const expected = [
      LatLng(38.673281, 27.404493),
      LatLng(38.640801, 27.386222),
      LatLng(38.612027, 27.413813),
      LatLng(38.615725, 27.459662),
      LatLng(38.648197, 27.477951),
      LatLng(38.676979, 27.450373),
    ];
    final boundary = h3.cellToBoundary('863f6460fffffff')!;
    expect(boundary, hasLength(6));
    for (final vertex in expected) {
      expect(
        boundary.any(
          (v) =>
              (v.latitude - vertex.latitude).abs() < 1e-6 &&
              (v.longitude - vertex.longitude).abs() < 1e-6,
        ),
        isTrue,
        reason: '$vertex',
      );
    }

    expect(h3.cellToParent('873f6460affffff', 5), '853f6463fffffff');
    expect(h3.resolutionOf('873f6460affffff'), 7);
    expect(h3.gridDisk('863f6460fffffff', 1), hasLength(7));
    expect(h3.isValidCell('863f6460fffffff'), isTrue);
    expect(h3.isValidCell('863f6460ffffffe'), isFalse);
    expect(h3.isValidCell('not a cell'), isFalse);
    expect(h3.cellToBoundary('zz'), isNull);
    expect(NearCell.tryParse('853f6463fffffff', h3), isNull);
  });
}
