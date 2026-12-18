import 'dart:convert';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/h3/h3_providers.dart';
import 'package:circuif/core/h3/h3_service.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:circuif/core/location/nearby.dart';
import 'package:circuif/core/permissions/system_settings.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_coarse_location.dart';
import 'package:circuif/fake_api/fake_h3.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/map/fake_map_overrides.dart';
import 'package:circuif/fake_api/map/fake_map_repository.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/feed/feed_providers.dart';
import 'package:circuif/features/map/application/map_controller.dart';
import 'package:circuif/features/map/domain/map_models.dart';
import 'package:circuif/features/map/domain/map_repository.dart';
import 'package:circuif/features/map/map_providers.dart';
import 'package:circuif/features/map/presentation/map_layers.dart';
import 'package:circuif/features/map/presentation/map_screen.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:latlong2/latlong.dart';
import 'package:material_ui/material_ui.dart';

import '../../helpers/test_h3_service.dart';

const _discoverableJson = '''
{"month": 12, "items": [
  {"species": {"id": "0b1c0000-0000-7000-8000-000000000001",
    "scientific_name": "Pinus brutia", "common_name_tr": "Kızılçam",
    "common_name_en": "Turkish pine", "category_code": "tree",
    "is_endemic": false, "is_protected": false,
    "is_location_sensitive": false},
   "score": 2.0, "nearby_observations": 1, "in_habitat": true},
  {"species": {"id": "0b1c0000-0000-7000-8000-000000000002",
    "scientific_name": "Tulipa sipylea", "common_name_tr": null,
    "common_name_en": null, "category_code": "flower",
    "is_endemic": true, "is_protected": true,
    "is_location_sensitive": true},
   "score": 1.0, "nearby_observations": 0, "in_habitat": null}
]}''';

const _recentJson = '''
{"items": [
  {"observation_id": "0b1c0000-0000-7000-8000-0000000000a1",
   "user": {"id": "0b1c0000-0000-7000-8000-0000000000b1",
     "username": "doga.sever", "display_name": "Doğa Sever",
     "avatar_url": null},
   "species": {"id": "0b1c0000-0000-7000-8000-000000000001",
     "scientific_name": "Pinus brutia", "common_name_tr": "Kızılçam",
     "common_name_en": "Turkish pine", "category_code": "tree",
     "is_endemic": false, "is_protected": false,
     "is_location_sensitive": false},
   "category_code": "tree", "observed_at": "2026-12-16T08:03:00Z",
   "verified_at": "2026-12-18T07:04:03.458105Z",
   "location": {"visibility": "generalized", "latitude": 38.5621,
     "longitude": 27.4545, "public_altitude_m": null,
     "cell": {"h3": "873f6460affffff", "resolution": 7}},
   "media": {"thumb_url": "https://img.example/t.webp",
     "display_url": "https://img.example/d.webp"}},
  {"observation_id": "0b1c0000-0000-7000-8000-0000000000a2", "user": null,
   "species": {"id": "0b1c0000-0000-7000-8000-000000000001",
     "scientific_name": "Pinus brutia", "common_name_tr": "Kızılçam",
     "common_name_en": "Turkish pine", "category_code": "tree",
     "is_endemic": false, "is_protected": false,
     "is_location_sensitive": false},
   "category_code": null, "observed_at": "2026-12-10T08:03:00Z",
   "verified_at": null,
   "location": {"visibility": "hidden", "latitude": null,
     "longitude": null, "public_altitude_m": null, "cell": null},
   "media": {"thumb_url": null, "display_url": null}}
]}''';

/// Like the native library: a real H3 index for every point, unknown for
/// the fake world's grid ids (those come from the fallback).
final class _NativeLikeH3 implements H3Service {
  const _NativeLikeH3();

  @override
  String? latLngToCell(double latitude, double longitude, int resolution) =>
      spilCell6;

  @override
  bool isValidCell(String cell) => cell == spilCell6;

  @override
  int? resolutionOf(String cell) => isValidCell(cell) ? 6 : null;

  @override
  LatLng? cellToCenter(String cell) =>
      isValidCell(cell) ? spilCell6Centre : null;

  @override
  List<LatLng>? cellToBoundary(String cell) =>
      isValidCell(cell) ? spilCell6Boundary : null;

  @override
  String? cellToParent(String cell, int resolution) =>
      isValidCell(cell) && resolution == 6 ? cell : null;

