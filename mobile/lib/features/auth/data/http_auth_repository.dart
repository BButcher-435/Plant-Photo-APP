/// HTTP implementation of [AuthRepository].
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/features/auth/data/auth_operations.dart';
import 'package:circuif/features/auth/domain/auth_repository.dart';

/// [AuthRepository] over [ApiClient].
final class HttpAuthRepository implements AuthRepository {
  /// Creates the repository.
  HttpAuthRepository(this._client);

  final ApiClient _client;

  @override
  Future<AuthResponse> register(RegisterRequest request) async =>
      AuthResponse.fromJson(
        await _client.sendJson(AuthOperations.register, body: request.toJson()),
      );

  @override
  Future<AuthResponse> login(LoginRequest request) async =>
      AuthResponse.fromJson(
        await _client.sendJson(AuthOperations.login, body: request.toJson()),
      );

  @override
  Future<AuthResponse> reactivate(ReactivateRequest request) async =>
      AuthResponse.fromJson(
        await _client.sendJson(
          AuthOperations.reactivate,
          body: request.toJson(),
        ),
      );

  @override
  Future<TokenPair> refresh(String refreshToken) async {
    final json = await _client.sendJson(
      AuthOperations.refresh,
      body: {'refresh_token': refreshToken},
    );
    return TokenPair.fromJson(json.obj('tokens'));
  }

  @override
  Future<void> logout(String accessToken, String refreshToken) =>
      _client.sendVoid(
        AuthOperations.logout,
        body: {'refresh_token': refreshToken},
        retryable: true,
        accessToken: accessToken,
      );

  @override
  Future<void> logoutAll(String accessToken) => _client.sendVoid(
    AuthOperations.logoutAll,
    retryable: true,
    accessToken: accessToken,
  );

  @override
  Future<UserMe> me(String accessToken) async => UserMe.fromJson(
    await _client.sendJson(AuthOperations.me, accessToken: accessToken),
  );
}
