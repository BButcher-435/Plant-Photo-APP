import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/graph/fake_graph_world.dart';
import 'package:circuif/fake_api/repositories/fake_species_repository.dart';
import 'package:circuif/features/encyclopedia/presentation/species_detail_screen.dart';
import 'package:circuif/features/map/application/map_controller.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:circuif/features/species/domain/species_repository.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:circuif/features/upload/upload_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'social_test_app.dart';

/// Records the `GET /species` queries of the fake repository.
final class _RecordingSpecies implements SpeciesRepository {
  _RecordingSpecies(this._inner);

  final SpeciesRepository _inner;
  final List<({SpeciesQuery query, String? cursor, int limit})> lists = [];

  @override
  Future<List<CategoryOut>> categories() => _inner.categories();

  @override
  Future<CursorPage<SpeciesSummary>> list(
    SpeciesQuery query, {
    String? cursor,
    int limit = 20,
  }) {
    lists.add((query: query, cursor: cursor, limit: limit));
    return _inner.list(query, cursor: cursor, limit: limit);
  }

  @override
  Future<SpeciesDetail> detail(String speciesId) => _inner.detail(speciesId);

  @override
  Future<bool> isBookmarked(String speciesId) => _inner.isBookmarked(speciesId);

  @override
  Future<bool> bookmark(String speciesId) => _inner.bookmark(speciesId);

  @override
  Future<void> unbookmark(String speciesId) => _inner.unbookmark(speciesId);

  @override
  Future<CursorPage<ObservationCardOut>> observations(
    String speciesId, {
    String? cursor,
    int limit = 20,
  }) => _inner.observations(speciesId, cursor: cursor, limit: limit);
}

