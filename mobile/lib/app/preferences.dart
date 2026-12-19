/// Local, non-sensitive preferences (theme, reduced motion) stored in
/// shared_preferences.
library;

import 'package:circuif/design_system/motion_policy.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// The loaded `SharedPreferences`; `null` means "do not persist" (tests).
/// `bootstrap()` overrides it with the real instance.
final sharedPreferencesProvider = Provider<SharedPreferences?>((ref) => null);

/// Preference key of the theme mode.
const String kThemeModePreferenceKey = 'theme_mode';

/// The app's theme mode (system, light or dark), persisted locally.
///
/// Settings screens change it with
/// `ref.read(themeModeProvider.notifier).setThemeMode(ThemeMode.dark)`.
final themeModeProvider = NotifierProvider<ThemeModeController, ThemeMode>(
  ThemeModeController.new,
);

/// Holds and persists the [ThemeMode].
class ThemeModeController extends Notifier<ThemeMode> {
  @override
  ThemeMode build() {
    final stored = ref
        .watch(sharedPreferencesProvider)
        ?.getString(kThemeModePreferenceKey);
    return ThemeMode.values.firstWhere(
      (mode) => mode.name == stored,
      orElse: () => ThemeMode.system,
    );
  }

  /// Changes the theme mode and stores it.
  Future<void> setThemeMode(ThemeMode mode) async {
    state = mode;
    await ref
        .read(sharedPreferencesProvider)
        ?.setString(kThemeModePreferenceKey, mode.name);
  }
}

/// Preference key of the in-app "Hareketi azalt" setting.
const String kReduceMotionPreferenceKey = 'reduce_motion';

/// The in-app "Hareketi azalt" setting (DESIGN_SYSTEM.md 9.3), persisted
/// locally like the theme; `CircuifApp` applies it with
/// `MotionPolicyScope`.
final reduceMotionProvider =
    NotifierProvider<ReduceMotionController, ReduceMotion>(
      ReduceMotionController.new,
    );

/// Holds and persists the [ReduceMotion] setting.
class ReduceMotionController extends Notifier<ReduceMotion> {
  @override
  ReduceMotion build() => ReduceMotion.fromName(
    ref.watch(sharedPreferencesProvider)?.getString(kReduceMotionPreferenceKey),
  );

  /// Changes the setting and stores it.
  Future<void> setReduceMotion(ReduceMotion value) async {
    state = value;
    await ref
        .read(sharedPreferencesProvider)
        ?.setString(kReduceMotionPreferenceKey, value.name);
  }
}
