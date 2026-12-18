import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/retry_policy.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/media/image_reencoder.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/settings/fake_settings_world.dart';
import 'package:circuif/features/account/account_providers.dart';
import 'package:circuif/features/account/data/http_account_repository.dart';
import 'package:circuif/features/account/domain/account_models.dart';
import 'package:circuif/features/settings/data/http_settings_repository.dart';
import 'package:circuif/features/settings/domain/settings_models.dart';
import 'package:circuif/features/settings/settings_providers.dart';
import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../helpers/fake_http_adapter.dart';
import 'account_helpers.dart';

final class _StaticGate implements AccessTokenGate {
  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) =>
      call('tok-1');
}

/// Returns a fixed upload file without touching the disk.
final class _FixedReencoder implements ImageReencoder {
  @override
  Future<UploadFile> prepare(File source) async =>
      UploadFile(file: source, contentType: 'image/jpeg', byteSize: 1024);

  @override
  Future<File> toJpeg(
    File source, {
    int maxEdge = 4096,
    int quality = 85,
  }) async => source;
}

// Shapes copied from the running Phase 4 backend.
const _settingsJson = {
  'profile_visibility': 'public',
  'location_precision': 'exact',
  'messages_from': 'followers',
  'show_in_leaderboards': true,
  'show_journal_publicly': true,
  'language': 'tr',
  'theme': 'system',
};

const _accountJson = {
  'id': '01a287f6-ec8d-75ca-8a25-4276011c4392',
  'email': 'ayse@example.org',
  'role': 'user',
  'status': 'active',
  'username': 'ayse.doga',
  'display_name': 'Ayşe Yılmaz',
  'bio': 'Doğa gözlemcisi.',
  'location_label': 'Manisa',
  'avatar_url': null,
  'specialties': <String>[],
  'created_at': '2026-12-18T07:03:56.300559Z',
};

