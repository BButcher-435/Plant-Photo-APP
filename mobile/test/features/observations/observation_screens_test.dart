import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/features/observations/domain/observation_repository.dart';
import 'package:circuif/features/observations/observations_providers.dart';
import 'package:circuif/features/observations/presentation/my_observations_screen.dart';
import 'package:circuif/features/observations/presentation/observation_detail_screen.dart';
import 'package:circuif/features/observations/presentation/observation_location_view.dart';
import 'package:circuif/features/observations/presentation/observation_sync.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../upload/capture_test_helpers.dart';

/// Observations served from memory; records calls.
final class StubObservations implements ObservationRepository {
  StubObservations(this.log);

  final CallLog log;
  final Map<String, List<ObservationOut>> sequences = {};
  final List<ObservationOut> mineItems = [];

  @override
  Future<ObservationOut> get(String observationId) async {
    log.gets.add(observationId);
    final seq = sequences[observationId];
    if (seq == null || seq.isEmpty) {
      throw const ProblemException(status: 404, code: 'observation_not_found');
    }
    return seq.length == 1 ? seq.first : seq.removeAt(0);
  }

  @override
  Future<CursorPage<ObservationOut>> mine({
    ObservationStatus? status,
    String? cursor,
    int limit = 20,
  }) async {
    log.mineStatuses.add(status);
    log.mineCursors.add(cursor);
    return CursorPage(
      items: [
        for (final o in mineItems)
          if (status == null || o.status == status) o,
      ],
    );
  }

  @override
  Future<void> delete(String observationId) async {
    log.deletes.add(observationId);
    mineItems.removeWhere((o) => o.id == observationId);
  }

  @override
  Future<ObservationOut> submit(ObservationCreate body) =>
      throw UnimplementedError();

  @override
  Future<ObservationOut> updateVisibility(
    String observationId,
    ObservationVisibilityUpdate update,
  ) async {
    log.patches.add(update.toJson());
    return sequences[observationId]!.last;
  }
}

const _lat = 38.61234;
const _lng = 27.41234;

ObservationOut obs({
  required String id,
  String? userId,
  String status = 'verified',
  String locationVisibility = 'generalized',
  bool speciesKnown = true,
  bool suggestedOnly = false,
  bool sensitive = false,
  bool owner = true,
}) {
  final species = {
    'id': 'sp1',
    'scientific_name': 'Origanum onites',
    'common_name_tr': 'İzmir kekiği',
    'common_name_en': null,
    'category_code': 'plant',
    'is_endemic': false,
    'is_protected': false,
    'is_location_sensitive': sensitive,
  };
  return ObservationOut.fromJson({
    'id': id,
    'user': userId == null
        ? null
        : {
            'id': userId,
            'username': 'demo',
            'display_name': 'Deniz Demo',
            'avatar_url': null,
          },
    'status': status,
    'category_code': 'plant',
    'species': speciesKnown && !suggestedOnly ? species : null,
    'suggested_species': suggestedOnly ? species : null,
    'confidence_score': status == 'verified' ? 0.87 : null,
    'rejection_reason': null,
    'verification_method': status == 'verified' ? 'automatic' : null,
    'verified_at': status == 'verified' ? '2026-04-12T07:20:00Z' : null,
    'observed_at': '2026-04-11T07:15:00Z',
    'created_at': '2026-04-12T07:10:00Z',
    'visibility': 'public',
    'note': null,
    'media': {
      'thumb_url': 'asset://assets/fixtures/images/species_origanum_onites.jpg',
      'display_url':
          'asset://assets/fixtures/images/species_origanum_onites.jpg',
    },
    'location': switch (locationVisibility) {
      'hidden' => {
        'visibility': 'hidden',
        'latitude': null,
        'longitude': null,
        'public_altitude_m': null,
        'cell': null,
      },
      _ => {
        'visibility': locationVisibility,
        'latitude': _lat,
        'longitude': _lng,
        'public_altitude_m': null,
        'cell': {'h3': '871e6c1a3ffffff', 'resolution': 7},
      },
    },
    'requested_location_visibility': userId == null || !owner
        ? null
        : 'generalized',
  });
}

