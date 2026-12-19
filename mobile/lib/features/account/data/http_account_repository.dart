/// HTTP implementation of [AccountRepository].
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/features/account/data/account_operations.dart';
import 'package:circuif/features/account/domain/account_models.dart';
import 'package:circuif/features/account/domain/account_repository.dart';

/// [AccountRepository] over [ApiClient].
///
/// Password-confirmed calls are never retried automatically: a resend after
/// a lost answer could hit an account that is already frozen or deleted.
final class HttpAccountRepository implements AccountRepository {
  /// Creates the repository.
  HttpAccountRepository(this._client);

  final ApiClient _client;

  @override
  Future<AccountOut> getAccount() async =>
      AccountOut.fromJson(await _client.getJson(AccountOperations.get));

  @override
  Future<AccountOut> updateProfile(ProfileUpdate update) async =>
      AccountOut.fromJson(
        await _client.sendJson(
          AccountOperations.updateProfile,
          body: update.toJson(),
        ),
      );

  @override
  Future<AccountOut> setAvatar(String mediaId) async => AccountOut.fromJson(
    await _client.sendJson(
      AccountOperations.setAvatar,
      body: {'media_id': mediaId},
    ),
  );

  @override
  Future<void> removeAvatar() =>
      _client.sendVoid(AccountOperations.removeAvatar);

  @override
  Future<TokenPair> changePassword({
    required String currentPassword,
    required String newPassword,
  }) async => PasswordChangedOut.fromJson(
    await _client.sendJson(
      AccountOperations.changePassword,
      body: {'current_password': currentPassword, 'new_password': newPassword},
    ),
  ).tokens;

  @override
  Future<void> freeze(String password) =>
      _client.sendVoid(AccountOperations.freeze, body: {'password': password});

  @override
  Future<void> delete(String password) =>
      _client.sendVoid(AccountOperations.delete, body: {'password': password});
}