  @override
  List<String> gridDisk(String cell, int k) =>
      isValidCell(cell) ? [cell] : const [];
}

/// The fake world's heatmap without points (nothing covers the cells).
final class _HeatmapOnly implements MapRepository {
  _HeatmapOnly(this._inner);

  final MapRepository _inner;

  @override
  Future<HeatmapOut> heatmap(MapLayerQuery query) => _inner.heatmap(query);

  @override
  Future<MapObservationsOut> observations(MapLayerQuery query) async =>
      const MapPointsOut(points: []);

  @override
  Future<DiscoverableOut> discoverable(NearCell near, {int limit = 20}) =>
      _inner.discoverable(near, limit: limit);

  @override
  Future<RecentObservationsOut> recent(NearCell near, {int limit = 20}) =>
      _inner.recent(near, limit: limit);
}

/// Records the `near` of every feed page request.
final class _RecordingFeed implements FeedRepository {
  final List<NearCell?> nears = [];

  @override
  Future<CursorPage<PostCardOut>> page(
    FeedTab tab, {
    String? cursor,
    int limit = 20,
    NearCell? near,
  }) async {
    nears.add(near);
    return const CursorPage<PostCardOut>(items: []);
  }
}

Map<String, Object?> _decode(String json) =>
    (jsonDecode(json) as Map).cast<String, Object?>();

Widget _app(ProviderContainer container) {
  final router = GoRouter(
    initialLocation: AppRoutes.map,
    routes: [
      GoRoute(path: AppRoutes.map, builder: (_, _) => const MapScreen()),
      GoRoute(
        path: AppRoutes.observationDetailPattern,
        builder: (_, state) => Scaffold(body: Text('stub:${state.uri.path}')),
      ),
      GoRoute(
        path: '/species/:speciesId',
        builder: (_, state) => Scaffold(body: Text('stub:${state.uri.path}')),
      ),
    ],
  );
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp.router(
      theme: CircuifTheme.light(),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      routerConfig: router,
    ),
  );
}

