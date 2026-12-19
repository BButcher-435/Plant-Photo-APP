/// API operations of the auth feature.
library;

import 'package:circuif/core/api/api_operation.dart';

/// `/auth/...` operations.
abstract final class AuthOperations {
  /// `POST /auth/register`.
  static const ApiOperation register = ApiOperation(
    'auth.register',
    'POST',
    '/auth/register',
    auth: AuthMode.none,
  );

  /// `POST /auth/login`.
  static const ApiOperation login = ApiOperation(
    'auth.login',
    'POST',
    '/auth/login',
    auth: AuthMode.none,
  );

  /// `POST /auth/reactivate`.
  static const ApiOperation reactivate = ApiOperation(
    'auth.reactivate',
    'POST',
    '/auth/reactivate',
    auth: AuthMode.none,
  );

  /// `POST /auth/refresh`.
  static const ApiOperation refresh = ApiOperation(
    'auth.refresh',
    'POST',
    '/auth/refresh',
    auth: AuthMode.none,
  );

  /// `POST /auth/logout`.
  static const ApiOperation logout = ApiOperation(
    'auth.logout',
    'POST',
    '/auth/logout',
  );

  /// `POST /auth/logout-all`.
  static const ApiOperation logoutAll = ApiOperation(
    'auth.logoutAll',
    'POST',
    '/auth/logout-all',
  );

  /// `GET /auth/me`.
  static const ApiOperation me = ApiOperation('auth.me', 'GET', '/auth/me');
}
