/// HTTP implementation of [SettingsRepository].
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/features/settings/data/settings_operations.dart';
import 'package:circuif/features/settings/domain/settings_models.dart';
import 'package:circuif/features/settings/domain/settings_repository.dart';

/// [SettingsRepository] over [ApiClient].
final class HttpSettingsRepository implements SettingsRepository {
  /// Creates the repository.
  HttpSettingsRepository(this._client);

  final ApiClient _client;

  @override
  Future<SettingsOut> getSettings() async =>
      SettingsOut.fromJson(await _client.getJson(SettingsOperations.get));

  @override
  Future<SettingsOut> updateSettings(SettingsUpdate update) async =>
      SettingsOut.fromJson(
        await _client.sendJson(
          SettingsOperations.update,
          body: update.toJson(),
          retryable: true,
        ),
      );

  @override
  Future<void> applyLocationPrecision() async {
    final json = await _client.sendJson(
      SettingsOperations.applyLocationPrecision,
      retryable: true,
    );
    if (json.strOrNull('status') != 'scheduled') {
      throw const UnexpectedResponseException('location apply status');
    }
  }

  @override
  Future<NotificationPreferences> getNotificationPreferences() async =>
      NotificationPreferences.fromJson(
        await _client.getJson(SettingsOperations.notifications),
      );

  @override
  Future<NotificationPreferences> updateNotificationPreferences(
    List<NotificationPreference> items,
  ) async => NotificationPreferences.fromJson(
    await _client.sendJson(
      SettingsOperations.updateNotifications,
      body: {
        'items': [for (final item in items) item.toJson()],
      },
      retryable: true,
    ),
  );
}