void main() {
  group('DTOs', () {
    test('SettingsOut parses the server document and applies updates', () {
      final s = SettingsOut.fromJson(_settingsJson);
      expect(s.profileVisibility, ProfileVisibility.public);
      expect(s.locationPrecision, LocationVisibility.exact);
      expect(s.messagesFrom, MessagePermission.followers);
      expect(s.showInLeaderboards, isTrue);
      expect(s.theme, ThemePreference.system);
      expect(s.toJson(), _settingsJson);
      final changed = s.apply(
        const SettingsUpdate(messagesFrom: MessagePermission.nobody),
      );
      expect(changed.messagesFrom, MessagePermission.nobody);
      expect(changed.profileVisibility, ProfileVisibility.public);
    });

    test('unknown enum values parse to unknown and are never sent', () {
      final s = SettingsOut.fromJson({
        ..._settingsJson,
        'profile_visibility': 'friends',
      });
      expect(s.profileVisibility, ProfileVisibility.unknown);
      expect(
        const SettingsUpdate(profileVisibility: ProfileVisibility.unknown)
            .isEmpty,
        isTrue,
      );
    });

    test('SettingsUpdate sends only the given fields', () {
      expect(
        const SettingsUpdate(
          locationPrecision: LocationVisibility.generalized,
          showJournalPublicly: false,
        ).toJson(),
        {'location_precision': 'generalized', 'show_journal_publicly': false},
      );
      expect(const SettingsUpdate().isEmpty, isTrue);
    });

    test('NotificationPreferences parses and toggles one kind', () {
      final prefs = NotificationPreferences.fromJson({
        'channels': ['in_app'],
        'items': [
          {'kind': 'post_liked', 'in_app': true},
          {'kind': 'new_follower', 'in_app': false},
        ],
      });
      expect(prefs.items.first.inApp, isTrue);
      final off = prefs.withKind('post_liked', inApp: false);
      expect(off.items.map((i) => i.inApp), [false, false]);
    });

    test('AccountOut parses and becomes the session user', () {
      final a = AccountOut.fromJson(_accountJson);
      expect(a.locationLabel, 'Manisa');
      expect(a.createdAt.isUtc, isTrue);
      final me = a.toUserMe();
      expect(me.username, 'ayse.doga');
      expect(me.displayName, 'Ayşe Yılmaz');
      expect(AccountOut.fromJson(a.toJson()).toJson(), a.toJson());
    });

    test('ProfileUpdate clears blank optional fields with null', () {
      const update = ProfileUpdate(displayName: '  ', bio: ' Merhaba ');
      expect(update.toJson(), {'display_name': null, 'bio': 'Merhaba'});
      expect(const ProfileUpdate().isEmpty, isTrue);
      expect(const ProfileUpdate(username: ' yeni.ad ').toJson(), {
        'username': 'yeni.ad',
      });
    });
  });

  group('HTTP repositories', () {
    late FakeHttpAdapter adapter;
    late ApiClient client;

    setUp(() {
      adapter = FakeHttpAdapter((_) => const CannedResponse(204));
      client = ApiClient(
        baseUrl: 'http://10.0.2.2:8000',
        gate: _StaticGate.new,
        dio: Dio()..httpClientAdapter = adapter,
        retryPolicy: RetryPolicy(random: Random(1)),
        sleep: (_) async {},
        logRequests: false,
      );
    });

    test('PATCH /settings sends the update and parses the answer', () async {
      adapter.handler = (_) => CannedResponse.json(200, {
        ..._settingsJson,
        'messages_from': 'nobody',
      });
      final saved = await HttpSettingsRepository(client).updateSettings(
        const SettingsUpdate(messagesFrom: MessagePermission.nobody),
      );
      expect(saved.messagesFrom, MessagePermission.nobody);
      final request = adapter.requests.single;
      expect(request.method, 'PATCH');
      expect(request.uri.path, '/api/v1/settings');
      expect(jsonDecode(request.body), {'messages_from': 'nobody'});
      expect(request.headers['Authorization'], 'Bearer tok-1');
    });

    test('location apply and notification preferences', () async {
      adapter.handler = (r) => r.uri.path.endsWith('/apply')
          ? CannedResponse.json(202, {'status': 'scheduled'})
          : CannedResponse.json(200, {
              'channels': ['in_app'],
              'items': [
                {'kind': 'post_liked', 'in_app': false},
              ],
            });
      final repo = HttpSettingsRepository(client);
      await repo.applyLocationPrecision();
      final prefs = await repo.updateNotificationPreferences(const [
        NotificationPreference(kind: 'post_liked', inApp: false),
      ]);
      expect(prefs.items.single.inApp, isFalse);
      expect(adapter.requests.first.method, 'POST');
      expect(
        adapter.requests.first.uri.path,
        '/api/v1/settings/location-precision/apply',
      );
      expect(jsonDecode(adapter.requests.last.body), {
        'items': [
          {'kind': 'post_liked', 'in_app': false},
        ],
      });
    });

    test('account calls use the documented paths and bodies', () async {
      adapter.handler = (r) => switch (r.uri.path) {
        '/api/v1/account/password' => CannedResponse.json(200, {
          'tokens': {
            'access_token': 'a2',
            'token_type': 'bearer',
            'expires_in': 900,
            'refresh_token': 'r2',
            'refresh_expires_in': 2592000,
          },
        }),
        '/api/v1/account/avatar' when r.method == 'PUT' => CannedResponse.json(
          200,
          {..._accountJson, 'avatar_url': 'http://127.0.0.1:19400/a.webp'},
        ),
        _ => const CannedResponse(204),
      };
      final repo = HttpAccountRepository(client);
      final tokens = await repo.changePassword(
        currentPassword: 'eski-sifre-123',
        newPassword: 'yeni-sifre-456',
      );
      expect(tokens.refreshToken, 'r2');
      final account = await repo.setAvatar('m-1');
      expect(account.avatarUrl, isNotNull);
      await repo.removeAvatar();
      await repo.freeze('eski-sifre-123');
      await repo.delete('eski-sifre-123');
      expect(
        adapter.requests.map((r) => '${r.method} ${r.uri.path}').toList(),
        [
          'POST /api/v1/account/password',
          'PUT /api/v1/account/avatar',
          'DELETE /api/v1/account/avatar',
          'POST /api/v1/account/freeze',
          'POST /api/v1/account/delete',
        ],
      );
      expect(jsonDecode(adapter.requests[0].body), {
        'current_password': 'eski-sifre-123',
        'new_password': 'yeni-sifre-456',
      });
      expect(jsonDecode(adapter.requests[1].body), {'media_id': 'm-1'});
      expect(jsonDecode(adapter.requests[3].body), {
        'password': 'eski-sifre-123',
      });
    });

    test('wrong password arrives as 403 invalid_password', () async {
      adapter.handler = (_) => CannedResponse.problem(403, 'invalid_password');
      await expectLater(
        HttpAccountRepository(client).freeze('yanlis-sifre-1'),
        throwsA(
          isA<ProblemException>().having(
            (e) => e.code,
            'code',
            'invalid_password',
          ),
        ),
      );
      expect(adapter.requests, hasLength(1));
    });
  });

  group('fake repositories and controllers', () {
    late FakeBackend backend;
    late ProviderContainer c;

    setUp(() async {
      backend = newTestBackend();
      c = accountContainer(
        backend,
        extra: [imageReencoderProvider.overrideWithValue(_FixedReencoder())],
      );
      await signInDemo(c);
    });

    tearDown(() => c.dispose());

    test('settings change updates the fake world and rolls back', () async {
      final settings = await c.read(settingsControllerProvider.future);
      expect(settings.profileVisibility, ProfileVisibility.public);
      await c
          .read(settingsControllerProvider.notifier)
          .change(
            const SettingsUpdate(profileVisibility: ProfileVisibility.private),
          );
      final user = backend.users[c.read(currentUserProvider)!.id]!;
      expect(user.profileVisibility, ContentVisibility.private);
      expect(
        c.read(settingsControllerProvider).value!.profileVisibility,
        ProfileVisibility.private,
      );

      backend.failNext('settings.update', const NetworkException());
      await expectLater(
        c
            .read(settingsControllerProvider.notifier)
            .change(const SettingsUpdate(showInLeaderboards: false)),
        throwsA(isA<NetworkException>()),
      );
      expect(
        c.read(settingsControllerProvider).value!.showInLeaderboards,
        isTrue,
      );
    });

    test('location precision is applied to own observations', () async {
      await c.read(settingsControllerProvider.future);
      await c
          .read(settingsControllerProvider.notifier)
          .change(
            const SettingsUpdate(locationPrecision: LocationVisibility.hidden),
          );
      await c
          .read(settingsControllerProvider.notifier)
          .applyLocationPrecisionToExisting();
      final me = c.read(currentUserProvider)!.id;
      final own = backend.observations.values.where((o) => o.ownerId == me);
      expect(own, isNotEmpty);
      expect(
        own.every(
          (o) => o.requestedLocationVisibility == LocationVisibility.hidden,
        ),
        isTrue,
      );
      expect(FakeSettingsWorld.of(backend).locationApplyCount, 1);
    });

    test('notification switches persist per kind', () async {
      final prefs = await c.read(notificationPreferencesProvider.future);
      expect(prefs.items, hasLength(notificationKinds.length));
      await c
          .read(notificationPreferencesProvider.notifier)
          .setKind('post_liked', inApp: false);
      c.invalidate(notificationPreferencesProvider);
      final again = await c.read(notificationPreferencesProvider.future);
      expect(
        again.items.firstWhere((i) => i.kind == 'post_liked').inApp,
        isFalse,
      );
    });

    test('profile update replaces the session user; username_taken', () async {
      await c.read(accountControllerProvider.future);
      await c
          .read(accountControllerProvider.notifier)
          .updateProfile(
            const ProfileUpdate(displayName: 'Deniz Doğa', bio: ''),
          );
      expect(c.read(currentUserProvider)!.displayName, 'Deniz Doğa');
      expect(c.read(accountControllerProvider).value!.bio, isNull);
      await expectLater(
        c
            .read(accountControllerProvider.notifier)
            .updateProfile(const ProfileUpdate(username: 'uzman.ayse')),
        throwsA(
          isA<ProblemException>().having(
            (e) => e.code,
            'code',
            'username_taken',
          ),
        ),
      );
    });

    test('avatar upload with purpose avatar, then removal', () async {
      await c.read(accountControllerProvider.future);
      await c
          .read(accountControllerProvider.notifier)
          .uploadAvatar(File('unused.jpg'));
      final url = c.read(currentUserProvider)!.avatarUrl;
      expect(url, startsWith('asset://'));
      expect(backend.media.values.single.purpose, UploadPurpose.avatar);
      await c.read(accountControllerProvider.notifier).removeAvatar();
      expect(c.read(currentUserProvider)!.avatarUrl, isNull);
    });

    test('password change adopts new tokens and keeps the session', () async {
      await c
          .read(accountActionsProvider)
          .changePassword(
            currentPassword: testPassword,
            newPassword: 'yepyeni-sifre-42',
          );
      final account = await c.read(accountRepositoryProvider).getAccount();
      expect(account.username, 'demo');
      expect(c.read(sessionControllerProvider), isA<SessionSignedIn>());
    });

    test('wrong password keeps the session', () async {
      await expectLater(
        c.read(accountActionsProvider).freeze('kisa'),
        throwsA(isA<ProblemException>().having((e) => e.status, 'status', 403)),
      );
      expect(c.read(sessionControllerProvider), isA<SessionSignedIn>());
    });

    test('freeze, frozen login, reactivate', () async {
      final actions = c.read(accountActionsProvider);
      await actions.freeze(testPassword);
      await actions.endClosedSession();
      final state = c.read(sessionControllerProvider);
      expect(state, isA<SessionSignedOut>());
      expect((state as SessionSignedOut).reason, SignOutReason.accountClosed);
      final session = c.read(sessionControllerProvider.notifier);
      await expectLater(
        session.signIn('demo@example.com', testPassword),
        throwsA(isA<AccountFrozenException>()),
      );
      await session.reactivate('demo@example.com', testPassword);
      expect(c.read(sessionControllerProvider), isA<SessionSignedIn>());
    });

    test('deleted accounts cannot sign in again', () async {
      final actions = c.read(accountActionsProvider);
      await actions.delete(testPassword);
      await actions.endClosedSession();
      await expectLater(
        c
            .read(sessionControllerProvider.notifier)
            .signIn('demo@example.com', testPassword),
        throwsA(
          isA<ProblemException>().having(
            (e) => e.code,
            'code',
            'invalid_credentials',
          ),
        ),
      );
    });

    test('reseed clears the settings world', () async {
      await c
          .read(settingsControllerProvider.notifier)
          .change(const SettingsUpdate(showJournalPublicly: false));
      backend.reseed();
      await c.read(sessionControllerProvider.notifier).endSessionLocally();
      await signInDemo(c);
      final settings = await c.read(settingsControllerProvider.future);
      expect(settings.showJournalPublicly, isTrue);
    });
  });
}
