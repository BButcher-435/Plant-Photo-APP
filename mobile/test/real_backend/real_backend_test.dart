/// Runs the app's HTTP repositories against a running Phase 1-4 backend.
///
/// Skipped unless `CIRCUIF_REAL_BACKEND_URL` is set (for example
/// `http://127.0.0.1:8000`). The account comes from the environment, never
/// from this file:
///
/// - `CIRCUIF_REAL_BACKEND_EMAIL`, `CIRCUIF_REAL_BACKEND_PASSWORD`: a user
///   with content (read-only checks);
/// - optional `CIRCUIF_REAL_BACKEND_FROZEN_EMAIL` (same password as the
///   first account): a frozen account; login must raise the typed
///   frozen-account error (it is not reactivated);
/// - optional `CIRCUIF_REAL_BACKEND_WRITE_EMAIL`,
///   `CIRCUIF_REAL_BACKEND_WRITE_PASSWORD`: an account whose content may be
///   created and deleted again (post, comment, like, bookmark, photo
///   upload, observation).
///
/// ```sh
/// CIRCUIF_REAL_BACKEND_URL=http://127.0.0.1:8000 \
/// CIRCUIF_REAL_BACKEND_EMAIL=... CIRCUIF_REAL_BACKEND_PASSWORD=... \
/// flutter test test/real_backend
/// ```
@Timeout(Duration(minutes: 3))
library;

import 'dart:io';

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/auth/token_store.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:circuif/core/media/exif_reader.dart';
import 'package:circuif/core/media/image_reencoder.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/features/account/account_providers.dart';
import 'package:circuif/features/account/domain/account_models.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/feed/feed_providers.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/hub_providers.dart';
import 'package:circuif/features/map/map_providers.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:circuif/features/observations/observations_providers.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/posts_providers.dart';
import 'package:circuif/features/profile/domain/profile_models.dart';
import 'package:circuif/features/profile/profile_providers.dart';
import 'package:circuif/features/settings/domain/settings_models.dart';
import 'package:circuif/features/settings/settings_providers.dart';
import 'package:circuif/features/social_graph/social_graph_providers.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/test_h3_service.dart';

final Map<String, String> _env = Platform.environment;
final String? _baseUrl = _env['CIRCUIF_REAL_BACKEND_URL'];
final String? _skip = _baseUrl == null || _baseUrl!.isEmpty
    ? 'CIRCUIF_REAL_BACKEND_URL is not set'
    : (_env['CIRCUIF_REAL_BACKEND_EMAIL'] == null
          ? 'CIRCUIF_REAL_BACKEND_EMAIL is not set'
          : null);
final String? _writeSkip =
    _skip ??
    (_env['CIRCUIF_REAL_BACKEND_WRITE_EMAIL'] == null
        ? 'CIRCUIF_REAL_BACKEND_WRITE_EMAIL is not set'
        : null);

/// A container whose repositories talk HTTP to the backend.
ProviderContainer _container() {
  late final ProviderContainer container;
  container = ProviderContainer(
    overrides: [
      tokenStoreProvider.overrideWithValue(InMemoryTokenStore()),
      apiClientProvider.overrideWith(
        (ref) => ApiClient(
          baseUrl: _baseUrl!,
          gate: () => ref.read(accessTokenGateProvider),
          logRequests: false,
        ),
      ),
    ],
  );
  return container;
}

Future<ProviderContainer> _signedIn(String email, String password) async {
  final container = _container();
  final session = container.read(sessionControllerProvider.notifier);
  await session.restore();
  await session.signIn(email, password);
  expect(container.read(sessionControllerProvider), isA<SessionSignedIn>());
  return container;
}

