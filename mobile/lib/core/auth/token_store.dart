/// Storage of the refresh token (the only persisted credential).
library;

import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Persists the refresh token. The access token and `UserMe` live in memory
/// only.
abstract interface class TokenStore {
  /// The stored refresh token, or `null`.
  Future<String?> readRefreshToken();

  /// Stores [token]; completes only after the write finished.
  Future<void> writeRefreshToken(String token);

  /// Deletes the stored token.
  Future<void> clear();
}

/// Platform secure storage (Android Keystore backed).
final class SecureTokenStore implements TokenStore {
  /// Creates a store on [storage].
  SecureTokenStore([FlutterSecureStorage? storage])
    : _storage = storage ?? const FlutterSecureStorage();

  static const String _key = 'circuif.refresh_token';

  final FlutterSecureStorage _storage;

  @override
  Future<String?> readRefreshToken() => _storage.read(key: _key);

  @override
  Future<void> writeRefreshToken(String token) =>
      _storage.write(key: _key, value: token);

  @override
  Future<void> clear() => _storage.delete(key: _key);
}

/// Memory-only store for tests, the Linux test build and fake mode.
final class InMemoryTokenStore implements TokenStore {
  /// Creates a store, optionally holding [initial].
  InMemoryTokenStore([this._token]);

  String? _token;

  /// Number of completed writes (for tests).
  int writes = 0;

  @override
  Future<String?> readRefreshToken() async => _token;

  @override
  Future<void> writeRefreshToken(String token) async {
    _token = token;
    writes++;
  }

  @override
  Future<void> clear() async {
    _token = null;
  }
}
