/// Authentication endpoints.
library;

import 'package:circuif/core/models/user.dart';

/// `/auth/...` operations. Implemented by `HttpAuthRepository` and
/// `FakeAuthRepository`. Errors are `ApiException`s.
///
/// Prefer `SessionController` in the UI: it stores tokens and updates the
/// session state. This interface is the transport it uses.
abstract interface class AuthRepository {
  /// `POST /auth/register` (201).
  Future<AuthResponse> register(RegisterRequest request);

  /// `POST /auth/login`. 403 `account_frozen` / `account_banned` arrive as
  /// `ProblemException`s; `SessionController.signIn` maps them to typed
  /// exceptions.
  Future<AuthResponse> login(LoginRequest request);

  /// `POST /auth/reactivate`: unfreezes a frozen account and signs in.
  Future<AuthResponse> reactivate(ReactivateRequest request);

  /// `POST /auth/refresh` (no bearer, never retried automatically).
  Future<TokenPair> refresh(String refreshToken);

  /// `POST /auth/logout` with the bearer [accessToken].
  Future<void> logout(String accessToken, String refreshToken);

  /// `POST /auth/logout-all` with the bearer [accessToken].
  Future<void> logoutAll(String accessToken);

  /// `GET /auth/me` with the bearer [accessToken].
  Future<UserMe> me(String accessToken);
}
