import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/auth/token_store.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/core/time/clock.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/repositories/fake_auth_repository.dart';
import 'package:circuif/features/auth/auth_providers.dart';
import 'package:circuif/features/auth/domain/auth_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

/// Counts the calls that reach the fake server.
final class _CountingAuth implements AuthRepository {
  _CountingAuth(this.inner);

  final FakeAuthRepository inner;
  int calls = 0;
  int refreshes = 0;
  Completer<void>? refreshGate;

  @override
  Future<AuthResponse> login(LoginRequest request) {
    calls++;
    return inner.login(request);
  }

  @override
  Future<AuthResponse> register(RegisterRequest request) {
    calls++;
    return inner.register(request);
  }

  @override
  Future<AuthResponse> reactivate(ReactivateRequest request) {
    calls++;
    return inner.reactivate(request);
  }

  @override
  Future<TokenPair> refresh(String refreshToken) async {
    calls++;
    refreshes++;
    await refreshGate?.future;
    return inner.refresh(refreshToken);
  }

  @override
  Future<void> logout(String accessToken, String refreshToken) {
    calls++;
    return inner.logout(accessToken, refreshToken);
  }

  @override
  Future<void> logoutAll(String accessToken) {
    calls++;
    return inner.logoutAll(accessToken);
  }

  @override
  Future<UserMe> me(String accessToken) {
    calls++;
    return inner.me(accessToken);
  }
}

const _password = 'dogaseverim1';

