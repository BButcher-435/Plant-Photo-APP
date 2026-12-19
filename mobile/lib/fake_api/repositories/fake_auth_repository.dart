/// Fake [AuthRepository] on [FakeBackend].
library;

import 'package:circuif/core/models/user.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/features/auth/data/auth_operations.dart';
import 'package:circuif/features/auth/domain/auth_repository.dart';

/// [AuthRepository] answering from the fake world (TASK.md 6.6 rules).
final class FakeAuthRepository implements AuthRepository {
  /// Creates the repository.
  FakeAuthRepository(this._backend);

  final FakeBackend _backend;

  @override
  Future<AuthResponse> register(RegisterRequest request) async {
    await _backend.call(AuthOperations.register.id);
    return AuthResponse.fromJson(_backend.register(request));
  }

  @override
  Future<AuthResponse> login(LoginRequest request) async {
    await _backend.call(AuthOperations.login.id);
    return AuthResponse.fromJson(
      _backend.login(request.email, request.password),
    );
  }

  @override
  Future<AuthResponse> reactivate(ReactivateRequest request) async {
    await _backend.call(AuthOperations.reactivate.id);
    return AuthResponse.fromJson(
      _backend.reactivate(request.email, request.password),
    );
  }

  @override
  Future<TokenPair> refresh(String refreshToken) async {
    await _backend.call(AuthOperations.refresh.id);
    final json = _backend.refresh(refreshToken);
    return TokenPair.fromJson((json['tokens']! as Map).cast<String, Object?>());
  }

  @override
  Future<void> logout(String accessToken, String refreshToken) async {
    await _backend.call(AuthOperations.logout.id);
    _backend.logout(accessToken, refreshToken);
  }

  @override
  Future<void> logoutAll(String accessToken) async {
    await _backend.call(AuthOperations.logoutAll.id);
    _backend.endAllSessions(_backend.userForToken(accessToken).id);
  }

  @override
  Future<UserMe> me(String accessToken) async {
    await _backend.call(AuthOperations.me.id);
    return UserMe.fromJson(_backend.userForToken(accessToken).toMe().toJson());
  }
}
