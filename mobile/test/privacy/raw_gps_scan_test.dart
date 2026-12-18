import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// P3: the raw position type exists only where the upload flow needs it.
const _allowed = [
  'lib/core/location/',
  'lib/core/media/',
  'lib/features/upload/',
];

void main() {
  test('RawGpsFix is referenced only in the allowed directories', () {
    final offenders = <String>[];
    for (final entity in Directory('lib').listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) {
        continue;
      }
      final path = entity.path.replaceAll(r'\', '/');
      if (_allowed.any(path.startsWith)) {
        continue;
      }
      if (entity.readAsStringSync().contains('RawGpsFix')) {
        offenders.add(path);
      }
    }
    expect(offenders, isEmpty, reason: offenders.join('\n'));
  });

  test('RawGpsFix never prints its coordinates', () {
    final source = File('lib/core/location/raw_gps_fix.dart')
        .readAsStringSync();
    expect(source, contains("'RawGpsFix(redacted)'"));
  });
}
