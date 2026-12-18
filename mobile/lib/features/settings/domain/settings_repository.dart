/// Server-side settings of the signed-in user.
library;

import 'package:circuif/features/settings/domain/settings_models.dart';

/// `/settings/...` operations. Implemented by `HttpSettingsRepository` and
/// `FakeSettingsRepository`. Errors are `ApiException`s.
abstract interface class SettingsRepository {
  /// `GET /settings`.
  Future<SettingsOut> getSettings();

  /// `PATCH /settings` (at least one field, else 422 `empty_update`).
  Future<SettingsOut> updateSettings(SettingsUpdate update);

  /// `POST /settings/location-precision/apply` (202 `scheduled`): applies
  /// the current default location precision to existing observations.
  Future<void> applyLocationPrecision();

  /// `GET /settings/notifications`.
  Future<NotificationPreferences> getNotificationPreferences();

  /// `PATCH /settings/notifications` with one or more kinds.
  Future<NotificationPreferences> updateNotificationPreferences(
    List<NotificationPreference> items,
  );
}
