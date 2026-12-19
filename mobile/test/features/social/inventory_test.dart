import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/graph/fake_graph_world.dart';
import 'package:circuif/features/profile/data/http_profile_repository.dart';
import 'package:circuif/features/profile/data/profile_operations.dart';
import 'package:circuif/features/profile/domain/profile_models.dart';
import 'package:circuif/features/profile/domain/profile_repository.dart';
import 'package:circuif/features/profile/presentation/inventory_tab.dart';
import 'package:circuif/features/profile/profile_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../helpers/fake_http_adapter.dart';
import 'social_test_app.dart';

final class _Gate implements AccessTokenGate {
  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) =>
      call('tok');
}

Map<String, Object?> _species(
  String id,
  String name,
  String category, {
  bool endemic = false,
  bool protectedSpecies = false,
}) => {
  'id': id,
  'scientific_name': name,
  'common_name_tr': null,
  'common_name_en': null,
  'category_code': category,
  'is_endemic': endemic,
  'is_protected': protectedSpecies,
  'is_location_sensitive': false,
};

/// Shape of `GET /journal/summary` as the running Phase 4 backend answers
/// for the seed user Ayşe (two of her seven categories, ids shortened),
/// plus a no longer active category (names `null`) whose species list is
/// shorter than `unique_species` (the API lists at most 500 per category).
final Map<String, Object?> summaryJson = {
  'totals': {
    'observations': 12,
    'unique_species': 12,
    'first_sightings': 12,
    'endemic_species': 3,
  },
  'categories': [
    {
      'category_code': 'plant',
      'name_tr': 'Bitki',
      'name_en': 'Plant',
      'observations': 1,
      'unique_species': 1,
      'species': [
        {
          'species': {
            'id': 's-origanum',
            'scientific_name': 'Origanum onites',
            'common_name_tr': 'İzmir kekiği',
            'common_name_en': 'Pot marjoram',
            'category_code': 'plant',
            'is_endemic': false,
            'is_protected': false,
            'is_location_sensitive': false,
          },
          'observations': 1,
          'first_observed_at': '2026-06-15T05:20:00Z',
        },
      ],
    },
    {
      'category_code': 'flower',
      'name_tr': 'Çiçek',
      'name_en': 'Flower',
      'observations': 3,
      'unique_species': 2,
      'species': [
        {
          'species': _species(
            's-tulipa',
            'Tulipa sintenisii',
            'flower',
            endemic: true,
          ),
          'observations': 2,
          'first_observed_at': '2026-04-02T09:00:00Z',
        },
        {
          'species': _species(
            's-orchis',
            'Orchis anatolica',
            'flower',
            protectedSpecies: true,
          ),
          'observations': 1,
          'first_observed_at': '2026-05-10T09:00:00Z',
        },
      ],
    },
    {
      'category_code': 'fungus',
      'name_tr': null,
      'name_en': null,
      'observations': 4,
      'unique_species': 3,
      'species': [
        {
          'species': _species('s-amanita', 'Amanita caesarea', 'fungus'),
          'observations': 4,
          'first_observed_at': '2026-10-01T09:00:00Z',
        },
      ],
    },
  ],
};

/// A [ProfileRepository] whose summary answers are scripted per call.
final class _ScriptedProfiles implements ProfileRepository {
  _ScriptedProfiles(this.answers);

  /// Answers in call order: a [JournalSummaryOut] or an error to throw.
  final List<Object> answers;

  final List<String?> calls = [];

  @override
  Future<JournalSummaryOut> summary(String? userId) async {
    calls.add(userId);
    final answer = answers.length > 1 ? answers.removeAt(0) : answers.first;
    if (answer is JournalSummaryOut) {
      return answer;
    }
    throw answer as ApiException;
  }

  @override
  Future<CursorPage<JournalEntryOut>> journal(
    String? userId, {
    String? category,
    String? cursor,
    int limit = 20,
  }) async => const CursorPage(items: []);

  @override
  Future<CursorPage<AwardOut>> awards(
    String? userId, {
    String? cursor,
    int limit = 50,
  }) async => const CursorPage(items: []);

  @override
  Future<List<BadgeOut>> catalogue() async => const [];
}

