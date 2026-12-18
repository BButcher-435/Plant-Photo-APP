// The geolocator-backed location services against a scripted platform:
// the coarse read falls back when no low-power fix comes (emulators, no
// network location), and a permanent refusal is remembered so the
// "Neden konum?" sheet does not come back before a request that cannot
// prompt (Android reports it as `denied` until a request is made).

import 'dart:async';

import 'package:circuif/core/location/coarse_location.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:geolocator/geolocator.dart';

import '../../helpers/test_h3_service.dart';

/// A scripted [GeolocatorPlatform].
final class _Platform extends GeolocatorPlatform {
  LocationPermission permission = LocationPermission.denied;
  LocationPermission answer = LocationPermission.whileInUse;
  int prompts = 0;

  /// Accuracy of every getCurrentPosition call, in order.
  final List<LocationAccuracy> reads = [];

  /// Whether a low-accuracy read gets a fix.
  bool lowPowerFix = true;

  /// The last known position, or `null`.
  Position? lastKnown;

  @override
  Future<bool> isLocationServiceEnabled() async => true;

  @override
  Future<LocationPermission> checkPermission() async => permission;

  @override
  Future<LocationPermission> requestPermission() async {
    prompts++;
    permission = answer;
    return answer;
  }

  @override
  Future<Position?> getLastKnownPosition({
    bool forceLocationManager = false,
  }) async => lastKnown;

  @override
  Future<Position> getCurrentPosition({
    LocationSettings? locationSettings,
  }) async {
    final accuracy = locationSettings!.accuracy;
    reads.add(accuracy);
    if (accuracy == LocationAccuracy.low && !lowPowerFix) {
      throw TimeoutException('no low-power fix');
    }
    return _spil(DateTime.now());
  }
}

Position _spil(DateTime timestamp) => Position(
  latitude: spilLatitude,
  longitude: spilLongitude,
  timestamp: timestamp,
  accuracy: 900,
  altitude: 0,
  altitudeAccuracy: 0,
  heading: 0,
  headingAccuracy: 0,
  speed: 0,
  speedAccuracy: 0,
);

void main() {
  late _Platform platform;
  late GeolocatorPlatform original;

  setUp(() {
    original = GeolocatorPlatform.instance;
    platform = _Platform();
    GeolocatorPlatform.instance = platform;
    LocationPermissionMemory.reset();
  });

  tearDown(() {
    GeolocatorPlatform.instance = original;
    LocationPermissionMemory.reset();
  });

  group('coarse read', () {
    const service = GeolocatorCoarseLocationService(TestH3Service());

    setUp(() => platform.permission = LocationPermission.whileInUse);

    test('a low-power fix is enough; nothing else is asked', () async {
      final result = await service.currentNearCell();
      expect((result as NearCellFound).cell.value, spilCell6);
      expect(platform.reads, [LocationAccuracy.low]);
    });

    test(
      'without a low-power fix a recent last known position is used',
      () async {
        platform
          ..lowPowerFix = false
          ..lastKnown = _spil(
            DateTime.now().subtract(const Duration(minutes: 2)),
          );
        final result = await service.currentNearCell();
        expect((result as NearCellFound).cell.value, spilCell6);
        expect(platform.reads, [LocationAccuracy.low]);
      },
    );

    test('without a low-power fix or a recent last known position one '
        'precise fix is read and only its cell is returned', () async {
      platform
        ..lowPowerFix = false
        ..lastKnown = _spil(DateTime.now().subtract(const Duration(hours: 3)));
      final result = await service.currentNearCell();
      expect((result as NearCellFound).cell.value, spilCell6);
      expect(platform.reads, [LocationAccuracy.low, LocationAccuracy.high]);
    });
  });

  group('permanent refusal', () {
    test('after deniedForever the next check does not ask to explain '
        'again; a grant clears it', () async {
      const device = GeolocatorLocationService();
      const coarse = GeolocatorCoarseLocationService(TestH3Service());
      expect(await device.needsPermissionPrompt(), isTrue);

      platform.answer = LocationPermission.deniedForever;
      final result = await coarse.currentNearCell();
      expect((result as NearCellFailed).reason, LocationFailure.deniedForever);
      expect(platform.prompts, 1);

      // Android still reports `denied` from checkPermission.
      platform.permission = LocationPermission.denied;
      expect(await device.needsPermissionPrompt(), isFalse);
      expect(await coarse.needsPermissionPrompt(), isFalse);
      final again = await device.currentFix();
      expect((again as LocationFailed).reason, LocationFailure.deniedForever);

      // Granted in the system settings.
      platform.permission = LocationPermission.whileInUse;
      expect(await device.needsPermissionPrompt(), isFalse);
      platform.permission = LocationPermission.denied;
      expect(await device.needsPermissionPrompt(), isTrue);
    });
  });
}