void main() {
  const h3 = TestH3Service();

  test('discoverable and recent DTOs parse the API shapes', () {
    final discoverable = DiscoverableOut.fromJson(_decode(_discoverableJson));
    expect(discoverable.month, 12);
    expect(discoverable.items, hasLength(2));
    expect(discoverable.items.first.inHabitat, isTrue);
    expect(discoverable.items.last.inHabitat, isNull);
    expect(discoverable.items.last.species.isEndemic, isTrue);
    expect(
      DiscoverableOut.fromJson(discoverable.toJson()).items.first.score,
      2.0,
    );

    final recent = RecentObservationsOut.fromJson(_decode(_recentJson));
    expect(recent.items, hasLength(2));
    expect(recent.items.first.user?.username, 'doga.sever');
    expect(recent.items.first.location.cell?.h3, spilCell7);
    expect(recent.items.first.verifiedAt, isNotNull);
    expect(recent.items.last.user, isNull);
    expect(recent.items.last.verifiedAt, isNull);
    expect(recent.items.last.location.latitude, isNull);
    expect(
      RecentObservationsOut.fromJson(recent.toJson()).items.first.observationId,
      recent.items.first.observationId,
    );
  });

  test('S06-4: cell polygons are the H3 boundaries; circles without H3', () {
    expect(cellBoundaries(h3, [spilCell6]), [spilCell6Boundary]);
    expect(cellBoundaries(h3, ['not-a-cell']), isNull);
  });

  group('fake discoverable and recent', () {
    late FakeBackend backend;
    late FakeMapRepository repo;

    setUp(() {
      backend = newTestBackend();
      repo = FakeMapRepository(backend, h3: h3);
    });

    test('rank species around the cell and list recent public '
        'observations of non-sensitive species', () async {
      final near = NearCell.parse(spilCell6, h3);
      final discoverable = await repo.discoverable(near);
      expect(discoverable.items, isNotEmpty);
      final recent = await repo.recent(near);
      expect(recent.items, isNotEmpty);
      for (final item in recent.items) {
        expect(item.species.isLocationSensitive, isFalse);
        expect(item.species.isEndemic || item.species.isProtected, isFalse);
      }
      final limited = await repo.recent(near, limit: 1);
      expect(limited.items, hasLength(1));
    });
  });

  group('map screen', () {
    late FakeBackend backend;
    late FakeCoarseLocationService location;
    late ProviderContainer container;

    setUp(() {
      backend = newTestBackend();
      location = FakeCoarseLocationService(h3, permissionPromptPending: true);
      container = ProviderContainer(
        overrides: [
          ...coreFakeOverrides(backend),
          ...mapFakeOverrides(backend),
          h3ServiceProvider.overrideWithValue(h3),
          coarseLocationServiceProvider.overrideWithValue(location),
        ],
      );
    });

    tearDown(() => container.dispose());

    Future<void> pumpMap(WidgetTester tester) async {
      tester.view.physicalSize = const Size(1080, 1920);
      tester.view.devicePixelRatio = 2.5;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(_app(container));
      await tester.pump();
      await tester.pump(MapViewController.debounce);
      await tester.pump();
    }

    testWidgets('S06-4: heatmap cells are drawn as their H3 hexagons', (
      tester,
    ) async {
      await pumpMap(tester);
      final heatmap = container.read(mapControllerProvider).heatmap!;
      expect(heatmap.cells, isNotEmpty);
      final layer = tester.widget<PolygonLayer>(
        find.byKey(const ValueKey('map.heatmap')),
      );
      expect(layer.polygons, hasLength(heatmap.cells.length));
      for (var i = 0; i < heatmap.cells.length; i++) {
        expect(
          layer.polygons[i].points,
          h3.cellToBoundary(heatmap.cells[i].h3),
        );
      }
      expect(location.calls, 0, reason: 'the map never asks by itself');
    });

    testWidgets('"Konumuma git" explains, then moves to the centre of the '
        'resolution-6 cell at zoom 10', (tester) async {
      await pumpMap(tester);
      await tester.tap(find.byKey(const ValueKey('map.myLocation')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('capture.locationRationale')), findsOne);
      // The map's own explanation, not the capture flow's.
      expect(
        find.byKey(const ValueKey('locationRationale.body.nearbyMap')),
        findsOneWidget,
      );
      expect(find.textContaining('bu gözlemle'), findsNothing);
      await tester.tap(
        find.byKey(const ValueKey('capture.locationRationale.continue')),
      );
      await tester.pumpAndSettle();
      expect(location.calls, 1);
      final camera = MapCamera.of(
        tester.element(find.byKey(const ValueKey('map.heatmap'))),
      );
      expect(camera.zoom, MapScreen.myLocationZoom);
      expect(
        const Distance().as(LengthUnit.Meter, camera.center, spilCell6Centre),
        lessThan(1),
      );
      expect(container.read(nearbyProvider).cell?.value, spilCell6);
    });

    testWidgets('"Konumuma git" leaves the feed\'s "Yakınımda" off: the feed '
        'is not reloaded and sends no near; a second tap within 5 minutes '
        'reads nothing', (tester) async {
      final feed = _RecordingFeed();
      container.dispose();
      container = ProviderContainer(
        overrides: [
          ...coreFakeOverrides(backend),
          ...mapFakeOverrides(backend),
          h3ServiceProvider.overrideWithValue(h3),
          coarseLocationServiceProvider.overrideWithValue(location),
          feedRepositoryProvider.overrideWithValue(feed),
        ],
      );
      // The feed branch stays mounted in the shell.
      container.listen(feedPagerProvider(FeedTab.home), (_, _) {});
      container.listen(feedPagerProvider(FeedTab.explore), (_, _) {});
      await pumpMap(tester);
      await tester.pumpAndSettle();
      final loaded = feed.nears.length;
      expect(loaded, 2);

      await tester.tap(find.byKey(const ValueKey('map.myLocation')));
      await tester.pumpAndSettle();
      await tester.tap(
        find.byKey(const ValueKey('capture.locationRationale.continue')),
      );
      await tester.pumpAndSettle();
      expect(location.calls, 1);
      expect(container.read(nearbyProvider).enabled, isFalse);
      expect(feed.nears, hasLength(loaded), reason: 'no feed reload');
      expect(feed.nears.every((near) => near == null), isTrue);

      await tester.tap(find.byKey(const ValueKey('map.myLocation')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('capture.locationRationale')),
        findsNothing,
      );
      expect(location.calls, 1, reason: 'the cell is younger than 5 minutes');
    });

    testWidgets('a permanent refusal offers the app settings, a switched-off '
        'service the location settings', (tester) async {
      final settings = RecordingSettingsOpener();
      container.dispose();
      container = ProviderContainer(
        overrides: [
          ...coreFakeOverrides(backend),
          ...mapFakeOverrides(backend),
          h3ServiceProvider.overrideWithValue(h3),
          coarseLocationServiceProvider.overrideWithValue(location),
          systemSettingsOpenerProvider.overrideWithValue(settings),
        ],
      );
      location
        ..permissionPromptPending = false
        ..failure = LocationFailure.deniedForever;
      await pumpMap(tester);
      await tester.tap(find.byKey(const ValueKey('map.myLocation')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('nearby.failure')), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('nearby.failure.settings')));
      await tester.pumpAndSettle();
      expect(settings.appSettingsOpened, 1);

      location.failure = LocationFailure.serviceDisabled;
      await tester.tap(find.byKey(const ValueKey('map.myLocation')));
      await tester.pumpAndSettle();
      expect(find.text('Konum ayarlarını aç'), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('nearby.failure.settings')));
      await tester.pumpAndSettle();
      expect(settings.locationSettingsOpened, 1);
    });

    testWidgets('tapping a heatmap hexagon shows its count, also when the '
        'H3 library knows a real cell for every point (fake mode on a '
        'device)', (tester) async {
      container.dispose();
      container = ProviderContainer(
        overrides: [
          ...coreFakeOverrides(backend),
          mapTilesEnabledProvider.overrideWithValue(false),
          h3ServiceProvider.overrideWithValue(
            const LayeredH3Service(_NativeLikeH3(), FakeGridH3Service()),
          ),
          coarseLocationServiceProvider.overrideWithValue(location),
          mapRepositoryProvider.overrideWith(
            (ref) => _HeatmapOnly(
              FakeMapRepository(backend, h3: ref.watch(h3ServiceProvider)),
            ),
          ),
        ],
      );
      await pumpMap(tester);
      final heatmap = container.read(mapControllerProvider).heatmap!;
      final mapFinder = find.byKey(const ValueKey('map.view'));
      final camera = MapCamera.of(
        tester.element(find.byKey(const ValueKey('map.heatmap'))),
      );
      final size = tester.getSize(mapFinder);
      final mapCentre = size.center(Offset.zero);
      // The cell nearest to the middle of the map (away from the buttons).
      HeatmapCellOut? target;
      var best = double.infinity;
      for (final cell in heatmap.cells) {
        final offset = camera.latLngToScreenOffset(
          LatLng(cell.center.latitude, cell.center.longitude),
        );
        final distance = (offset - mapCentre).distance;
        if (distance < best) {
          best = distance;
          target = cell;
        }
      }
      final offset = camera.latLngToScreenOffset(
        LatLng(target!.center.latitude, target.center.longitude),
      );
      await tester.tapAt(tester.getTopLeft(mapFinder) + offset);
      // A single tap is reported after the double-tap timeout.
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('map.cellTooltip')), findsOneWidget);
      expect(find.textContaining('${target.count}'), findsWidgets);
    });

    testWidgets('the sheet uses the map centre without the opt-in and the '
        "user's cell after it", (tester) async {
      await pumpMap(tester);
      await tester.tap(find.byKey(const ValueKey('map.nearbyButton')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('map.sheet')), findsOneWidget);
      expect(
        find.byKey(const ValueKey('map.sheet.viewportNotice')),
        findsOneWidget,
      );
      expect(location.calls, 0);
      expect(
        find
                .byKey(const ValueKey('map.sheet.discoverable.list'))
                .evaluate()
                .isNotEmpty ||
            find
                .byKey(const ValueKey('map.sheet.discoverable.empty'))
                .evaluate()
                .isNotEmpty,
        isTrue,
      );
      await tester.tapAt(const Offset(10, 10));
      await tester.pumpAndSettle();

      await container.read(nearbyProvider.notifier).enable();
      await tester.tap(find.byKey(const ValueKey('map.nearbyButton')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('map.sheet.viewportNotice')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('map.sheet.discoverable.list')),
        findsOneWidget,
      );
      await tester.tap(find.byKey(const ValueKey('map.sheet.recent')));
      await tester.pumpAndSettle();
      final recent = await FakeMapRepository(
        backend,
        h3: h3,
      ).recent(NearCell.parse(spilCell6, h3));
      final first = recent.items.first.observationId;
      await tester.tap(find.byKey(ValueKey('map.sheet.recent.$first')));
      await tester.pumpAndSettle();
      expect(find.text('stub:/observations/$first'), findsOneWidget);
    });
  });
}