void main() {
  group('read-only', skip: _skip, () {
    late ProviderContainer c;

    setUpAll(() async {
      c = await _signedIn(
        _env['CIRCUIF_REAL_BACKEND_EMAIL']!,
        _env['CIRCUIF_REAL_BACKEND_PASSWORD'] ?? '',
      );
    });

    tearDownAll(() => c.dispose());

    test(
      'auth: a frozen account is a typed error',
      skip: _env['CIRCUIF_REAL_BACKEND_FROZEN_EMAIL'] == null
          ? 'CIRCUIF_REAL_BACKEND_FROZEN_EMAIL is not set'
          : null,
      () async {
        final container = _container();
        addTearDown(container.dispose);
        final session = container.read(sessionControllerProvider.notifier);
        await session.restore();
        await expectLater(
          session.signIn(
            _env['CIRCUIF_REAL_BACKEND_FROZEN_EMAIL']!,
            _env['CIRCUIF_REAL_BACKEND_PASSWORD'] ?? '',
          ),
          throwsA(isA<AccountFrozenException>()),
        );
      },
    );

    test('auth: me', () async {
      final me = await c.read(sessionControllerProvider.notifier).refreshUser();
      expect(me.username, isNotEmpty);
    });

    test('species: categories, list, detail, observations', () async {
      final repo = c.read(speciesRepositoryProvider);
      final categories = await repo.categories();
      expect(categories, isNotEmpty);
      final page = await repo.list(const SpeciesQuery());
      expect(page.items, isNotEmpty);
      for (final s in page.items) {
        final detail = await repo.detail(s.id);
        expect(detail.id, s.id);
        await repo.observations(s.id);
      }
      if (page.nextCursor != null) {
        await repo.list(const SpeciesQuery(), cursor: page.nextCursor);
      }
      final search = await repo.list(const SpeciesQuery(q: 'la'));
      expect(search.items, isA<List<SpeciesSummary>>());
      await repo.isBookmarked(page.items.first.id);
    });

    test('observations: mine and detail', () async {
      final repo = c.read(observationRepositoryProvider);
      final mine = await repo.mine();
      for (final o in mine.items) {
        final one = await repo.get(o.id);
        expect(one.id, o.id);
      }
      await repo.mine(status: ObservationStatus.verified);
    });

    test('feed: home and explore with paging', () async {
      final repo = c.read(feedRepositoryProvider);
      for (final tab in FeedTab.values) {
        final first = await repo.page(tab);
        if (first.nextCursor != null) {
          await repo.page(tab, cursor: first.nextCursor);
        }
      }
    });

    test(
      'near: feed, discoverable and recent with a resolution-6 cell',
      () async {
        final near = NearCell.parse(spilCell6, const TestH3Service());
        final feed = c.read(feedRepositoryProvider);
        for (final tab in FeedTab.values) {
          await feed.page(tab, near: near);
        }
        final map = c.read(mapRepositoryProvider);
        final discoverable = await map.discoverable(near);
        expect(discoverable.month, inInclusiveRange(1, 12));
        final recent = await map.recent(near, limit: 5);
        expect(recent.items.length, lessThanOrEqualTo(5));
        for (final item in recent.items) {
          expect(item.species.isLocationSensitive, isFalse);
        }
      },
    );

    test('posts: detail, comments, replies, saved, user posts', () async {
      final feed = await c.read(feedRepositoryProvider).page(FeedTab.home);
      final repo = c.read(postRepositoryProvider);
      for (final card in feed.items.take(6)) {
        final post = await repo.get(card.post.id);
        expect(post.post.id, card.post.id);
        final comments = await repo.comments(card.post.id);
        for (final comment in comments.items.take(3)) {
          await repo.replies(comment.id);
        }
      }
      for (final kind in [SavedKind.all, SavedKind.post, SavedKind.species]) {
        await repo.saved(kind: kind);
      }
      final me = c.read(currentUserProvider)!;
      await repo.userPosts(me.id);
    });

    test('profile: inventory of the caller and of followed users', () async {
      void checkSummary(JournalSummaryOut summary) {
        var observations = 0;
        for (final category in summary.categories) {
          observations += category.observations;
          expect(category.species.length, lessThanOrEqualTo(500));
          expect(
            category.species.length,
            lessThanOrEqualTo(category.uniqueSpecies),
          );
          for (var i = 1; i < category.species.length; i++) {
            expect(
              category.species[i - 1].firstObservedAt.isAfter(
                category.species[i].firstObservedAt,
              ),
              isFalse,
              reason: 'species earliest first',
            );
          }
        }
        expect(summary.totals.observations, observations);
      }

      final repo = c.read(profileRepositoryProvider);
      checkSummary(await repo.summary(null));
      final me = c.read(currentUserProvider)!;
      final following = await c
          .read(socialGraphRepositoryProvider)
          .following(me.id);
      for (final item in following.items) {
        try {
          checkSummary(await repo.summary(item.user.id));
        } on ProblemException catch (e) {
          expect(e.status, 404, reason: 'a hidden inventory is a 404');
          expect(e.code, 'user_not_found');
        }
      }
    });

    test('settings and account', () async {
      final settings = c.read(settingsRepositoryProvider);
      await settings.getSettings();
      await settings.getNotificationPreferences();
      final account = await c.read(accountRepositoryProvider).getAccount();
      expect(account.username, isNotEmpty);
    });

    test('messages: conversations, history, unread, sync', () async {
      final repo = c.read(messagesRepositoryProvider);
      final inbox = await repo.listConversations();
      await repo.listConversations(archived: true);
      for (final conversation in inbox.items.take(3)) {
        await repo.getConversation(conversation.id);
        final history = await repo.listMessages(conversation.id);
        for (final m in history.items.take(3)) {
          await repo.getMessage(conversation.id, m.id);
        }
      }
      await repo.unreadCount();
      final sync = await repo.sync();
      await repo.sync(cursor: sync.cursor);
    });

    test(
      'hub: contests, leaderboard, entries, announcements, events',
      () async {
        final repo = c.read(hubRepositoryProvider);
        for (final tab in ContestListTab.values) {
          final page = await repo.contests(tab);
          for (final contest in page.items) {
            final detail = await repo.contest(contest.slug);
            expect(detail.contest.slug, contest.slug);
            await repo.leaderboard(contest.slug);
            if (detail.me?.joined ?? false) {
              await repo.myEntries(contest.slug);
            }
          }
        }
        final announcements = await repo.announcements();
        for (final a in announcements.items) {
          final one = await repo.announcement(a.id);
          expect(one.id, a.id);
        }
        for (final tab in EventListTab.values) {
          final page = await repo.events(tab);
          for (final event in page.items) {
            await repo.event(event.slug);
          }
        }
        await expectLater(
          repo.contest('yok-boyle-bir-yarisma'),
          throwsA(
            isA<ProblemException>().having(
              (e) => e.code,
              'code',
              'contest_not_found',
            ),
          ),
        );
      },
    );
  });

  group('writes (created and deleted again)', skip: _writeSkip, () {
    late ProviderContainer c;

    setUpAll(() async {
      c = await _signedIn(
        _env['CIRCUIF_REAL_BACKEND_WRITE_EMAIL']!,
        _env['CIRCUIF_REAL_BACKEND_WRITE_PASSWORD'] ?? '',
      );
    });

    tearDownAll(() => c.dispose());

    test('note post: like, bookmark, comment, edit, delete', () async {
      final repo = c.read(postRepositoryProvider);
      final created = await repo.create(
        const PostCreate.note(body: 'Gerçek sunucu denetimi notu'),
      );
      try {
        expect(created.post.kind, PostKind.note);
        await repo.like(created.post.id);
        await repo.unlike(created.post.id);
        await repo.bookmark(created.post.id);
        await repo.unbookmark(created.post.id);
        final comment = await repo.createComment(
          created.post.id,
          const CommentCreate(body: 'Denetim yorumu'),
        );
        await repo.deleteComment(comment.id);
        final edited = await repo.update(
          created.post.id,
          const PostUpdate(
            setBody: true,
            body: 'Gerçek sunucu denetimi notu (düzenlendi)',
          ),
        );
        expect(edited.post.editedAt, isNotNull);
      } finally {
        await repo.delete(created.post.id);
      }
    });

    test('photo post and avatar uploads, species bookmark', () async {
      final file = File('assets/fixtures/upload/without_gps.jpg');
      UploadFile upload() => UploadFile(
        file: file,
        contentType: 'image/jpeg',
        byteSize: file.lengthSync(),
      );
      final uploader = c.read(mediaUploaderProvider);
      final posts = c.read(postRepositoryProvider);
      final postMedia = await uploader.upload(upload(), UploadPurpose.post);
      final post = await posts.create(PostCreate.photo(mediaIds: [postMedia]));
      try {
        expect(post.post.kind, PostKind.photo);
        final again = await posts.get(post.post.id);
        expect(again.post.id, post.post.id);
      } finally {
        await posts.delete(post.post.id);
      }

      final accounts = c.read(accountRepositoryProvider);
      final avatarMedia = await uploader.upload(upload(), UploadPurpose.avatar);
      final withAvatar = await accounts.setAvatar(avatarMedia);
      expect(withAvatar.username, isNotEmpty);
      await accounts.removeAvatar();

      final species = c.read(speciesRepositoryProvider);
      final first = (await species.list(const SpeciesQuery())).items.first;
      final wasBookmarked = await species.isBookmarked(first.id);
      if (!wasBookmarked) {
        expect(await species.bookmark(first.id), isTrue);
        await species.unbookmark(first.id);
      }
    });

    test(
      'settings, notification preferences and profile round trips',
      () async {
        final settings = c.read(settingsRepositoryProvider);
        final current = await settings.getSettings();
        final same = await settings.updateSettings(
          SettingsUpdate(
            showInLeaderboards: current.showInLeaderboards,
            locationPrecision: current.locationPrecision,
          ),
        );
        expect(same.showInLeaderboards, current.showInLeaderboards);
        final prefs = await settings.getNotificationPreferences();
        if (prefs.items.isNotEmpty) {
          await settings.updateNotificationPreferences([prefs.items.first]);
        }
        final accounts = c.read(accountRepositoryProvider);
        final account = await accounts.getAccount();
        final updated = await accounts.updateProfile(
          ProfileUpdate(username: account.username),
        );
        expect(updated.username, account.username);
      },
    );

    test('a wrong password is a typed problem', () async {
      final container = _container();
      addTearDown(container.dispose);
      final session = container.read(sessionControllerProvider.notifier);
      await session.restore();
      await expectLater(
        session.signIn(
          _env['CIRCUIF_REAL_BACKEND_WRITE_EMAIL']!,
          'yanlis-sifre-0000',
        ),
        throwsA(
          isA<ProblemException>().having(
            (e) => e.code,
            'code',
            'invalid_credentials',
          ),
        ),
      );
    });

    test('photo upload and observation submit, then delete', () async {
      final file = File('assets/fixtures/upload/with_gps.jpg');
      final metadata = await const PackageExifReader().read(file);
      final gps = metadata.gps!;
      final mediaId = await c
          .read(mediaUploaderProvider)
          .upload(
            UploadFile(
              file: file,
              contentType: 'image/jpeg',
              byteSize: file.lengthSync(),
            ),
            UploadPurpose.observation,
          );
      final repo = c.read(observationRepositoryProvider);
      final submitted = await repo.submit(
        ObservationCreate(
          mediaId: mediaId,
          latitude: gps.latitude,
          longitude: gps.longitude,
          locationSource: LocationSource.exif,
          observedAt: DateTime.now().toUtc().subtract(const Duration(hours: 1)),
          locationVisibility: LocationVisibility.hidden,
          visibility: ContentVisibility.private,
        ),
      );
      try {
        expect(submitted.status, ObservationStatus.pending);
        final again = await repo.get(submitted.id);
        expect(again.id, submitted.id);
        final patched = await repo.updateVisibility(
          submitted.id,
          const ObservationVisibilityUpdate(
            locationVisibility: LocationVisibility.generalized,
          ),
        );
        expect(patched.id, submitted.id);
      } finally {
        await repo.delete(submitted.id);
      }
    });
  });
}
