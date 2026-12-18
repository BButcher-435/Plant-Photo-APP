import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/auth/token_store.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/core/time/clock.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/repositories/fake_auth_repository.dart';
import 'package:circuif/features/auth/auth_providers.dart';
import 'package:circuif/features/auth/domain/auth_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

/// The fake auth server with a refresh counter and an optional gate that
/// holds refresh answers back.
final class _GatedAuth implements AuthRepository {
  _GatedAuth(this.inner);

  final FakeAuthRepository inner;
  int refreshes = 0;
  Completer<void>? refreshGate;

  @override
  Future<AuthResponse> login(LoginRequest request) => inner.login(request);

  @override
  Future<AuthResponse> register(RegisterRequest request) =>
      inner.register(request);

  @override
  Future<AuthResponse> reactivate(ReactivateRequest request) =>
      inner.reactivate(request);

  @override
  Future<TokenPair> refresh(String refreshToken) async {
    refreshes++;
    final pair = await inner.refresh(refreshToken);
    await refreshGate?.future;
    return pair;
  }

  @override
  Future<void> logout(String accessToken, String refreshToken) =>
      inner.logout(accessToken, refreshToken);

  @override
  Future<void> logoutAll(String accessToken) => inner.logoutAll(accessToken);

  @override
  Future<UserMe> me(String accessToken) => inner.me(accessToken);
}

/// A token store whose writes can be held back; a held write lands after
/// a `clear` that was called later, as a platform store may order them.
final class _GatedStore implements TokenStore {
  String? _token;
  Completer<void>? writeGate;
  int writes = 0;

  @override
  Future<String?> readRefreshToken() async => _token;

  @override
  Future<void> writeRefreshToken(String token) async {
    final gate = writeGate;
    if (gate != null) {
      await gate.future;
    }
    _token = token;
    writes++;
  }

  @override
  Future<void> clear() async {
    _token = null;
  }
}

const _password = 'dogaseverim1';
const _revoked = ProblemException(status: 401, code: 'token_revoked');