void main() {
  late FakeBackend backend;
  late ProviderContainer container;
  late _RecordingSpecies species;

  setUp(() async {
    backend = newTestBackend();
    container = socialContainer(
      backend,
      species: speciesRepositoryProvider.overrideWith(
        (ref) => species = _RecordingSpecies(
          FakeSpeciesRepository(backend, ref.read(accessTokenGateProvider)),
        ),
      ),
    );
    addTearDown(container.dispose);
    await socialSignIn(container);
  });

  String user(String key) => backend.userIdsByKey[key]!;
  String speciesId(String key) => backend.speciesIdsByKey[key]!;

  testWidgets('S10-1/2/3: debounced search, filters, iridescent cards', (
    tester,
  ) async {
    tallView(tester);
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.species),
    );
    await tester.pumpAndSettle();
    expect(species.lists.single.query.q, isNull);
    expect(
      find.byKey(
        ValueKey('species.iridescent.${speciesId('crocus_ancyrensis')}'),
      ),
      findsOneWidget,
    );
    expect(
      find.byKey(ValueKey('species.iridescent.${speciesId('pinus_brutia')}')),
      findsNothing,
    );
    expect(
      find.byKey(ValueKey('species.item.${speciesId('pinus_brutia')}')),
      findsOneWidget,
    );

    await tester.enterText(find.byKey(const ValueKey('species.search')), 'a');
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pumpAndSettle();
    expect(species.lists.where((l) => l.query.q != null), isEmpty);
    expect(find.byKey(const ValueKey('species.searchHint')), findsOneWidget);

    await tester.enterText(find.byKey(const ValueKey('species.search')), 'çi');
    await tester.pump(const Duration(milliseconds: 200));
    expect(species.lists.where((l) => l.query.q != null), isEmpty);
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pumpAndSettle();
    final searches = species.lists.where((l) => l.query.q != null).toList();
    expect(searches, hasLength(1));
    expect(searches.single.query.q, 'çi');
    expect(searches.single.cursor, isNull);
    expect(searches.single.limit, 50);

    await tester.enterText(find.byKey(const ValueKey('species.search')), '');
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('species.category.flower')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('species.filter.endemic')));
    await tester.pumpAndSettle();
    final last = species.lists.last.query;
    expect(last.category, 'flower');
    expect(last.endemic, isTrue);
    expect(last.q, isNull);
  });

  testWidgets('S11: months strip, sensitive note, bookmark, observations', (
    tester,
  ) async {
    tallView(tester);
    final crocus = speciesId('crocus_ancyrensis');
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.speciesDetail(crocus)),
    );
    await tester.pumpAndSettle();

    for (final m in [2, 3, 4]) {
      expect(find.byKey(ValueKey('speciesDetail.month.$m.on')), findsOneWidget);
    }
    for (final m in [1, 5, 12]) {
      expect(
        find.byKey(ValueKey('speciesDetail.month.$m.off')),
        findsOneWidget,
      );
    }
    expect(
      find.byKey(const ValueKey('speciesDetail.sensitive')),
      findsOneWidget,
    );
    expect(find.text('Endemik'), findsWidgets);
    expect(find.textContaining('null'), findsNothing);
    // The taxon rank is shown in Turkish, never as the API value.
    expect(find.text('Basamak'), findsOneWidget);
    expect(find.text('Tür'), findsWidgets);
    expect(find.text('species'), findsNothing);

    await tester.tap(find.byKey(const ValueKey('speciesDetail.bookmark')));
    await tester.pumpAndSettle();
    expect(backend.speciesBookmarks, isNotEmpty);
    expect(find.text('Tür kaydedildi.'), findsOneWidget);
  });

  test('every taxon rank has a Turkish label; unknown hides the row', () {
    final l10n = lookupAppLocalizations(const Locale('tr'));
    final labels = {
      for (final rank in TaxonRank.values) rank: taxonRankLabel(l10n, rank),
    };
    expect(labels[TaxonRank.species], 'Tür');
    expect(labels[TaxonRank.subspecies], 'Alttür');
    expect(labels[TaxonRank.genus], 'Cins');
    expect(labels[TaxonRank.unknown], isNull);
    expect(taxonRankLabel(l10n, null), isNull);
    for (final rank in TaxonRank.values) {
      if (rank != TaxonRank.unknown) {
        expect(labels[rank], isNot(rank.wire));
        expect(labels[rank], isNotEmpty);
      }
    }
  });

  testWidgets('S11-2: "Haritada göster" opens the map with the sensitive '
      'species filter', (tester) async {
    tallView(tester);
    final crocus = speciesId('crocus_ancyrensis');
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.speciesDetail(crocus)),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.byKey(const ValueKey('speciesDetail.showOnMap')));
    await tester.pumpAndSettle();
    expect(find.text('stub:${AppRoutes.map}'), findsOneWidget);
    final filter = container.read(mapControllerProvider).species;
    expect(filter?.id, crocus);
    expect(filter?.sensitive, isTrue);
  });

  testWidgets('S11: "Bunu gözlemledim" opens capture with the species '
      'preselected', (tester) async {
    tallView(tester);
    final crocus = speciesId('crocus_ancyrensis');
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.speciesDetail(crocus)),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.byKey(const ValueKey('speciesDetail.observe')));
    await tester.pumpAndSettle();
    expect(find.text('stub:${AppRoutes.capture}'), findsOneWidget);
    expect(
      container.read(captureControllerProvider).preselectedSpecies?.id,
      crocus,
    );
  });

  testWidgets('S11: unknown species shows "Tür bulunamadı."', (tester) async {
    tallView(tester);
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.speciesDetail('missing')),
    );
    await tester.pumpAndSettle();
    expect(find.text('Tür bulunamadı.'), findsOneWidget);
  });

  testWidgets('follow requests: accept adds a follower', (tester) async {
    tallView(tester);
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.followRequests),
    );
    await tester.pumpAndSettle();
    final can = user('can');
    expect(find.byKey(ValueKey('requests.item.$can')), findsOneWidget);
    await tester.tap(find.byKey(ValueKey('requests.accept.$can')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('requests.empty')), findsOneWidget);
    expect(
      FakeGraphWorld.of(backend).edge(can, user('demo'))?.status,
      FollowStatus.accepted,
    );
  });

  testWidgets('own followers list removes a follower after confirmation', (
    tester,
  ) async {
    tallView(tester);
    final demo = user('demo');
    final elif = user('elif');
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.followers(demo)),
    );
    await tester.pumpAndSettle();
    expect(find.byKey(ValueKey('follows.item.$elif')), findsOneWidget);
    await tester.tap(find.byKey(ValueKey('follows.remove.$elif')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Çıkar').last);
    await tester.pumpAndSettle();
    expect(find.byKey(ValueKey('follows.item.$elif')), findsNothing);
    expect(FakeGraphWorld.of(backend).edge(elif, demo), isNull);
  });

  testWidgets('blocked list unblocks', (tester) async {
    final elif = user('elif');
    FakeGraphWorld.of(backend).block(user('demo'), elif);
    tallView(tester);
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.blockedUsers),
    );
    await tester.pumpAndSettle();
    expect(find.byKey(ValueKey('blocked.item.$elif')), findsOneWidget);
    await tester.tap(find.byKey(ValueKey('blocked.unblock.$elif')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('blocked.empty')), findsOneWidget);
  });

  testWidgets('report sheet sends a report that appears in Şikayetlerim', (
    tester,
  ) async {
    tallView(tester);
    final elif = user('elif');
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.userProfile(elif)),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('userProfile.menu')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('userProfile.report')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('report.sheet')), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('report.reason.harassment')));
    await tester.pump();
    await tester.enterText(
      find.byKey(const ValueKey('report.details')),
      'Yorumlarda hakaret ediyor.',
    );
    await tester.tap(find.byKey(const ValueKey('report.submit')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('report.sheet')), findsNothing);
    expect(
      find.text('Şikayetin alındı. Moderatörler inceleyecek.'),
      findsOneWidget,
    );
    final reports = FakeGraphWorld.of(backend).reports;
    expect(reports.last.targetId, elif);
    expect(reports.last.reason, ReportReason.harassment);
    expect(reports.last.details, 'Yorumlarda hakaret ediyor.');

    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.myReports),
    );
    await tester.pumpAndSettle();
    expect(
      find.byKey(ValueKey('reports.item.${reports.last.id}')),
      findsOneWidget,
    );
    final demoId = backend.userIdsByKey['demo'];
    final mine = reports.where((r) => r.reporterId == demoId).toList();
    expect(
      find.text('Açık'),
      findsNWidgets(mine.where((r) => r.status == ReportStatus.open).length),
    );
    expect(find.text('İnceleniyor'), findsOneWidget);
  });

  testWidgets('S14-1: criterion text when description_tr is null', (
    tester,
  ) async {
    tallView(tester);
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.badges),
    );
    await tester.pumpAndSettle();
    expect(find.text('3 endemik tür keşfet'), findsOneWidget);
    expect(find.text('Çiçek kategorisinde 3 farklı tür'), findsOneWidget);
    expect(
      find.byKey(const ValueKey('badgeCatalogue.earned.first_discovery')),
      findsOneWidget,
    );
  });
}
