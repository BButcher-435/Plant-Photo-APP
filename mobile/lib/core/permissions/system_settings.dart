/// The way to the system settings after a permission was refused for good
/// or the location service is off.
library;

import 'package:circuif/app/env.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:geolocator/geolocator.dart';

/// Opens pages of the system settings app.
abstract interface class SystemSettingsOpener {
  /// The app's own settings page (permissions). `false` when it could not
  /// be opened. Never throws.
  Future<bool> openAppSettings();

  /// The device's location settings. `false` when they could not be
  /// opened. Never throws.
  Future<bool> openLocationSettings();
}

/// [SystemSettingsOpener] on the `geolocator` package.
final class GeolocatorSettingsOpener implements SystemSettingsOpener {
  /// Creates the opener.
  const GeolocatorSettingsOpener();

  @override
  Future<bool> openAppSettings() async {
    try {
      return await Geolocator.openAppSettings();
    } on Exception {
      return false;
    }
  }

  @override
  Future<bool> openLocationSettings() async {
    try {
      return await Geolocator.openLocationSettings();
    } on Exception {
      return false;
    }
  }
}

/// [SystemSettingsOpener] that only counts the requests (fake mode on the
/// desktop, whose fixture camera and location never refuse, and tests).
final class RecordingSettingsOpener implements SystemSettingsOpener {
  /// Number of [openAppSettings] calls.
  int appSettingsOpened = 0;

  /// Number of [openLocationSettings] calls.
  int locationSettingsOpened = 0;

  @override
  Future<bool> openAppSettings() async {
    appSettingsOpened++;
    return true;
  }

  @override
  Future<bool> openLocationSettings() async {
    locationSettingsOpened++;
    return true;
  }
}

/// The system settings of this device.
final systemSettingsOpenerProvider = Provider<SystemSettingsOpener>((ref) {
  if (!Env.useDeviceMedia) {
    return RecordingSettingsOpener();
  }
  return const GeolocatorSettingsOpener();
});
