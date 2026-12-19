/// API operations of the account feature.
library;

import 'package:circuif/core/api/api_operation.dart';

/// `/account/...` operations.
abstract final class AccountOperations {
  /// `GET /account`.
  static const ApiOperation get = ApiOperation(
    'account.get',
    'GET',
    '/account',
  );

  /// `PATCH /account/profile`.
  static const ApiOperation updateProfile = ApiOperation(
    'account.updateProfile',
    'PATCH',
    '/account/profile',
  );

  /// `PUT /account/avatar`.
  static const ApiOperation setAvatar = ApiOperation(
    'account.setAvatar',
    'PUT',
    '/account/avatar',
  );

  /// `DELETE /account/avatar`.
  static const ApiOperation removeAvatar = ApiOperation(
    'account.removeAvatar',
    'DELETE',
    '/account/avatar',
  );

  /// `POST /account/password`.
  static const ApiOperation changePassword = ApiOperation(
    'account.changePassword',
    'POST',
    '/account/password',
  );

  /// `POST /account/freeze`.
  static const ApiOperation freeze = ApiOperation(
    'account.freeze',
    'POST',
    '/account/freeze',
  );

  /// `POST /account/delete`.
  static const ApiOperation delete = ApiOperation(
    'account.delete',
    'POST',
    '/account/delete',
  );
}
