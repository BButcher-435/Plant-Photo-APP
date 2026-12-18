/// Account management of the signed-in user.
library;

import 'package:circuif/core/models/user.dart';
import 'package:circuif/features/account/domain/account_models.dart';

/// `/account/...` operations. Implemented by `HttpAccountRepository` and
/// `FakeAccountRepository`. Errors are `ApiException`s; a wrong current
/// password is 403 `invalid_password` (the session stays).
abstract interface class AccountRepository {
  /// `GET /account`.
  Future<AccountOut> getAccount();

  /// `PATCH /account/profile`.
  Future<AccountOut> updateProfile(ProfileUpdate update);

  /// `PUT /account/avatar` with an uploaded media of purpose `avatar`.
  Future<AccountOut> setAvatar(String mediaId);

  /// `DELETE /account/avatar` (204).
  Future<void> removeAvatar();

  /// `POST /account/password`: returns the new token pair.
  Future<TokenPair> changePassword({
    required String currentPassword,
    required String newPassword,
  });

  /// `POST /account/freeze` (204).
  Future<void> freeze(String password);

  /// `POST /account/delete` (204; immediate and final).
  Future<void> delete(String password);
}