/// The tab alone under a router whose species page is a stand-in.
Widget _tabApp(ProfileRepository repo, {String? userId}) {
  final router = GoRouter(
    routes: [
      GoRoute(
        path: '/',
        builder: (_, _) => Scaffold(body: InventoryTab(userId: userId)),
      ),
      GoRoute(
        path: AppRoutes.speciesDetailPattern,
        builder: (_, state) => Scaffold(
          body: Text('species:${state.pathParameters['speciesId']}'),
        ),
      ),
    ],
  );
  return ProviderScope(
    overrides: [profileRepositoryProvider.overrideWithValue(repo)],
    child: MaterialApp.router(
      theme: CircuifTheme.light(),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      routerConfig: router,
    ),
  );
}

void main() {
  group('DTO', () {
    test('summary parses categories, null names and species tallies', () {
      final summary = JournalSummaryOut.fromJson(summaryJson);
      expect(summary.totals.observations, 12);
      expect(summary.totals.firstSightings, 12);
      expect(summary.categories.map((c) => c.categoryCode), [
        'plant',
        'flower',
        'fungus',
      ]);
      final flower = summary.categories[1];
      expect(flower.nameTr, 'Çiçek');
      expect(flower.uniqueSpecies, 2);
      expect(flower.observations, 3);
      expect(flower.species.first.species.isEndemic, isTrue);
      expect(flower.species.first.observations, 2);
      expect(flower.species.first.firstObservedAt, DateTime.utc(2026, 4, 2, 9));
      final inactive = summary.categories.last;
      expect(inactive.nameTr, isNull);
      expect(inactive.nameEn, isNull);
      expect(inactive.species, hasLength(1));
      expect(inactive.uniqueSpecies, 3);
      expect(
        summary.categories.first.species.single.species.commonNameTr,
        'İzmir kekiği',
      );
    });
  });

  group('HTTP repository', () {
    late FakeHttpAdapter adapter;
    late HttpProfileRepository repo;

    setUp(() {
      adapter = FakeHttpAdapter((request) {
        if (request.uri.path.contains('/users/hidden/')) {
          return CannedResponse.problem(404, 'user_not_found');
        }
        return CannedResponse.json(200, summaryJson);
      });
      repo = HttpProfileRepository(
        ApiClient(
          baseUrl: 'http://10.0.2.2:8000',
          gate: _Gate.new,
          dio: Dio()..httpClientAdapter = adapter,
          sleep: (_) async {},
          logRequests: false,
        ),
      );
    });

    test('own and other inventory use the documented paths', () async {
      final own = await repo.summary(null);
      final other = await repo.summary('u1');
      expect(own.categories, hasLength(3));
      expect(other.totals.endemicSpecies, 3);
      expect(
        [for (final r in adapter.requests) '${r.method} ${r.uri.path}'],
        ['GET /api/v1/journal/summary', 'GET /api/v1/users/u1/journal/summary'],
      );
      for (final r in adapter.requests) {
        expect(r.uri.queryParameters, isEmpty);
        expect(r.headers['Authorization'], 'Bearer tok');
      }
    });

    test('a hidden inventory surfaces 404 user_not_found', () async {
      await expectLater(
        repo.summary('hidden'),
        throwsA(
          isA<ProblemException>()
              .having((e) => e.status, 'status', 404)
              .having((e) => e.code, 'code', 'user_not_found'),
        ),
      );
    });
  });

  group('fake world', () {
    late FakeBackend backend;
    late FakeGraphWorld world;
    String id(String key) => backend.userIdsByKey[key]!;

    setUp(() {
      backend = newTestBackend();
      world = FakeGraphWorld.of(backend);
    });

    test('categories in display order, species earliest first, counts '
        'match the journal', () {
      final summary = world.summary(id('demo'), id('demo'));
      final journal = world.journal(id('demo'), id('demo'));
      expect(summary.categories, isNotEmpty);
      final display = [for (final c in backend.categories) c.code];
      final codes = [for (final c in summary.categories) c.categoryCode];
      expect(codes, [
        for (final code in display)
          if (codes.contains(code)) code,
      ], reason: 'seeded categories are all active');
      for (final category in summary.categories) {
        final entries = journal
            .where((e) => e.categoryCode == category.categoryCode)
            .toList();
        expect(category.observations, entries.length);
        expect(
          category.uniqueSpecies,
          entries.map((e) => e.species.id).toSet().length,
        );
        expect(category.species, hasLength(category.uniqueSpecies));
        expect(
          category.species.fold<int>(0, (sum, t) => sum + t.observations),
          category.observations,
        );
        for (var i = 1; i < category.species.length; i++) {
          expect(
            category.species[i - 1].firstObservedAt.isAfter(
              category.species[i].firstObservedAt,
            ),
            isFalse,
          );
        }
        for (final tally in category.species) {
          final first = entries
              .where((e) => e.species.id == tally.species.id)
              .map((e) => e.observedAt)
              .reduce((a, b) => a.isBefore(b) ? a : b);
          expect(tally.firstObservedAt, first);
        }
        expect(category.nameTr, isNotNull);
      }
      expect(
        summary.totals.observations,
        summary.categories.fold<int>(0, (s, c) => s + c.observations),
      );
    });

    test('another user sees only what the journal shows them', () {
      final asOther = world.summary(id('demo'), id('elif'));
      final visible = world.journal(id('demo'), id('elif'));
      expect(asOther.totals.observations, visible.length);
      final visibleSpecies = visible.map((e) => e.species.id).toSet();
      for (final category in asOther.categories) {
        for (final tally in category.species) {
          expect(visibleSpecies, contains(tally.species.id));
        }
      }
      expect(
        asOther.totals.observations,
        lessThanOrEqualTo(
          world.summary(id('demo'), id('demo')).totals.observations,
        ),
      );
      expect(
        () => world.summary(id('can'), id('demo')),
        throwsA(isA<ProblemException>().having((e) => e.status, 'status', 404)),
        reason: 'private profile without an accepted follow',
      );
    });
  });

  group('InventoryTab', () {
    testWidgets('sections in API order; the first open; rows open S11', (
      tester,
    ) async {
      tallView(tester);
      final repo = _ScriptedProfiles([JournalSummaryOut.fromJson(summaryJson)]);
      await tester.pumpWidget(_tabApp(repo));
      await tester.pumpAndSettle();

      expect(repo.calls, [null]);
      final sections = find.byWidgetPredicate(
        (w) =>
            w.key is ValueKey<String> &&
            RegExp(r'^inventory\.category\.[a-z]+$')
                .hasMatch((w.key! as ValueKey<String>).value),
      );
      expect(
        [
          for (final e in sections.evaluate())
            (e.widget.key! as ValueKey<String>).value,
        ],
        [
          'inventory.category.plant',
          'inventory.category.flower',
          'inventory.category.fungus',
        ],
      );
      expect(find.text('Çiçek'), findsOneWidget);
      expect(
        tester
            .widget<Text>(
              find.byKey(const ValueKey('inventory.category.flower.counts')),
            )
            .data,
        '2 tür · 3 gözlem',
      );
      expect(find.text('Diğer'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('inventory.species.plant.s-origanum')),
        findsOneWidget,
        reason: 'the first section starts open',
      );
      expect(find.text('İzmir kekiği'), findsOneWidget);
      expect(find.text('İlk: 15 Haziran 2026'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('inventory.species.flower.s-tulipa')),
        findsNothing,
        reason: 'other sections start closed',
      );

      await tester.tap(find.text('Çiçek'));
      await tester.pumpAndSettle();
      final tulipa = find.byKey(
        const ValueKey('inventory.species.flower.s-tulipa'),
      );
      expect(tulipa, findsOneWidget);
      expect(
        find.descendant(of: tulipa, matching: find.text('2 gözlem')),
        findsOneWidget,
      );
      expect(
        find.descendant(of: tulipa, matching: find.text('Endemik')),
        findsOneWidget,
      );
      expect(
        find.descendant(
          of: find.byKey(const ValueKey('inventory.species.flower.s-orchis')),
          matching: find.text('Koruma altında'),
        ),
        findsOneWidget,
      );

      await tester.tap(find.text('Diğer'));
      await tester.pumpAndSettle();
      expect(
        find.descendant(
          of: find.byKey(const ValueKey('inventory.category.fungus.more')),
          matching: find.text('ve 2 tür daha'),
        ),
        findsOneWidget,
      );

      await tester.tap(tulipa);
      await tester.pumpAndSettle();
      expect(find.text('species:s-tulipa'), findsOneWidget);
    });

    testWidgets('own empty inventory', (tester) async {
      final repo = _ScriptedProfiles([
        JournalSummaryOut.fromJson({
          'totals': {
            'observations': 0,
            'unique_species': 0,
            'first_sightings': 0,
            'endemic_species': 0,
          },
          'categories': <Object?>[],
        }),
      ]);
      await tester.pumpWidget(_tabApp(repo));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('inventory.empty')), findsOneWidget);
      expect(
        find.text(
          'Doğrulanan gözlemlerindeki türler burada kategori kategori '
          'listelenecek.',
        ),
        findsOneWidget,
      );
    });

    testWidgets('error with retry, then the inventory', (tester) async {
      final repo = _ScriptedProfiles([
        const NetworkException(),
        JournalSummaryOut.fromJson(summaryJson),
      ]);
      await tester.pumpWidget(_tabApp(repo));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('inventory.error')), findsOneWidget);

      await tester.tap(find.byKey(const ValueKey('inventory.error.retry')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('inventory.error')), findsNothing);
      expect(
        find.byKey(const ValueKey('inventory.category.plant')),
        findsOneWidget,
      );
      expect(repo.calls, [null, null]);
    });

    testWidgets('another user: 404 shows the neutral unavailable state', (
      tester,
    ) async {
      final repo = _ScriptedProfiles([
        const ProblemException(status: 404, code: 'user_not_found'),
      ]);
      await tester.pumpWidget(_tabApp(repo, userId: 'u1'));
      await tester.pumpAndSettle();
      expect(repo.calls, ['u1']);
      expect(
        find.byKey(const ValueKey('inventory.unavailable')),
        findsOneWidget,
      );
      expect(
        find.text('Bu kullanıcının envanteri görüntülenemiyor.'),
        findsOneWidget,
      );
      expect(find.byKey(const ValueKey('inventory.error.retry')), findsNothing);
    });

    testWidgets('own 404 is an error, not a hidden inventory', (tester) async {
      final repo = _ScriptedProfiles([
        const ProblemException(status: 404, code: 'not_found'),
      ]);
      await tester.pumpWidget(_tabApp(repo));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('inventory.error')), findsOneWidget);
      expect(find.byKey(const ValueKey('inventory.unavailable')), findsNothing);
    });

    testWidgets('pull to refresh reloads; a failed reload keeps the data', (
      tester,
    ) async {
      tallView(tester);
      final repo = _ScriptedProfiles([
        JournalSummaryOut.fromJson(summaryJson),
        const NetworkException(),
      ]);
      await tester.pumpWidget(_tabApp(repo));
      await tester.pumpAndSettle();
      await tester.fling(
        find.byKey(const ValueKey('inventory.list')),
        const Offset(0, 400),
        1000,
      );
      await tester.pumpAndSettle();
      expect(repo.calls, [null, null]);
      expect(
        find.byKey(const ValueKey('inventory.category.plant')),
        findsOneWidget,
      );
      expect(find.byType(SnackBar), findsOneWidget);
    });
    testWidgets('an empty inventory can be pulled to refresh', (tester) async {
      final repo = _ScriptedProfiles([
        JournalSummaryOut.fromJson({
          'totals': {
            'observations': 0,
            'unique_species': 0,
            'first_sightings': 0,
            'endemic_species': 0,
          },
          'categories': <Object?>[],
        }),
        JournalSummaryOut.fromJson(summaryJson),
      ]);
      await tester.pumpWidget(_tabApp(repo));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('inventory.empty')), findsOneWidget);

      await tester.fling(
        find.byKey(const ValueKey('inventory.empty')),
        const Offset(0, 400),
        1000,
      );
      await tester.pumpAndSettle();
      expect(repo.calls, [null, null]);
      expect(find.byKey(const ValueKey('inventory.empty')), findsNothing);
      expect(
        find.byKey(const ValueKey('inventory.category.plant')),
        findsOneWidget,
      );
    });

    testWidgets('another user: a 404 on refresh replaces the loaded '
        'inventory with the neutral state', (tester) async {
      tallView(tester);
      final repo = _ScriptedProfiles([
        JournalSummaryOut.fromJson(summaryJson),
        const ProblemException(status: 404, code: 'user_not_found'),
      ]);
      await tester.pumpWidget(_tabApp(repo, userId: 'u1'));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('inventory.category.plant')),
        findsOneWidget,
      );

      await tester.fling(
        find.byKey(const ValueKey('inventory.list')),
        const Offset(0, 400),
        1000,
      );
      await tester.pumpAndSettle();
      expect(repo.calls, ['u1', 'u1']);
      expect(
        find.byKey(const ValueKey('inventory.unavailable')),
        findsOneWidget,
      );
      expect(find.byKey(const ValueKey('inventory.list')), findsNothing);
      expect(
        find.byKey(const ValueKey('inventory.category.plant')),
        findsNothing,
      );
      expect(find.text('Kullanıcı bulunamadı.'), findsNothing);
      expect(find.byType(SnackBar), findsNothing);
    });
  });

  group('profile screens (fake mode)', () {
    late FakeBackend backend;
    late ProviderContainer container;
    String id(String key) => backend.userIdsByKey[key]!;

    setUp(() {
      backend = newTestBackend();
      container = socialContainer(backend);
      addTearDown(container.dispose);
    });

    testWidgets('S12: Envanter tab lists the fake journal by category', (
      tester,
    ) async {
      await socialSignIn(container);
      tallView(tester);
      await tester.pumpWidget(
        socialTestApp(container, initial: AppRoutes.profile),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('profile.tab.inventory')));
      await tester.pumpAndSettle();
      final summary = FakeGraphWorld.of(backend)
          .summary(id('demo'), id('demo'));
      final first = summary.categories.first;
      expect(
        find.byKey(ValueKey('inventory.category.${first.categoryCode}')),
        findsOneWidget,
      );
      final tally = first.species.first;
      final row = find.byKey(
        ValueKey('inventory.species.${first.categoryCode}.${tally.species.id}'),
      );
      expect(row, findsOneWidget);
      await tester.tap(row);
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('speciesDetail.screen')),
        findsOneWidget,
      );
    });

    testWidgets('S13: another user shows the inventory the API allows', (
      tester,
    ) async {
      await socialSignIn(container);
      tallView(tester);
      await tester.pumpWidget(
        socialTestApp(container, initial: AppRoutes.userProfile(id('elif'))),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('userProfile.tab.inventory')));
      await tester.pumpAndSettle();
      final summary = FakeGraphWorld.of(backend)
          .summary(id('elif'), id('demo'));
      expect(summary.categories, isNotEmpty);
      for (final category in summary.categories) {
        expect(
          find.byKey(ValueKey('inventory.category.${category.categoryCode}')),
          findsOneWidget,
        );
      }
    });

    testWidgets('S13: a 404 on the journal names no reason', (tester) async {
      await socialSignIn(container);
      backend.failNext(
        ProfileOperations.userJournal.id,
        const ProblemException(status: 404, code: 'user_not_found'),
      );
      tallView(tester);
      await tester.pumpWidget(
        socialTestApp(container, initial: AppRoutes.userProfile(id('elif'))),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('userProfile.tab.journal')));
      await tester.pumpAndSettle();
      expect(
        find.text('Bu kullanıcının ajandası görüntülenemiyor.'),
        findsOneWidget,
      );
      expect(find.text('Kullanıcı bulunamadı.'), findsNothing);
    });

    testWidgets('S13: a 404 on reload hides the inventory and the header '
        'totals loaded before', (tester) async {
      await socialSignIn(container);
      tallView(tester);
      await tester.pumpWidget(
        socialTestApp(container, initial: AppRoutes.userProfile(id('elif'))),
      );
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('userProfile.totals')),
        findsOneWidget,
      );

      await tester.tap(find.byKey(const ValueKey('userProfile.tab.inventory')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('inventory.list')), findsOneWidget);

      backend.failNext(
        ProfileOperations.userSummary.id,
        const ProblemException(status: 404, code: 'user_not_found'),
      );
      await tester.fling(
        find.byKey(const ValueKey('inventory.list')),
        const Offset(0, 400),
        1000,
      );
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('inventory.unavailable')),
        findsOneWidget,
      );
      expect(find.byKey(const ValueKey('inventory.list')), findsNothing);
      expect(find.byKey(const ValueKey('userProfile.totals')), findsNothing);
      expect(find.text('Kullanıcı bulunamadı.'), findsNothing);
    });

    testWidgets('S13: a 404 on the inventory shows only the neutral state', (
      tester,
    ) async {
      await socialSignIn(container);
      backend.failNext(
        ProfileOperations.userSummary.id,
        const ProblemException(status: 404, code: 'user_not_found'),
      );
      tallView(tester);
      await tester.pumpWidget(
        socialTestApp(container, initial: AppRoutes.userProfile(id('elif'))),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('userProfile.tab.inventory')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('inventory.unavailable')),
        findsOneWidget,
      );
      expect(find.byKey(const ValueKey('inventory.list')), findsNothing);
    });
  });
}
