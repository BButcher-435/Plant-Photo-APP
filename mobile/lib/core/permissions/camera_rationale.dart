/// Whether the "Neden kamera?" explanation must come before the camera's
/// system permission prompt (TASK.md P11).
library;

import 'dart:io';

import 'package:circuif/app/env.dart';
import 'package:circuif/app/preferences.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Remembers whether the user has seen the camera explanation. The camera
/// plugin cannot tell whether its permission was asked before, so the app
/// explains once, before the first prompt; a later denial shows the way to
/// the system settings instead.
abstract interface class CameraRationale {
  /// Whether the explanation must be shown before the camera opens.
  bool get needed;

  /// Records that the user continued to the system prompt.
  Future<void> markShown();
}

/// Preference key of [PreferencesCameraRationale].
const String kCameraRationaleShownKey = 'camera_rationale_shown';

/// [CameraRationale] stored in shared_preferences. Without preferences
/// (tests) or on a platform without a camera prompt nothing is explained.
final class PreferencesCameraRationale implements CameraRationale {
  /// Creates the store on [preferences]; [platformPrompts] tells whether
  /// the platform shows a camera permission prompt (Android, iOS).
  PreferencesCameraRationale(
    this._preferences, {
    required this.platformPrompts,
  });

  final SharedPreferences? _preferences;

  /// Whether the platform asks for the camera permission.
  final bool platformPrompts;

  @override
  bool get needed {
    final preferences = _preferences;
    return platformPrompts &&
        preferences != null &&
        !(preferences.getBool(kCameraRationaleShownKey) ?? false);
  }

  @override
  Future<void> markShown() async {
    await _preferences?.setBool(kCameraRationaleShownKey, true);
  }
}

/// [CameraRationale] in memory (the fixture camera of fake mode on the
/// desktop, which asks nothing, and tests).
final class MemoryCameraRationale implements CameraRationale {
  /// Creates the store; [needed] starts as given.
  MemoryCameraRationale({this.needed = false});

  @override
  bool needed;

  @override
  Future<void> markShown() async {
    needed = false;
  }
}

/// The camera explanation state of this device.
final cameraRationaleProvider = Provider<CameraRationale>((ref) {
  if (!Env.useDeviceMedia) {
    return MemoryCameraRationale();
  }
  return PreferencesCameraRationale(
    ref.watch(sharedPreferencesProvider),
    platformPrompts: Platform.isAndroid || Platform.isIOS,
  );
});
