/// Fake [SettingsRepository] and [AccountRepository] on [FakeBackend].
library;

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_records.dart';
import 'package:circuif/fake_api/settings/fake_settings_world.dart';
import 'package:circuif/features/account/data/account_operations.dart';
import 'package:circuif/features/account/domain/account_models.dart';
import 'package:circuif/features/account/domain/account_repository.dart';
import 'package:circuif/features/settings/data/settings_operations.dart';
import 'package:circuif/features/settings/domain/settings_models.dart';
import 'package:circuif/features/settings/domain/settings_repository.dart';

/// Runs [body] for the user behind a valid access token, after the fake
/// latency and error injection of [operationId].
Future<T> _asUser<T>(
  FakeBackend backend,
  AccessTokenGate gate,
  String operationId,
  T Function(FakeUser user) body,
) => gate.authorized((token) async {
  await backend.call(operationId);
  return body(backend.userForToken(token));
});

/// [SettingsRepository] answering from [FakeSettingsWorld]. Responses go
/// through the same `fromJson` as the HTTP repository.
final class FakeSettingsRepository implements SettingsRepository {
  /// Creates the repository.
  FakeSettingsRepository(this._backend, this._gate)
    : _world = FakeSettingsWorld.of(_backend);

  final FakeBackend _backend;
  final AccessTokenGate _gate;
  final FakeSettingsWorld _world;

  @override
  Future<SettingsOut> getSettings() => _asUser(
    _backend,
    _gate,
    SettingsOperations.get.id,
    (user) => SettingsOut.fromJson(_world.settingsOf(user).toJson()),
  );

  @override
  Future<SettingsOut> updateSettings(SettingsUpdate update) => _asUser(
    _backend,
    _gate,
    SettingsOperations.update.id,
    (user) =>
        SettingsOut.fromJson(_world.updateSettings(user, update).toJson()),
  );

  @override
  Future<void> applyLocationPrecision() => _asUser(
    _backend,
    _gate,
    SettingsOperations.applyLocationPrecision.id,
    _world.applyLocationPrecision,
  );

  @override
  Future<NotificationPreferences> getNotificationPreferences() => _asUser(
    _backend,
    _gate,
    SettingsOperations.notifications.id,
    (user) =>
        NotificationPreferences.fromJson(_world.notificationsOf(user).toJson()),
  );

  @override
  Future<NotificationPreferences> updateNotificationPreferences(
    List<NotificationPreference> items,
  ) => _asUser(
    _backend,
    _gate,
    SettingsOperations.updateNotifications.id,
    (user) => NotificationPreferences.fromJson(
      _world.updateNotifications(user, items).toJson(),
    ),
  );
}

/// [AccountRepository] answering from [FakeSettingsWorld].
final class FakeAccountRepository implements AccountRepository {
  /// Creates the repository.
  FakeAccountRepository(this._backend, this._gate)
    : _world = FakeSettingsWorld.of(_backend);

  final FakeBackend _backend;
  final AccessTokenGate _gate;
  final FakeSettingsWorld _world;

  @override
  Future<AccountOut> getAccount() => _asUser(
    _backend,
    _gate,
    AccountOperations.get.id,
    (user) => AccountOut.fromJson(_world.accountOf(user).toJson()),
  );

  @override
  Future<AccountOut> updateProfile(ProfileUpdate update) => _asUser(
    _backend,
    _gate,
    AccountOperations.updateProfile.id,
    (user) => AccountOut.fromJson(_world.updateProfile(user, update).toJson()),
  );

  @override
  Future<AccountOut> setAvatar(String mediaId) => _asUser(
    _backend,
    _gate,
    AccountOperations.setAvatar.id,
    (user) => AccountOut.fromJson(_world.setAvatar(user, mediaId).toJson()),
  );

  @override
  Future<void> removeAvatar() => _asUser(
    _backend,
    _gate,
    AccountOperations.removeAvatar.id,
    _world.removeAvatar,
  );

  @override
  Future<TokenPair> changePassword({
    required String currentPassword,
    required String newPassword,
  }) => _asUser(
    _backend,
    _gate,
    AccountOperations.changePassword.id,
    (user) => PasswordChangedOut.fromJson(
      asJsonMap(_world.changePassword(user, currentPassword, newPassword)),
    ).tokens,
  );

  @override
  Future<void> freeze(String password) => _asUser(
    _backend,
    _gate,
    AccountOperations.freeze.id,
    (user) => _world.freeze(user, password),
  );

  @override
  Future<void> delete(String password) => _asUser(
    _backend,
    _gate,
    AccountOperations.delete.id,
    (user) => _world.delete(user, password),
  );
}
