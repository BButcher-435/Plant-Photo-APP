/// One-shot precise device location for the capture flow (SCREENS.md S07).
library;

import 'dart:async';

import 'package:circuif/core/location/raw_gps_fix.dart';
import 'package:geolocator/geolocator.dart';

/// Why no device position is available.
enum LocationFailure {
  /// The user refused the permission (it can be asked again).
  denied,

  /// The user refused the permission permanently.
  deniedForever,

  /// The location service of the device is switched off.
  serviceDisabled,

  /// No fix within the time limit, or the platform failed.
  unavailable,
}

/// Result of [DeviceLocationService.currentFix].
sealed class DeviceLocationResult {
  const DeviceLocationResult();
}

/// A position was determined. PRIVATE DATA (see [RawGpsFix]).
final class LocationFixed extends DeviceLocationResult {
  /// Creates the result.
  const LocationFixed(this.fix);

  /// The raw position.
  final RawGpsFix fix;
}

/// No position (the capture flow then offers the manual picker).
final class LocationFailed extends DeviceLocationResult {
  /// Creates the result.
  const LocationFailed(this.reason);

  /// Why it failed.
  final LocationFailure reason;
}

/// Reads the device position once, with high accuracy. The result lives
/// only in memory and is used only for the body of `POST /observations`.
abstract interface class DeviceLocationService {
  /// Asks for the permission when needed and returns one fix or a failure
  /// within [timeout]. Never throws.
  Future<DeviceLocationResult> currentFix({
    Duration timeout = const Duration(seconds: 15),
  });

  /// Whether the next [currentFix] would show the system permission prompt
  /// (the permission was not granted and may still be asked). The app then
  /// explains first ("Neden konum?", TASK.md P11). Never throws.
  Future<bool> needsPermissionPrompt();
}

/// Android's `checkPermission` reports a permanent refusal as `denied`
/// (only a request tells them apart), so the app remembers, for the life of
/// the process, that a request answered `deniedForever`; the "Neden konum?"
/// sheet is then not shown again before a request that cannot prompt.
abstract final class LocationPermissionMemory {
  static bool _deniedForever = false;

  /// Whether the last location request was refused for good.
  static bool get deniedForever => _deniedForever;

  /// Records the answer of a location permission request.
  static void record(LocationPermission permission) {
    _deniedForever = permission == LocationPermission.deniedForever;
  }

  /// Forgets the refusal (tests).
  static void reset() => _deniedForever = false;
}

/// Asks for the location permission when it is not granted yet (Android
/// and iOS show their prompt only when they still may) and records the
/// answer in [LocationPermissionMemory].
Future<LocationPermission> ensureLocationPermission() async {
  var permission = await Geolocator.checkPermission();
  if (permission == LocationPermission.denied) {
    permission = await Geolocator.requestPermission();
    LocationPermissionMemory.record(permission);
  }
  return permission;
}

/// Largest coordinate uncertainty the API accepts.
const double maxCoordinateUncertaintyM = 100000;

/// Builds a fix from platform values: the accuracy is clamped to
/// 0..100000 m; the altitude is kept only with a valid vertical accuracy
/// and inside -11000..9000 m (API limits).
RawGpsFix? fixFromPlatform({
  required double latitude,
  required double longitude,
  required double accuracy,
  required double altitude,
  required double altitudeAccuracy,
  required bool hasAltitude,
}) {
  final altitudeValid =
      hasAltitude &&
      altitudeAccuracy > 0 &&
      altitude.isFinite &&
      altitude >= -11000 &&
      altitude <= 9000;
  final fix = RawGpsFix(
    latitude: latitude,
    longitude: longitude,
    altitudeM: altitudeValid ? altitude : null,
    accuracyM: accuracy.isFinite && accuracy >= 0
        ? accuracy.clamp(0, maxCoordinateUncertaintyM).toDouble()
        : null,
  );
  return fix.isValid ? fix : null;
}

/// [DeviceLocationService] on the `geolocator` package ("while in use").
final class GeolocatorLocationService implements DeviceLocationService {
  /// Creates the service.
  const GeolocatorLocationService();

  @override
  Future<bool> needsPermissionPrompt() async {
    try {
      if (!await Geolocator.isLocationServiceEnabled()) {
        return false;
      }
      final permission = await Geolocator.checkPermission();
      if (permission != LocationPermission.denied) {
        LocationPermissionMemory.record(permission);
        return false;
      }
      return !LocationPermissionMemory.deniedForever;
    } on Exception {
      return false;
    }
  }

  @override
  Future<DeviceLocationResult> currentFix({
    Duration timeout = const Duration(seconds: 15),
  }) async {
    try {
      if (!await Geolocator.isLocationServiceEnabled()) {
        return const LocationFailed(LocationFailure.serviceDisabled);
      }
      final permission = await ensureLocationPermission();
      if (permission == LocationPermission.denied) {
        return const LocationFailed(LocationFailure.denied);
      }
      if (permission == LocationPermission.deniedForever) {
        return const LocationFailed(LocationFailure.deniedForever);
      }
      final position = await Geolocator.getCurrentPosition(
        locationSettings: LocationSettings(
          accuracy: LocationAccuracy.high,
          timeLimit: timeout,
        ),
      );
      final fix = fixFromPlatform(
        latitude: position.latitude,
        longitude: position.longitude,
        accuracy: position.accuracy,
        altitude: position.altitude,
        altitudeAccuracy: position.altitudeAccuracy,
        hasAltitude: position.hasAltitude,
      );
      return fix == null
          ? const LocationFailed(LocationFailure.unavailable)
          : LocationFixed(fix);
    } on TimeoutException {
      return const LocationFailed(LocationFailure.unavailable);
    } on PermissionDeniedException {
      return const LocationFailed(LocationFailure.denied);
    } on LocationServiceDisabledException {
      return const LocationFailed(LocationFailure.serviceDisabled);
    } on Exception {
      return const LocationFailed(LocationFailure.unavailable);
    }
  }
}

/// Fake-mode [DeviceLocationService]: a fixed position in central Anatolia
/// with 12 m accuracy, or [failure] when set.
final class FakeDeviceLocationService implements DeviceLocationService {
  /// Creates the service.
  FakeDeviceLocationService({
    this.failure,
    this.permissionPromptPending = false,
  });

  /// When set, [currentFix] fails with this reason.
  LocationFailure? failure;

  /// Whether the permission has not been asked yet; the next [currentFix]
  /// "shows the prompt" and clears it.
  bool permissionPromptPending;

  /// Number of [currentFix] calls (tests).
  int calls = 0;

  @override
  Future<bool> needsPermissionPrompt() async => permissionPromptPending;

  @override
  Future<DeviceLocationResult> currentFix({
    Duration timeout = const Duration(seconds: 15),
  }) async {
    calls++;
    permissionPromptPending = false;
    final reason = failure;
    if (reason != null) {
      return LocationFailed(reason);
    }
    return const LocationFixed(
      RawGpsFix(latitude: 39.92, longitude: 32.85, accuracyM: 12),
    );
  }
}