void main() {
  late CaptureHarness h;
  late StubObservations stub;

  setUp(() async {
    h = await CaptureHarness.create(
      observations: (world, log, ref) => stub = StubObservations(log),
    );
    h.container.read(observationRepositoryProvider);
  });

  tearDown(() => h.container.dispose());

  List<RouteBase> routes() => [
    GoRoute(path: '/', builder: (context, state) => const SizedBox()),
    GoRoute(
      path: AppRoutes.myObservations,
      builder: (context, state) => const MyObservationsScreen(),
    ),
    GoRoute(
      path: AppRoutes.observationDetailPattern,
      builder: (context, state) => ObservationDetailScreen(
        observationId: state.pathParameters['observationId']!,
      ),
    ),
  ];

  Future<void> openDetail(WidgetTester tester, String id) async {
    await tester.pumpWidget(h.app(routes(), initialLocation: '/'));
    final router = GoRouter.of(tester.element(find.byType(SizedBox).first));
    unawaited(router.push(AppRoutes.observationDetail(id)));
    await tester.pumpAndSettle();
  }

  group('S09 observation detail', () {
    testWidgets('S09-1: polls a pending own observation until verified', (
      tester,
    ) async {
      stub.sequences['o1'] = [
        obs(id: 'o1', userId: h.userId, status: 'pending'),
        obs(id: 'o1', userId: h.userId, status: 'pending'),
        obs(id: 'o1', userId: h.userId, status: 'processing'),
        obs(id: 'o1', userId: h.userId),
      ];
      await openDetail(tester, 'o1');
      expect(find.byKey(const ValueKey('obsDetail.timeline')), findsOneWidget);
      expect(find.text('Gözlemin doğrulama sırasında.'), findsOneWidget);
      expect(h.log.gets, hasLength(1));

      await tester.pump(const Duration(seconds: 1));
      await tester.pump();
      expect(h.log.gets, hasLength(2));
      await tester.pump(const Duration(seconds: 2));
      await tester.pump();
      expect(h.log.gets, hasLength(3));
      await tester.pump(const Duration(seconds: 2));
      await tester.pump();
      expect(h.log.gets, hasLength(4));
      expect(find.text('Doğrulandı! Keşif ajandana eklendi.'), findsOneWidget);
      expect(find.byKey(const ValueKey('obsDetail.timeline')), findsNothing);
      expect(find.text('Otomatik doğrulama · Güven: %87'), findsOneWidget);

      await tester.pump(const Duration(minutes: 5));
      expect(h.log.gets, hasLength(4));
    });

    testWidgets('S09-2: another user sees no owner actions and no timeline; '
        'the menu only reports', (tester) async {
      stub.sequences['o2'] = [
        obs(id: 'o2', userId: 'someone-else', owner: false),
      ];
      await openDetail(tester, 'o2');
      expect(find.byKey(const ValueKey('obsDetail.timeline')), findsNothing);
      expect(find.byKey(const ValueKey('obsDetail.status')), findsNothing);
      await tester.tap(find.byKey(const ValueKey('obsDetail.menu')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('obsDetail.report')), findsOneWidget);
      expect(
        find.byKey(const ValueKey('obsDetail.changeVisibility')),
        findsNothing,
      );
      expect(find.byKey(const ValueKey('obsDetail.delete')), findsNothing);
      await tester.tap(find.byKey(const ValueKey('obsDetail.report')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('report.sheet')), findsOneWidget);
    });

    testWidgets('S09-3/S09-5: generalized is a cell, no coordinates shown', (
      tester,
    ) async {
      stub.sequences['o3'] = [obs(id: 'o3', userId: h.userId)];
      await openDetail(tester, 'o3');
      expect(find.byKey(const ValueKey('location.cell')), findsOneWidget);
      expect(find.byKey(const ValueKey('location.marker')), findsNothing);
      expect(find.text('Yaklaşık konum'), findsOneWidget);
      for (final text in tester.widgetList<Text>(find.byType(Text))) {
        final data = text.data ?? text.textSpan?.toPlainText() ?? '';
        expect(data, isNot(contains('38.6')));
        expect(data, isNot(contains('27.4')));
      }
    });

    testWidgets('S09-3: exact is a marker, hidden is "Konum gizli"', (
      tester,
    ) async {
      stub.sequences['o4'] = [
        obs(id: 'o4', userId: h.userId, locationVisibility: 'exact'),
      ];
      stub.sequences['o5'] = [
        obs(id: 'o5', userId: h.userId, locationVisibility: 'hidden'),
      ];
      await openDetail(tester, 'o4');
      expect(find.byKey(const ValueKey('location.marker')), findsOneWidget);
      expect(find.byKey(const ValueKey('location.cell')), findsNothing);

      unawaited(
        GoRouter.of(
          tester.element(find.byKey(const ValueKey('obsDetail.screen'))),
        ).push(AppRoutes.observationDetail('o5')),
      );
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('location.hidden')), findsOneWidget);
      expect(find.text('Konum gizli'), findsOneWidget);
    });

    testWidgets('P9: the mini map never zooms beyond 11 (exact pin and '
        'cells of every resolution)', (tester) async {
      Future<double> cameraZoom(ObservationLocationOut location) async {
        await tester.pumpWidget(
          h.app([
            GoRoute(
              path: '/',
              builder: (context, state) => Scaffold(
                body: ObservationLocationView(
                  key: UniqueKey(),
                  location: location,
                  sensitive: false,
                ),
              ),
            ),
          ], initialLocation: '/'),
        );
        await tester.pumpAndSettle();
        final options = tester
            .widget<FlutterMap>(find.byType(FlutterMap))
            .options;
        expect(options.maxZoom, lessThanOrEqualTo(11));
        expect(options.initialZoom, lessThanOrEqualTo(11));
        final layer = find.byWidgetPredicate(
          (w) => w is MarkerLayer || w is CircleLayer,
        );
        return MapCamera.of(tester.element(layer)).zoom;
      }

      final exact = obs(id: 'z1', locationVisibility: 'exact').location;
      expect(await cameraZoom(exact), lessThanOrEqualTo(11));
      for (final resolution in [5, 6, 7, 8, 9, 10]) {
        final cell = ObservationLocationOut.fromJson({
          'visibility': 'generalized',
          'latitude': _lat,
          'longitude': _lng,
          'public_altitude_m': null,
          'cell': {'h3': '871e6c1a3ffffff', 'resolution': resolution},
        });
        expect(await cameraZoom(cell), lessThanOrEqualTo(11));
      }
    });

    testWidgets('not found shows the privacy-safe message', (tester) async {
      await openDetail(tester, 'missing');
      expect(find.byKey(const ValueKey('obsDetail.notFound')), findsOneWidget);
    });

    testWidgets('visibility change sends only the changed field', (
      tester,
    ) async {
      stub.sequences['o6'] = [obs(id: 'o6', userId: h.userId)];
      await openDetail(tester, 'o6');
      await tester.tap(find.byKey(const ValueKey('obsDetail.menu')));
      await tester.pumpAndSettle();
      await tester.tap(
        find.byKey(const ValueKey('obsDetail.changeVisibility')),
      );
      await tester.pumpAndSettle();
      await tester.tap(
        find.byKey(const ValueKey('obsDetail.visibility.private')),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('obsDetail.visibility.save')));
      await tester.pumpAndSettle();
      expect(h.log.patches, [
        {'visibility': 'private'},
      ]);
    });
  });

  group('S08 my observations', () {
    Future<void> openList(WidgetTester tester) async {
      await tester.pumpWidget(
        h.app(routes(), initialLocation: AppRoutes.myObservations),
      );
      await tester.pumpAndSettle();
    }

    testWidgets('S08-1: "Doğrulandı" sends status=verified without cursor', (
      tester,
    ) async {
      stub.mineItems.addAll([
        obs(id: 'a', userId: h.userId),
        obs(id: 'b', userId: h.userId, status: 'rejected'),
      ]);
      await openList(tester);
      expect(find.byKey(const ValueKey('myObs.item.a')), findsOneWidget);
      expect(find.byKey(const ValueKey('myObs.item.b')), findsOneWidget);

      await tester.ensureVisible(
        find.byKey(const ValueKey('myObs.filter.verified')),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('myObs.filter.verified')));
      await tester.pumpAndSettle();
      expect(h.log.mineStatuses.last, ObservationStatus.verified);
      expect(h.log.mineCursors.last, isNull);
      expect(find.byKey(const ValueKey('myObs.item.b')), findsNothing);
    });

    testWidgets('S08-2: a suggestion only shows "(önerin)"', (tester) async {
      stub.mineItems.add(
        obs(id: 'c', userId: h.userId, status: 'pending', suggestedOnly: true),
      );
      await openList(tester);
      expect(find.text('İzmir kekiği (önerin)'), findsOneWidget);
    });

    testWidgets(
      'S08-3: page 1 is reloaded after 15 s only with pending items',
      (tester) async {
        stub.mineItems.add(obs(id: 'd', userId: h.userId, status: 'pending'));
        await openList(tester);
        expect(h.log.mineStatuses, hasLength(1));
        await tester.pump(const Duration(seconds: 15));
        await tester.pump();
        expect(h.log.mineStatuses, hasLength(2));

        stub.mineItems
          ..clear()
          ..add(obs(id: 'd', userId: h.userId));
        await tester.pump(const Duration(seconds: 15));
        await tester.pump();
        expect(h.log.mineStatuses, hasLength(3));
        await tester.pump(const Duration(seconds: 15));
        await tester.pump();
        expect(h.log.mineStatuses, hasLength(3));
      },
    );

    testWidgets('S09-4: delete from the detail removes the row', (
      tester,
    ) async {
      stub.mineItems.add(obs(id: 'e', userId: h.userId));
      stub.sequences['e'] = [obs(id: 'e', userId: h.userId)];
      await openList(tester);
      await tester.tap(find.byKey(const ValueKey('myObs.item.e')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('obsDetail.menu')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('obsDetail.delete')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('dialog.confirm')));
      await tester.pumpAndSettle();

      expect(h.log.deletes, ['e']);
      expect(find.byKey(const ValueKey('myObs.screen')), findsOneWidget);
      expect(find.byKey(const ValueKey('myObs.item.e')), findsNothing);
    });
  });

  group('rules', () {
    test('poll cadence 1, 3, 5, 8, 12, 17, 25 s, then 10 s, then 30 s', () {
      expect(observationPollOffsets.take(8), [1, 3, 5, 8, 12, 17, 25, 35]);
      expect(observationPollOffsets.last, lessThanOrEqualTo(600));
      expect(observationPollDelay(0), const Duration(seconds: 1));
      expect(observationPollDelay(1), const Duration(seconds: 2));
      expect(observationPollDelay(observationPollOffsets.length), isNull);
      final after2min = observationPollOffsets.indexWhere((t) => t > 120);
      expect(observationPollDelay(after2min), const Duration(seconds: 30));
    });

    test('P6: sensitive species never get a pin', () {
      final exact = obs(id: 'x', locationVisibility: 'exact').location;
      expect(
        locationRenderingFor(exact, sensitive: false),
        LocationRendering.marker,
      );
      expect(
        locationRenderingFor(exact, sensitive: true),
        LocationRendering.approximateText,
      );
      expect(
        locationRenderingFor(obs(id: 'y').location, sensitive: true),
        LocationRendering.cell,
      );
      expect(
        locationRenderingFor(
          obs(id: 'z', locationVisibility: 'hidden').location,
          sensitive: false,
        ),
        LocationRendering.hidden,
      );
      expect(cellRadiusMeters(6), greaterThan(cellRadiusMeters(7)));
    });
  });
}
