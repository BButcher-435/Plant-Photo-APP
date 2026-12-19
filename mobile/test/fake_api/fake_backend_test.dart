import 'dart:io';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/media/image_reencoder.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/fake_paging.dart';
import 'package:circuif/features/observations/observations_providers.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

const _password = 'dogaseverim1';

void main() {
  late FakeBackend backend;
  late ProviderContainer c;

  setUp(() async {
    backend = newTestBackend();
    c = ProviderContainer(overrides: coreFakeOverrides(backend));
    addTearDown(c.dispose);
    c.read(sessionControllerProvider);
    await pumpEventQueue();
  });

  Future<UserMe> signIn([String email = 'demo@example.com']) =>
      c.read(sessionControllerProvider.notifier).signIn(email, _password);

  group('fake auth rules', () {
    test('short password is invalid_credentials', () async {
      await expectLater(
        c
            .read(sessionControllerProvider.notifier)
            .signIn('demo@example.com', 'short'),
        throwsA(
          isA<ProblemException>().having(
            (e) => e.code,
            'code',
            'invalid_credentials',
          ),
        ),
      );
    });

    test('register: weak, taken and success', () {
      expect(
        () => backend.register(
          const RegisterRequest(
            email: 'yeni@example.com',
            password: '1234567890',
            username: 'yeni.kisi',
          ),
        ),
        throwsA(
          isA<ProblemException>()
              .having((e) => e.code, 'code', 'weak_password')
              .having((e) => e.weakPasswordIssues, 'issues', ['too_common']),
        ),
      );
      expect(
        () => backend.register(
          const RegisterRequest(
            email: 'yeni@example.com',
            password: 'kisa',
            username: 'yeni.kisi',
          ),
        ),
        throwsA(
          isA<ProblemException>().having(
            (e) => e.weakPasswordIssues,
            'issues',
            ['too_short'],
          ),
        ),
      );
      expect(
        () => backend.register(
          const RegisterRequest(
            email: 'demo@example.com',
            password: _password,
            username: 'baska',
          ),
        ),
        throwsA(
          isA<ProblemException>().having((e) => e.code, 'code', 'email_taken'),
        ),
      );
      expect(
        () => backend.register(
          const RegisterRequest(
            email: 'baska@example.com',
            password: _password,
            username: 'Demo',
          ),
        ),
        throwsA(
          isA<ProblemException>().having(
            (e) => e.code,
            'code',
            'username_taken',
          ),
        ),
      );
      final created = backend.register(
        const RegisterRequest(
          email: 'uzman.kayit@example.com',
          password: _password,
          username: 'kayit',
        ),
      );
      expect((created['user']! as Map)['role'], 'user');
    });

    test('an expert opened at sign-in reviews every category', () {
      backend.login('uzman.hayvan@example.com', _password);
      final expert = backend.userByEmail('uzman.hayvan@example.com')!;
      expect(expert.role, UserRole.expert);
      expect(expert.specialties, [
        for (final category in backend.categories) category.code,
      ]);
      expect(expert.specialties, contains('animal'));
    });

    test('fixture expert and private user exist', () {
      final expert = backend.userByEmail('uzman@example.com')!;
      expect(expert.role, UserRole.expert);
      expect(expert.specialties, ['flower', 'plant', 'tree']);
      expect(
        backend.userByUsername('can.demir')!.profileVisibility,
        ContentVisibility.private,
      );
      expect(backend.users, hasLength(4));
    });

    test('refresh rotation detects reuse and revokes the family', () {
      final auth = backend.login('demo@example.com', _password);
      final tokens = (auth['tokens']! as Map).cast<String, Object?>();
      final first = tokens['refresh_token']! as String;
      backend.refresh(first);
      expect(
        () => backend.refresh(first),
        throwsA(
          isA<ProblemException>().having(
            (e) => e.code,
            'code',
            'refresh_token_reused',
          ),
        ),
      );
      expect(
        () => backend.userForToken(tokens['access_token']! as String),
        throwsA(isA<ProblemException>()),
      );
    });
  });

  group('world', () {
    test('has the demo content of DEMO_MODE.md 3', () {
      expect(backend.species.length, greaterThanOrEqualTo(12));
      expect(backend.observations.length, greaterThanOrEqualTo(28));
      final crocus =
          backend.species[backend.speciesIdsByKey['crocus_ancyrensis']]!;
      expect(crocus.summary.commonNameTr, 'Ankara çiğdemi');
      expect(crocus.summary.isEndemic, isTrue);
      expect(crocus.isSensitive, isTrue);
      expect(
        backend.species.values.map((s) => s.summary.commonNameTr),
        contains('Kızılçam'),
      );
      final statuses = backend.observations.values.map((o) => o.status).toSet();
      expect(
        statuses,
        containsAll(
          ObservationStatus.values.where((s) => s != ObservationStatus.unknown),
        ),
      );
    });

    test(
      'species search folds Turkish letters and validates the query',
      () async {
        await signIn();
        final repo = c.read(speciesRepositoryProvider);
        for (final q in ['cigdem', 'ÇİĞDEM', 'Crocus']) {
          final page = await repo.list(SpeciesQuery(q: q));
          expect(page.items.first.commonNameTr, 'Ankara çiğdemi', reason: q);
          expect(page.nextCursor, isNull);
        }
        await expectLater(
          repo.list(const SpeciesQuery(q: 'ç')),
          throwsA(
            isA<ProblemException>().having(
              (e) => e.code,
              'code',
              'invalid_search_query',
            ),
          ),
        );
      },
    );

    test('species list pages with opaque cursors', () async {
      final repo = c.read(speciesRepositoryProvider);
      final first = await repo.list(const SpeciesQuery(), limit: 5);
      expect(first.items, hasLength(5));
      final second = await repo.list(
        const SpeciesQuery(),
        cursor: first.nextCursor,
        limit: 5,
      );
      expect(second.items.first.id, isNot(first.items.first.id));
      await expectLater(
        repo.list(
          const SpeciesQuery(category: 'tree'),
          cursor: first.nextCursor,
        ),
        throwsA(
          isA<ProblemException>().having(
            (e) => e.code,
            'code',
            'invalid_cursor',
          ),
        ),
      );
      expect(
        () => decodeFakeCursor('%%%', 'x'),
        throwsA(isA<ProblemException>()),
      );
    });

    test('species bookmark and public observations', () async {
      await signIn();
      final repo = c.read(speciesRepositoryProvider);
      final pine = backend.speciesIdsByKey['pinus_brutia']!;
      expect(await repo.isBookmarked(pine), isFalse);
      expect(await repo.bookmark(pine), isTrue);
      expect(await repo.isBookmarked(pine), isTrue);
      await repo.unbookmark(pine);
      expect(await repo.isBookmarked(pine), isFalse);
      final cards = await repo.observations(pine);
      expect(cards.items, isNotEmpty);
      for (final card in cards.items) {
        expect(card.species.id, pine);
      }
    });
  });

  group('privacy of locations', () {
    test(
      'sensitive species are generalized at res 6, hidden is empty',
      () async {
        await signIn('elif.yildiz@example.com');
        final repo = c.read(observationRepositoryProvider);
        final demoId = backend.userIdsByKey['demo']!;
        final crocusId = backend.speciesIdsByKey['crocus_ancyrensis']!;
        final demoCrocus = backend.observations.values.firstWhere(
          (o) => o.ownerId == demoId && o.speciesId == crocusId,
        );
        expect(
          demoCrocus.requestedLocationVisibility,
          LocationVisibility.exact,
        );
        final seen = await repo.get(demoCrocus.id);
        expect(seen.location.visibility, LocationVisibility.generalized);
        expect(seen.location.cell!.resolution, 6);
        expect(seen.location.latitude, isNot(demoCrocus.rawLatitude));
        expect(seen.location.publicAltitudeM, isNull);
        expect(seen.requestedLocationVisibility, isNull);

        final hidden = backend.observations.values.firstWhere(
          (o) =>
              o.ownerId == demoId &&
              o.requestedLocationVisibility == LocationVisibility.hidden,
        );
        final h = await repo.get(hidden.id);
        expect(h.location.latitude, isNull);
        expect(h.location.longitude, isNull);
        expect(h.location.cell, isNull);
      },
    );

    test('others cannot see non-public or unverified observations', () async {
      await signIn('elif.yildiz@example.com');
      final repo = c.read(observationRepositoryProvider);
      final demoId = backend.userIdsByKey['demo']!;
      final private = backend.observations.values.firstWhere(
        (o) => o.ownerId == demoId && o.visibility == ContentVisibility.private,
      );
      final pending = backend.observations.values.firstWhere(
        (o) => o.ownerId == demoId && o.status == ObservationStatus.pending,
      );
      for (final id in [private.id, pending.id]) {
        await expectLater(
          repo.get(id),
          throwsA(
            isA<ProblemException>().having(
              (e) => e.code,
              'code',
              'observation_not_found',
            ),
          ),
        );
      }
    });

    test('a private profile hides the observer name', () async {
      await signIn();
      final canId = backend.userIdsByKey['can']!;
      final obs = backend.observations.values.firstWhere(
        (o) =>
            o.ownerId == canId &&
            o.status == ObservationStatus.verified &&
            o.visibility == ContentVisibility.public,
      );
      final seen = await c.read(observationRepositoryProvider).get(obs.id);
      expect(seen.user, isNull);
    });
  });

  group('observation lifecycle', () {
    Future<String> uploadFixture() async {
      final file = File('assets/fixtures/upload/with_gps.jpg');
      final prepared = await const PackageImageReencoder().prepare(file);
      expect(prepared.contentType, 'image/jpeg');
      return c
          .read(mediaUploaderProvider)
          .upload(prepared, UploadPurpose.observation);
    }

    ObservationCreate body(String mediaId, String? speciesKey) =>
        ObservationCreate(
          mediaId: mediaId,
          latitude: 38.55,
          longitude: 27.41,
          locationSource: LocationSource.exif,
          observedAt: backend.now.subtract(const Duration(hours: 1)),
          suggestedSpeciesId: speciesKey == null
              ? null
              : backend.speciesIdsByKey[speciesKey],
          note: 'Deneme',
        );

    test('non-sensitive public species becomes verified', () async {
      await signIn();
      final repo = c.read(observationRepositoryProvider);
      final mediaId = await uploadFixture();
      final created = await repo.submit(body(mediaId, 'pinus_brutia'));
      expect(created.status, ObservationStatus.pending);
      expect(created.media.thumbUrl, isNull);
      final again = await repo.submit(body(mediaId, 'pinus_brutia'));
      expect(again.id, created.id);

      backend.advance(const Duration(seconds: 3));
      expect((await repo.get(created.id)).status, ObservationStatus.processing);
      backend.advance(const Duration(seconds: 5));
      final done = await repo.get(created.id);
      expect(done.status, ObservationStatus.verified);
      expect(done.species!.scientificName, 'Pinus brutia');
      expect(done.verificationMethod, VerificationMethod.automatic);
      expect(done.media.displayUrl, startsWith('asset://'));
    });

    test('sensitive or unknown species goes to expert review', () async {
      await signIn();
      final repo = c.read(observationRepositoryProvider);
      final changes = <ObservationStatus>[];
      backend.statusListeners.add((o, _) => changes.add(o.status));
      final created = await repo.submit(
        body(await uploadFixture(), 'crocus_ancyrensis'),
      );
      final unknown = await repo.submit(body(await uploadFixture(), null));
      backend.advance(const Duration(seconds: 9));
      expect(
        (await repo.get(created.id)).status,
        ObservationStatus.expertReview,
      );
      expect(
        (await repo.get(unknown.id)).status,
        ObservationStatus.expertReview,
      );
      expect(changes, contains(ObservationStatus.processing));
    });

    test('submit validates media and time', () async {
      await signIn();
      final repo = c.read(observationRepositoryProvider);
      await expectLater(
        repo.submit(body('missing', null)),
        throwsA(
          isA<ProblemException>().having(
            (e) => e.code,
            'code',
            'media_not_found',
          ),
        ),
      );
      final mediaId = await uploadFixture();
      await expectLater(
        repo.submit(
          ObservationCreate(
            mediaId: mediaId,
            latitude: 1,
            longitude: 1,
            locationSource: LocationSource.manual,
            observedAt: backend.now.add(const Duration(hours: 1)),
          ),
        ),
        throwsA(
          isA<ProblemException>().having(
            (e) => e.code,
            'code',
            'invalid_observed_at',
          ),
        ),
      );
    });

    test('mine pages, filters, patches visibility and deletes', () async {
      await signIn();
      final repo = c.read(observationRepositoryProvider);
      final all = await repo.mine(limit: 100);
      expect(all.items, hasLength(11));
      final verified = await repo.mine(status: ObservationStatus.verified);
      expect(
        verified.items.every((o) => o.status == ObservationStatus.verified),
        isTrue,
      );
      final target = verified.items.first;
      final patched = await repo.updateVisibility(
        target.id,
        const ObservationVisibilityUpdate(
          visibility: ContentVisibility.private,
          locationVisibility: LocationVisibility.hidden,
        ),
      );
      expect(patched.visibility, ContentVisibility.private);
      expect(patched.location.visibility, LocationVisibility.hidden);
      expect(patched.requestedLocationVisibility, LocationVisibility.hidden);
      await repo.delete(target.id);
      await expectLater(repo.get(target.id), throwsA(isA<ProblemException>()));
    });
  });

  group('control', () {
    test('failNext and offline', () async {
      final repo = c.read(speciesRepositoryProvider);
      backend.failNext(
        'species.categories',
        const ProblemException(status: 503, code: 'service_unavailable'),
      );
      await expectLater(repo.categories(), throwsA(isA<ProblemException>()));
      expect(await repo.categories(), hasLength(7));
      backend.offline = true;
      await expectLater(repo.categories(), throwsA(isA<NetworkException>()));
    });

    test('reseed restores the world and informs listeners', () async {
      await signIn();
      var resets = 0;
      backend.addResetListener(() => resets++);
      backend.observations.clear();
      backend.reseed();
      expect(resets, 1);
      expect(backend.observations, isNotEmpty);
      expect(backend.userByEmail('demo@example.com'), isNotNull);
    });
  });
}