void main() {
  late FakeClock clock;
  late InMemoryTokenStore store;
  late _GatedAuth auth;
  late ProviderContainer container;
  late SessionController controller;

  setUp(() async {
    clock = FakeClock();
    final backend = FakeBackend(clock: clock);
    store = InMemoryTokenStore();
    auth = _GatedAuth(FakeAuthRepository(backend));
    container = ProviderContainer(
      overrides: [
        clockProvider.overrideWithValue(clock),
        fakeBackendProvider.overrideWithValue(backend),
        tokenStoreProvider.overrideWithValue(store),
        authRepositoryProvider.overrideWithValue(auth),
      ],
    );
    addTearDown(container.dispose);
    container.read(sessionControllerProvider);
    await pumpEventQueue();
    controller = container.read(sessionControllerProvider.notifier);
    await controller.signIn('demo@example.com', _password);
  });

  test('two parallel 401s refresh once even when the second answer comes '
      'after the refresh finished', () async {
    final refused = <String>{};
    final first = Completer<void>();
    final second = Completer<void>();
    late String original;
    Future<String> request(Completer<void> answer) =>
        controller.authorized((token) async {
          await answer.future;
          if (refused.contains(token)) {
            throw _revoked;
          }
          return token;
        });

    await controller.authorized((t) async => original = t);
    refused.add(original);
    final a = request(first);
    final b = request(second);
    await pumpEventQueue();

    first.complete();
    final tokenA = await a;
    expect(auth.refreshes, 1);
    second.complete();
    final tokenB = await b;

    expect(auth.refreshes, 1);
    expect(tokenA, isNot(original));
    expect(tokenB, tokenA);
    expect(container.read(sessionControllerProvider), isA<SessionSignedIn>());
  });

  test('a newer token that is refused too still gets one refresh', () async {
    final refused = <String>{};
    final second = Completer<void>();
    late String original;
    await controller.authorized((t) async => original = t);
    refused.add(original);

    final b = controller.authorized((token) async {
      if (token == original) {
        await second.future;
      }
      if (refused.contains(token)) {
        throw _revoked;
      }
      return token;
    });
    await pumpEventQueue();
    final tokenA = await controller.authorized((token) async {
      if (refused.contains(token)) {
        throw _revoked;
      }
      return token;
    });
    expect(auth.refreshes, 1);
    refused.add(tokenA);
    second.complete();

    final tokenB = await b;
    expect(auth.refreshes, 2);
    expect(tokenB, isNot(anyOf(original, tokenA)));
    expect(container.read(sessionControllerProvider), isA<SessionSignedIn>());
  });

  test(
    'a refresh answer arriving after the session ended is dropped',
    () async {
      clock.advance(const Duration(minutes: 14, seconds: 30));
      final gate = Completer<void>();
      auth.refreshGate = gate;
      final pending = controller.authorized((t) async => t);
      final failed = expectLater(
        pending,
        throwsA(isA<SessionExpiredException>()),
      );
      await pumpEventQueue();
      expect(auth.refreshes, 1);

      await controller.endSessionLocally();
      expect(await store.readRefreshToken(), isNull);

      // A new sign-in does not wait for the refresh of the ended session.
      auth.refreshGate = null;
      await controller.signIn('demo@example.com', _password);
      final stored = await store.readRefreshToken();
      final token = await controller
          .authorized((t) async => t)
          .timeout(const Duration(seconds: 2));
      expect(token, isNotEmpty);

      // The old refresh answers now: nothing of it is stored or used.
      gate.complete();
      await failed;
      expect(await store.readRefreshToken(), stored);
      expect(await controller.authorized((t) async => t), token);
      expect(container.read(sessionControllerProvider), isA<SessionSignedIn>());
    },
  );

  test(
    'a refresh answer arriving after sign-out leaves storage empty',
    () async {
      clock.advance(const Duration(minutes: 14, seconds: 30));
      final gate = Completer<void>();
      auth.refreshGate = gate;
      final pending = controller.authorized((t) async => t);
      final failed = expectLater(
        pending,
        throwsA(isA<SessionExpiredException>()),
      );
      await pumpEventQueue();

      await controller.endSessionLocally();
      gate.complete();
      await failed;

      expect(await store.readRefreshToken(), isNull);
      expect(store.writes, 1);
      expect(
        container.read(sessionControllerProvider),
        isA<SessionSignedOut>(),
      );
    },
  );

  test('a sign-out while the refreshed token is being stored keeps the ended '
      'session out of memory and storage', () async {
    final gated = _GatedStore();
    final backend = FakeBackend(clock: clock);
    final gatedAuth = _GatedAuth(FakeAuthRepository(backend));
    final c = ProviderContainer(
      overrides: [
        clockProvider.overrideWithValue(clock),
        fakeBackendProvider.overrideWithValue(backend),
        tokenStoreProvider.overrideWithValue(gated),
        authRepositoryProvider.overrideWithValue(gatedAuth),
      ],
    );
    addTearDown(c.dispose);
    c.read(sessionControllerProvider);
    await pumpEventQueue();
    final session = c.read(sessionControllerProvider.notifier);
    await session.signIn('demo@example.com', _password);
    expect(gated.writes, 1);

    clock.advance(const Duration(minutes: 14, seconds: 30));
    final gate = Completer<void>();
    gated.writeGate = gate;
    var sent = false;
    final pending = session.authorized((t) async {
      sent = true;
      return t;
    });
    final failed = expectLater(
      pending,
      throwsA(isA<SessionExpiredException>()),
    );
    await pumpEventQueue();
    expect(gatedAuth.refreshes, 1, reason: 'the refresh answered');

    final ended = session.endSessionLocally();
    await pumpEventQueue();
    gate.complete();
    await ended;
    await failed;

    expect(sent, isFalse, reason: 'no request with the ended session');
    expect(await gated.readRefreshToken(), isNull);
    expect(c.read(sessionControllerProvider), isA<SessionSignedOut>());
    await expectLater(
      session.authorized((t) async => t),
      throwsA(isA<SessionExpiredException>()),
    );
  });
}
