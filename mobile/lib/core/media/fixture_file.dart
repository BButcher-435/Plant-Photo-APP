/// Bundled fixture photos copied to temporary files (fake mode and tests).
library;

import 'dart:io';

import 'package:flutter/services.dart';

/// Asset paths of the upload fixtures (written by
/// `tool/gen_fixture_images.dart`).
abstract final class FixtureFiles {
  /// JPEG with EXIF GPS and capture time.
  static const String withGps = 'assets/fixtures/upload/with_gps.jpg';

  /// JPEG without EXIF.
  static const String withoutGps = 'assets/fixtures/upload/without_gps.jpg';
}

/// Copies the bundled [asset] into a new temporary file.
Future<File> copyAssetToTemp(String asset, String prefix) async {
  final data = await rootBundle.load(asset);
  final file = File(
    '${Directory.systemTemp.path}/circuif_${prefix}_${DateTime.now().microsecondsSinceEpoch}.jpg',
  );
  await file.writeAsBytes(
    data.buffer.asUint8List(data.offsetInBytes, data.lengthInBytes),
  );
  return file;
}
