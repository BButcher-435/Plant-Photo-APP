/// The session: tokens, the signed-in user and the routing state.
library;

import 'dart:async';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/logging/app_logger.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/features/auth/auth_providers.dart';
import 'package:circuif/features/auth/domain/auth_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The session state; the router redirects on it.
final sessionControllerProvider =
    NotifierProvider<SessionController, SessionState>(SessionController.new);

/// Incremented at every sign-in and sign-out. Providers that hold data of
/// the signed-in user `ref.watch` it so that a sign-out drops their state.
final sessionGenerationProvider = NotifierProvider<SessionGeneration, int>(
  SessionGeneration.new,
);

/// The signed-in user, or `null`.
final currentUserProvider = Provider<UserMe?>((ref) {
  final state = ref.watch(sessionControllerProvider);
  return state is SessionSignedIn ? state.user : null;
});

/// The token gate used by `ApiClient` and the fake repositories.
final accessTokenGateProvider = Provider<AccessTokenGate>(
  (ref) => ref.read(sessionControllerProvider.notifier),
);

/// Counter behind [sessionGenerationProvider].
class SessionGeneration extends Notifier<int> {
  @override
  int build() => 0;

  /// Starts a new generation.
  void bump() => state = state + 1;
}

/// Owns the tokens and the [SessionState] (API_NOTES.md section 4).
///
/// - The refresh token is persisted (awaited) before a new access token is
///   used; the access token and the user live in memory only.
/// - Expiry uses the monotonic clock: `arrival + expires_in`.
/// - One refresh at a time (single flight); a refresh is never retried
///   automatically.
/// - A failed refresh with 401 signs the user out with
///   [SignOutReason.sessionEnded] or, for `refresh_token_reused`,
///   [SignOutReason.sessionEndedSecurity].
class SessionController extends Notifier<SessionState>
    implements AccessTokenGate {
  /// Refresh when the access token expires in less than this.
  static const Duration proactiveRefreshMargin = Duration(seconds: 60);

  /// Wait used after a 429 on refresh without `Retry-After`.
  static const Duration defaultRateLimitWait = Duration(seconds: 30);

  String? _accessToken;
  Duration? _accessExpiresAt;
  String? _refreshToken;
  Future<String>? _refreshing;
  Duration? _refreshBlockedUntil;

  AuthRepository get _repo => ref.read(authRepositoryProvider);

  @override
  SessionState build() {
    unawaited(Future<void>.microtask(restore));
    return const SessionUnknown();
  }

  /// The signed-in user, or `null`.
  UserMe? get currentUser {
    final current = state;
    return current is SessionSignedIn ? current.user : null;
  }

  /// Restores the stored session (S01). Without a stored token the state
  /// becomes [SessionSignedOut] without any request. Network errors, 5xx and
  /// 429 keep the stored token and leave [SessionUnknown] with
  /// `restoreError` set; after a 429 one automatic retry follows the wait.
  Future<void> restore() => _restore(allowAutoRetry: true);

  Future<void> _restore({required bool allowAutoRetry}) async {
    if (state is SessionSignedIn) {
      return;
    }
    state = const SessionUnknown();
    String? stored;
    try {
      stored = await ref.read(tokenStoreProvider).readRefreshToken();
    } on Exception catch (e) {
      AppLogger.warn('secure storage unreadable; starting signed out', e);
      stored = null;
    }
    if (!ref.mounted) {
      return;
    }
    if (stored == null) {
      state = const SessionSignedOut();
      return;
    }
    _refreshToken = stored;
    try {
      final access = await _refreshAccessToken();
      final user = await _repo.me(access);
      _enter(user);
    } on SessionExpiredException {
      return;
    } on ProblemException catch (e) {
      if (e.status == 401) {
        await _forceSignOut(SignOutReason.sessionEnded);
        return;
      }
      state = SessionUnknown(restoreError: e);
      if (e.status == 429 && allowAutoRetry) {
        _refreshBlockedUntil = null;
        await Future<void>.delayed(e.retryAfter ?? defaultRateLimitWait);
        if (ref.mounted && state is SessionUnknown) {
          await _restore(allowAutoRetry: false);
        }
      }
    } on ApiException catch (e) {
      state = SessionUnknown(restoreError: e);
    }
  }

  /// `POST /auth/login`. Throws [AccountFrozenException] for 403
  /// `account_frozen`, [AccountBannedException] for 403 `account_banned`,
  /// other failures as [ApiException]s.
  Future<UserMe> signIn(String email, String password) async {
    try {
      final response = await _repo.login(
        LoginRequest(email: email.trim(), password: password),
      );
      await _startSession(response);
      return response.user;
    } on ProblemException catch (e) {
      if (e.code == 'account_frozen') {
        throw AccountFrozenException(e);
      }
      if (e.code == 'account_banned') {
        throw AccountBannedException(e);
      }
      rethrow;
    }
  }

  /// `POST /auth/register`; signs the new account in.
  Future<UserMe> register(RegisterRequest request) async {
    final response = await _repo.register(request);
    await _startSession(response);
    return response.user;
  }

  /// `POST /auth/reactivate` for a frozen account; signs it in.
  Future<UserMe> reactivate(String email, String password) async {
    final response = await _repo.reactivate(
      ReactivateRequest(email: email.trim(), password: password),
    );
    await _startSession(response);
    return response.user;
  }

  /// `POST /auth/logout`, then clears the local session whatever the
  /// outcome.
  Future<void> signOut() async {
    final refresh = _refreshToken;
    if (refresh != null && _accessToken != null) {
      try {
        await authorized((token) => _repo.logout(token, refresh));
      } on ApiException catch (e) {
        AppLogger.warn('logout request failed; signing out locally', e);
      }
    }
    if (ref.mounted && state is! SessionSignedOut) {
      await _forceSignOut(SignOutReason.none);
    }
  }

  /// `POST /auth/logout-all`, then clears the local session. Errors other
  /// than an ended session propagate and keep the session.
  Future<void> signOutEverywhere() async {
    await authorized(_repo.logoutAll);
    await _forceSignOut(SignOutReason.none);
  }

  /// Ends the session on this device without a request (after the account
  /// was frozen or deleted).
  Future<void> endSessionLocally({
    SignOutReason reason = SignOutReason.accountClosed,
  }) => _forceSignOut(reason);

  /// `GET /auth/me`; updates the signed-in user (role, avatar, names).
  Future<UserMe> refreshUser() async {
    final user = await authorized(_repo.me);
    if (ref.mounted && state is SessionSignedIn) {
      state = SessionSignedIn(user);
    }
    return user;
  }

  /// Replaces the in-memory user after a profile change.
  void replaceUser(UserMe user) {
    if (state is SessionSignedIn) {
      state = SessionSignedIn(user);
    }
  }

  /// Adopts a token pair issued outside the auth endpoints (for example
  /// `POST /account/password`): persists the refresh token, then uses the
  /// new access token.
  Future<void> adoptTokens(TokenPair tokens) => _adopt(tokens);

  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) async {
    final token = await _validAccessToken();
    try {
      return await call(token);
    } on ProblemException catch (first) {
      if (!first.isAuthFailure) {
        rethrow;
      }
      final current = _accessToken;
      final String retryToken;
      if (first.code == 'invalid_token' &&
          current != null &&
          current != token &&
          _refreshing == null) {
        retryToken = current;
      } else {
        retryToken = await _refreshAccessToken();
      }
      try {
        final result = await call(retryToken);
        if (first.code == 'token_revoked' && state is SessionSignedIn) {
          unawaited(_refreshUserQuietly());
        }
        return result;
      } on ProblemException catch (second) {
        if (second.status == 401) {
          await _forceSignOut(SignOutReason.sessionEnded);
          throw const SessionExpiredException();
        }
        rethrow;
      }
    }
  }

  Future<void> _refreshUserQuietly() async {
    try {
      await refreshUser();
    } on ApiException catch (e) {
      AppLogger.warn('user refresh after token_revoked failed', e);
    }
  }

  Future<String> _validAccessToken() async {
    final pending = _refreshing;
    if (pending != null) {
      return pending;
    }
    final token = _accessToken;
    final expiresAt = _accessExpiresAt;
    final now = ref.read(clockProvider).monotonic();
    if (token != null &&
        expiresAt != null &&
        expiresAt - now > proactiveRefreshMargin) {
      return token;
    }
    if (_refreshToken == null) {
      throw const SessionExpiredException();
    }
    return _refreshAccessToken();
  }

  Future<String> _refreshAccessToken() {
    final pending = _refreshing;
    if (pending != null) {
      return pending;
    }
    final future = _runRefresh();
    _refreshing = future;
    return future.whenComplete(() {
      if (identical(_refreshing, future)) {
        _refreshing = null;
      }
    });
  }

  Future<String> _runRefresh() async {
    final clock = ref.read(clockProvider);
    final blockedUntil = _refreshBlockedUntil;
    if (blockedUntil != null) {
      final left = blockedUntil - clock.monotonic();
      if (left > Duration.zero) {
        throw ProblemException(
          status: 429,
          code: 'rate_limited',
          retryAfter: Duration(seconds: (left.inMilliseconds / 1000).ceil()),
        );
      }
      _refreshBlockedUntil = null;
    }
    final refresh = _refreshToken;
    if (refresh == null) {
      await _forceSignOut(SignOutReason.sessionEnded);
      throw const SessionExpiredException();
    }
    try {
      final pair = await _repo.refresh(refresh);
      await _adopt(pair);
      return pair.accessToken;
    } on ProblemException catch (e) {
      if (e.code == 'refresh_token_reused') {
        await _forceSignOut(SignOutReason.sessionEndedSecurity);
        throw const SessionExpiredException(security: true);
      }
      if (e.status == 401) {
        await _forceSignOut(SignOutReason.sessionEnded);
        throw const SessionExpiredException();
      }
      if (e.status == 429) {
        _refreshBlockedUntil =
            clock.monotonic() + (e.retryAfter ?? defaultRateLimitWait);
      }
      rethrow;
    }
  }

  Future<void> _adopt(TokenPair pair) async {
    final arrivedAt = ref.read(clockProvider).monotonic();
    await ref.read(tokenStoreProvider).writeRefreshToken(pair.refreshToken);
    _refreshToken = pair.refreshToken;
    _accessToken = pair.accessToken;
    _accessExpiresAt = arrivedAt + Duration(seconds: pair.expiresIn);
  }

  Future<void> _startSession(AuthResponse response) async {
    await _adopt(response.tokens);
    _enter(response.user);
  }

  void _enter(UserMe user) {
    if (!ref.mounted) {
      return;
    }
    state = SessionSignedIn(user);
    ref.read(sessionGenerationProvider.notifier).bump();
  }

  Future<void> _forceSignOut(SignOutReason reason) async {
    _accessToken = null;
    _accessExpiresAt = null;
    _refreshToken = null;
    _refreshBlockedUntil = null;
    await ref.read(tokenStoreProvider).clear();
    if (!ref.mounted) {
      return;
    }
    final wasSignedIn = state is SessionSignedIn;
    state = SessionSignedOut(reason: reason);
    if (wasSignedIn) {
      ref.read(sessionGenerationProvider.notifier).bump();
    }
  }
}
