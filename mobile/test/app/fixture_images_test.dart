import 'dart:io';

import 'package:circuif/fake_api/fixture_images.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('every fixture image stem exists as a JPEG asset', () {
    for (final stem in FixtureImages.allStems) {
      final file = File('${FixtureImages.imagesDir}/$stem.jpg');
      expect(file.existsSync(), isTrue, reason: stem);
      final bytes = file.readAsBytesSync();
      expect(bytes.sublist(0, 2), [0xFF, 0xD8], reason: stem);
    }
    expect(File(FixtureImages.uploadWithGps).existsSync(), isTrue);
    expect(File(FixtureImages.uploadWithoutGps).existsSync(), isTrue);
  });

  test('asset URLs use the asset:// scheme', () {
    expect(
      FixtureImages.species('pinus_brutia'),
      'asset://assets/fixtures/images/species_pinus_brutia.jpg',
    );
  });

  test('pubspec declares the fixture and font assets', () {
    final pubspec = File('pubspec.yaml').readAsStringSync();
    expect(pubspec, contains('- assets/fixtures/images/'));
    expect(pubspec, contains('- assets/fixtures/upload/'));
    expect(pubspec, contains('assets/fonts/Inter-Regular.ttf'));
  });
}
