/// Providers of the settings feature.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/fake_api/settings/fake_settings_repository.dart';
import 'package:circuif/features/settings/data/http_settings_repository.dart';
import 'package:circuif/features/settings/domain/settings_models.dart';
import 'package:circuif/features/settings/domain/settings_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Screens of this unit retry through their own "Tekrar dene" button, so
/// providers do not retry failed loads automatically.
Duration? noAutomaticRetry(int retryCount, Object error) => null;

/// The settings transport.
final settingsRepositoryProvider = Provider<SettingsRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeSettingsRepository(
      ref.watch(fakeBackendProvider),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpSettingsRepository(ref.watch(apiClientProvider));
});

/// The signed-in user's server settings (`GET /settings`), reloaded at every
/// session change. Other units may read the default location precision of
/// new observations from it.
final settingsControllerProvider =
    AsyncNotifierProvider.autoDispose<SettingsController, SettingsOut>(
      SettingsController.new,
      retry: noAutomaticRetry,
    );

/// Loads and changes [SettingsOut].
class SettingsController extends AsyncNotifier<SettingsOut> {
  @override
  Future<SettingsOut> build() {
    ref.watch(sessionGenerationProvider);
    return ref.read(settingsRepositoryProvider).getSettings();
  }

  /// Applies [update] at once and sends it (`PATCH /settings`). On failure
  /// the previous values come back and the error is rethrown.
  Future<void> change(SettingsUpdate update) async {
    final previous = state.value;
    if (previous == null || update.isEmpty) {
      return;
    }
    state = AsyncData(previous.apply(update));
    try {
      final saved = await ref
          .read(settingsRepositoryProvider)
          .updateSettings(update);
      if (ref.mounted) {
        state = AsyncData(saved);
      }
    } on ApiException {
      if (ref.mounted) {
        state = AsyncData(previous);
      }
      rethrow;
    }
  }

  /// `POST /settings/location-precision/apply`.
  Future<void> applyLocationPrecisionToExisting() =>
      ref.read(settingsRepositoryProvider).applyLocationPrecision();
}

/// The notification switches (`GET /settings/notifications`).
final notificationPreferencesProvider =
    AsyncNotifierProvider.autoDispose<
      NotificationPreferencesController,
      NotificationPreferences
    >(NotificationPreferencesController.new, retry: noAutomaticRetry);

/// Loads and changes [NotificationPreferences].
class NotificationPreferencesController
    extends AsyncNotifier<NotificationPreferences> {
  @override
  Future<NotificationPreferences> build() {
    ref.watch(sessionGenerationProvider);
    return ref.read(settingsRepositoryProvider).getNotificationPreferences();
  }

  /// Sets the switch of [kind] at once and sends it. On failure the
  /// previous value comes back and the error is rethrown.
  Future<void> setKind(String kind, {required bool inApp}) async {
    final previous = state.value;
    if (previous == null) {
      return;
    }
    state = AsyncData(previous.withKind(kind, inApp: inApp));
    try {
      final saved = await ref
          .read(settingsRepositoryProvider)
          .updateNotificationPreferences([
            NotificationPreference(kind: kind, inApp: inApp),
          ]);
      if (ref.mounted) {
        state = AsyncData(saved);
      }
    } on ApiException {
      if (ref.mounted) {
        state = AsyncData(previous);
      }
      rethrow;
    }
  }
}