void main() {
  late FakeClock clock;
  late FakeBackend backend;
  late InMemoryTokenStore store;
  late _CountingAuth auth;

  ProviderContainer makeContainer() {
    final container = ProviderContainer(
      overrides: [
        clockProvider.overrideWithValue(clock),
        fakeBackendProvider.overrideWithValue(backend),
        tokenStoreProvider.overrideWithValue(store),
        authRepositoryProvider.overrideWithValue(auth),
      ],
    );
    addTearDown(container.dispose);
    return container;
  }

  Future<SessionState> settle(ProviderContainer c) async {
    c.read(sessionControllerProvider);
    for (var i = 0; i < 50; i++) {
      await pumpEventQueue();
      final s = c.read(sessionControllerProvider);
      if (s is! SessionUnknown || s.restoreError != null) {
        return s;
      }
    }
    return c.read(sessionControllerProvider);
  }

  setUp(() {
    clock = FakeClock();
    backend = FakeBackend(clock: clock);
    store = InMemoryTokenStore();
    auth = _CountingAuth(FakeAuthRepository(backend));
  });

  test('S01-1: no stored token signs out without any request', () async {
    final c = makeContainer();
    expect(await settle(c), isA<SessionSignedOut>());
    expect(auth.calls, 0);
    expect(c.read(sessionGenerationProvider), 0);
  });

  test(
    'S01-2: a stored token is rotated, persisted and the user loaded',
    () async {
      final first = makeContainer();
      await settle(first);
      await first
          .read(sessionControllerProvider.notifier)
          .signIn('demo@example.com', _password);
      final stored = await store.readRefreshToken();
      expect(stored, isNotNull);

      final second = makeContainer();
      final state = await settle(second);
      expect(state, isA<SessionSignedIn>());
      expect((state as SessionSignedIn).user.username, 'demo');
      final rotated = await store.readRefreshToken();
      expect(rotated, isNot(stored));
      expect(second.read(sessionGenerationProvider), 1);
    },
  );

  test(
    'restore with a reused refresh token ends the session (security)',
    () async {
      final first = makeContainer();
      await settle(first);
      await first
          .read(sessionControllerProvider.notifier)
          .signIn('demo@example.com', _password);
      final original = (await store.readRefreshToken())!;
      backend.refresh(original);

      store = InMemoryTokenStore(original);
      final second = makeContainer();
      final state = await settle(second);
      expect(state, isA<SessionSignedOut>());
      expect(
        (state as SessionSignedOut).reason,
        SignOutReason.sessionEndedSecurity,
      );
      expect(await store.readRefreshToken(), isNull);
    },
  );

  test(
    'restore offline keeps the stored token and reports the error',
    () async {
      store = InMemoryTokenStore('fake-refresh-x');
      backend.offline = true;
      final c = makeContainer();
      final state = await settle(c);
      expect(state, isA<SessionUnknown>());
      expect((state as SessionUnknown).restoreError, isA<NetworkException>());
      expect(await store.readRefreshToken(), 'fake-refresh-x');
    },
  );

  test(
    'sign-in decides the role from the e-mail and bumps the generation',
    () async {
      final c = makeContainer();
      await settle(c);
      final user = await c
          .read(sessionControllerProvider.notifier)
          .signIn('uzman.yeni@example.com', _password);
      expect(user.isExpert, isTrue);
      expect(c.read(currentUserProvider)?.id, user.id);
      expect(c.read(sessionGenerationProvider), 1);
    },
  );

  test(
    'frozen accounts get a typed exception and can be reactivated',
    () async {
      final c = makeContainer();
      await settle(c);
      backend.userByEmail('demo@example.com')!.status = UserStatus.frozen;
      final controller = c.read(sessionControllerProvider.notifier);
      await expectLater(
        controller.signIn('demo@example.com', _password),
        throwsA(isA<AccountFrozenException>()),
      );
      final user = await controller.reactivate('demo@example.com', _password);
      expect(user.status, UserStatus.active);
      expect(c.read(sessionControllerProvider), isA<SessionSignedIn>());
    },
  );

  test('banned accounts get a typed exception', () async {
    final c = makeContainer();
    await settle(c);
    await expectLater(
      c
          .read(sessionControllerProvider.notifier)
          .signIn('yasakli@example.com', _password),
      throwsA(isA<AccountBannedException>()),
    );
    expect(c.read(sessionControllerProvider), isA<SessionSignedOut>());
  });

  test('proactive refresh is single flight', () async {
    final c = makeContainer();
    await settle(c);
    final controller = c.read(sessionControllerProvider.notifier);
    await controller.signIn('demo@example.com', _password);
    clock.advance(const Duration(minutes: 14, seconds: 30));
    auth.refreshGate = Completer<void>();
    final tokens = <String>[];
    final a = controller.authorized((t) async => tokens.add(t));
    final b = controller.authorized((t) async => tokens.add(t));
    await pumpEventQueue();
    auth.refreshGate!.complete();
    await Future.wait([a, b]);
    expect(auth.refreshes, 1);
    expect(tokens.toSet(), hasLength(1));
  });

  test('a 401 refreshes once and resends; a second 401 signs out', () async {
    final c = makeContainer();
    await settle(c);
    final controller = c.read(sessionControllerProvider.notifier);
    await controller.signIn('demo@example.com', _password);

    final seen = <String>[];
    final result = await controller.authorized((token) async {
      seen.add(token);
      if (seen.length == 1) {
        throw const ProblemException(status: 401, code: 'invalid_token');
      }
      return 'ok';
    });
    expect(result, 'ok');
    expect(auth.refreshes, 1);
    expect(seen[0], isNot(seen[1]));

    await expectLater(
      controller.authorized<void>(
        (_) async =>
            throw const ProblemException(status: 401, code: 'token_revoked'),
      ),
      throwsA(isA<SessionExpiredException>()),
    );
    final state = c.read(sessionControllerProvider);
    expect(state, isA<SessionSignedOut>());
    expect((state as SessionSignedOut).reason, SignOutReason.sessionEnded);
    expect(await store.readRefreshToken(), isNull);
  });

  test('sign-out revokes the server session and clears local state', () async {
    final c = makeContainer();
    await settle(c);
    final controller = c.read(sessionControllerProvider.notifier);
    await controller.signIn('demo@example.com', _password);
    late String used;
    await controller.authorized((t) async => used = t);
    await controller.signOut();
    expect(c.read(sessionControllerProvider), isA<SessionSignedOut>());
    expect(await store.readRefreshToken(), isNull);
    expect(c.read(sessionGenerationProvider), 2);
    expect(() => backend.userForToken(used), throwsA(isA<ProblemException>()));
  });

  test('sign-out everywhere ends every session of the account', () async {
    final c = makeContainer();
    await settle(c);
    final controller = c.read(sessionControllerProvider.notifier);
    await controller.signIn('demo@example.com', _password);
    final other = backend.login('demo@example.com', _password);
    final otherAccess = ((other['tokens']! as Map)['access_token']!) as String;
    await controller.signOutEverywhere();
    expect(
      () => backend.userForToken(otherAccess),
      throwsA(
        isA<ProblemException>().having((e) => e.code, 'code', 'token_revoked'),
      ),
    );
  });

  test('adoptTokens persists the new refresh token first', () async {
    final c = makeContainer();
    await settle(c);
    final controller = c.read(sessionControllerProvider.notifier);
    final user = await controller.signIn('demo@example.com', _password);
    final pair = TokenPair.fromJson(backend.issueTokens(user.id));
    await controller.adoptTokens(pair);
    expect(await store.readRefreshToken(), pair.refreshToken);
    late String used;
    await controller.authorized((t) async => used = t);
    expect(used, pair.accessToken);
  });
}
