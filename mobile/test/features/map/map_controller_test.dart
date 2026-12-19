import 'dart:convert';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:circuif/core/time/clock.dart';
import 'package:circuif/features/map/application/map_controller.dart';
import 'package:circuif/features/map/domain/map_models.dart';
import 'package:circuif/features/map/domain/map_repository.dart';
import 'package:circuif/features/map/domain/map_viewport.dart';
import 'package:circuif/features/map/map_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import 'map_fixtures.dart';

Map<String, Object?> _decode(String json) =>
    (jsonDecode(json) as Map).cast<String, Object?>();

/// Records every request and answers from fixtures.
final class RecordingMapRepository implements MapRepository {
  final List<MapLayerQuery> heatmapQueries = [];
  final List<MapLayerQuery> pointQueries = [];
  HeatmapOut heatmapAnswer = HeatmapOut.fromJson(_decode(heatmapJson));
  MapObservationsOut pointsAnswer = MapObservationsOut.fromJson(
    _decode(pointsJson),
  );
  ApiException? failWith;

  int get requestCount => heatmapQueries.length + pointQueries.length;

  @override
  Future<HeatmapOut> heatmap(MapLayerQuery query) async {
    heatmapQueries.add(query);
    final error = failWith;
    if (error != null) {
      throw error;
    }
    return heatmapAnswer;
  }

  @override
  Future<MapObservationsOut> observations(MapLayerQuery query) async {
    pointQueries.add(query);
    final error = failWith;
    if (error != null) {
      throw error;
    }
    return pointsAnswer;
  }

  @override
  Future<DiscoverableOut> discoverable(NearCell near, {int limit = 20}) async =>
      const DiscoverableOut(month: 4, items: []);

  @override
  Future<RecentObservationsOut> recent(NearCell near, {int limit = 20}) async =>
      const RecentObservationsOut(items: []);
}

const MapViewport _turkey = MapViewport(
  west: 26,
  south: 36,
  east: 44,
  north: 42,
  zoom: 5.6,
);

void main() {
  late RecordingMapRepository repo;
  late FakeClock clock;
  late ProviderContainer container;

  MapViewController controller() =>
      container.read(mapControllerProvider.notifier);

  MapViewState state() => container.read(mapControllerProvider);

  setUp(() {
    repo = RecordingMapRepository();
    clock = FakeClock();
    container = ProviderContainer(
      overrides: [
        mapRepositoryProvider.overrideWithValue(repo),
        clockProvider.overrideWithValue(clock),
      ],
    );
  });

  tearDown(() => container.dispose());

  testWidgets('S06-1: one pair of requests 500 ms after the last move', (
    tester,
  ) async {
    controller().onCameraChanged(_turkey);
    await tester.pump(const Duration(milliseconds: 400));
    controller().onCameraChanged(
      const MapViewport(west: 27, south: 36, east: 45, north: 42, zoom: 5.6),
    );
    await tester.pump(const Duration(milliseconds: 400));
    expect(repo.requestCount, 0);
    await tester.pump(const Duration(milliseconds: 100));
    await tester.pump();
    expect(repo.heatmapQueries, hasLength(1));
    expect(repo.pointQueries, hasLength(1));
    expect(state().heatmap?.cells, hasLength(3));
    expect(state().loaded, isTrue);
    expect(state().loading, isFalse);
  });

  testWidgets('S06-2: bbox has four numbers with 4 decimals, zoom is int', (
    tester,
  ) async {
    controller().onCameraChanged(
      const MapViewport(
        west: 26.123456,
        south: 36.987654,
        east: 30.5,
        north: 84.9,
        zoom: 7.9,
      ),
    );
    await tester.pump(MapViewController.debounce);
    final query = repo.heatmapQueries.single;
    expect(query.zoom, 7);
    final parts = query.bbox.split(',');
    expect(parts, hasLength(4));
    for (final part in parts) {
      expect(RegExp(r'^-?\d+(\.\d{1,4})?$').hasMatch(part), isTrue);
    }
    expect(double.parse(parts[3]), lessThanOrEqualTo(85));
    expect(repo.pointQueries.single.month, isNull);
  });

  testWidgets('S06-5: sensitive species filter sends no points request', (
    tester,
  ) async {
    controller().onCameraChanged(_turkey);
    controller().setSpecies(
      const MapSpeciesFilter(
        id: 'crocus',
        name: 'Ankara çiğdemi',
        sensitive: true,
      ),
    );
    await tester.pump(MapViewController.debounce);
    expect(repo.heatmapQueries.single.speciesId, 'crocus');
    expect(repo.pointQueries, isEmpty);
    expect(state().pointsSuppressed, isTrue);
    expect(state().observations, isNull);
  });

  testWidgets('S06-6: no requests until Retry-After has passed', (
    tester,
  ) async {
    repo.failWith = const ProblemException(
      status: 429,
      code: 'rate_limited',
      retryAfter: Duration(seconds: 20),
    );
    controller().onCameraChanged(_turkey);
    await tester.pump(MapViewController.debounce);
    expect(state().rateLimitedUntil, isNotNull);
    final sent = repo.requestCount;
    repo.failWith = null;
    clock.advance(const Duration(seconds: 10));
    controller().onCameraChanged(
      const MapViewport(west: 20, south: 30, east: 30, north: 40, zoom: 6),
    );
    await tester.pump(MapViewController.debounce);
    expect(repo.requestCount, sent);
    expect(state().rateLimitedUntil, isNotNull);
    clock.advance(const Duration(seconds: 11));
    await tester.pump(const Duration(seconds: 20));
    expect(repo.requestCount, greaterThan(sent));
    expect(state().rateLimitedUntil, isNull);
  });

  testWidgets('S06-8: a viewport inside the cached box sends nothing', (
    tester,
  ) async {
    controller().onCameraChanged(_turkey);
    await tester.pump(MapViewController.debounce);
    expect(repo.requestCount, 2);
    controller().onCameraChanged(
      const MapViewport(west: 27, south: 36.5, east: 43, north: 41, zoom: 5.1),
    );
    await tester.pump(MapViewController.debounce);
    expect(repo.requestCount, 2);
    controller().onCameraChanged(
      const MapViewport(west: 27, south: 36.5, east: 43, north: 41, zoom: 6.1),
    );
    await tester.pump(MapViewController.debounce);
    expect(repo.requestCount, 4);
    clock.advance(const Duration(seconds: 61));
    controller().onCameraChanged(
      const MapViewport(west: 27, south: 36.5, east: 43, north: 41, zoom: 6.2),
    );
    await tester.pump(MapViewController.debounce);
    expect(repo.pointQueries, hasLength(3));
    expect(repo.heatmapQueries, hasLength(2));
  });

  testWidgets('too wide views and bbox_too_large show the zoom-in hint', (
    tester,
  ) async {
    controller().onCameraChanged(
      const MapViewport(west: -120, south: -60, east: 90, north: 70, zoom: 1),
    );
    await tester.pump(MapViewController.debounce);
    expect(repo.requestCount, 0);
    expect(state().zoomIn, isTrue);

    repo.failWith = const ProblemException(status: 422, code: 'bbox_too_large');
    controller().onCameraChanged(_turkey);
    await tester.pump(MapViewController.debounce);
    expect(state().zoomIn, isTrue);
    expect(state().error, isNull);
  });

  testWidgets('a padded box over the cell limit is asked again without '
      'padding (tall phone viewport over Turkey)', (tester) async {
    final limited = _CellLimitRepository(maxHeightDegrees: 25);
    container.dispose();
    container = ProviderContainer(
      overrides: [
        mapRepositoryProvider.overrideWithValue(limited),
        clockProvider.overrideWithValue(clock),
      ],
    );
    const phone = MapViewport(
      west: 26,
      south: 28.1,
      east: 44,
      north: 49.9,
      zoom: 5,
    );
    controller().onCameraChanged(phone);
    await tester.pump(MapViewController.debounce);
    await tester.pump();

    final padded = MapBbox.forViewport(phone)!.query;
    final tight = MapBbox.forViewport(phone, padding: 0)!.query;
    expect(tight, '26,28.1,44,49.9');
    expect(limited.heatmapQueries.map((q) => q.bbox), [padded, tight]);
    expect(limited.pointQueries.map((q) => q.bbox), [padded, tight]);
    expect(state().zoomIn, isFalse);
    expect(state().error, isNull);
    expect(state().heatmap, isNotNull);
    expect(state().observations, isNotNull);

    // The unpadded box is cached for the same viewport.
    controller().onCameraChanged(phone);
    await tester.pump(MapViewController.debounce);
    expect(limited.requestCount, 4);
  });

  testWidgets('other errors are kept for the retry row', (tester) async {
    repo.failWith = const NetworkException();
    controller().onCameraChanged(_turkey);
    await tester.pump(MapViewController.debounce);
    expect(state().error, isA<NetworkException>());
    repo.failWith = null;
    await controller().refresh();
    expect(state().error, isNull);
    expect(state().heatmap, isNotNull);
  });

  testWidgets('points of endemic or protected species are dropped', (
    tester,
  ) async {
    final json = _decode(pointsJson);
    final points = (json['points']! as List).cast<Map<String, Object?>>();
    (points.first['species']! as Map)['is_endemic'] = true;
    repo.pointsAnswer = MapObservationsOut.fromJson(json);
    controller().onCameraChanged(_turkey);
    await tester.pump(MapViewController.debounce);
    final drawn = (state().observations! as MapPointsOut).points;
    expect(drawn.map((p) => p.observationId), [
      '01a287f7-38e3-7f62-8fb2-8580ee12d1b7',
    ]);
  });

  testWidgets('filters and layer toggles change the requests', (tester) async {
    controller()
      ..onCameraChanged(_turkey)
      ..setCategory('rock')
      ..setMonth(4)
      ..setShowPoints(false);
    await tester.pump(MapViewController.debounce);
    expect(repo.pointQueries, isEmpty);
    final query = repo.heatmapQueries.single;
    expect(query.category, 'rock');
    expect(query.month, 4);
    controller().setShowHeatmap(false);
    expect(state().heatmap, isNull);
    controller().setShowPoints(true);
    await tester.pump(MapViewController.debounce);
    expect(repo.pointQueries.single.category, 'rock');
    expect(repo.heatmapQueries, hasLength(1));
  });

  testWidgets('cache entries expire and stay within the capacity', (
    tester,
  ) async {
    final cache = MapLayerCache<int>(
      ttl: const Duration(seconds: 60),
      capacity: 2,
    );
    final now = DateTime.utc(2026);
    final box = MapBbox.forViewport(_turkey)!;
    cache
      ..put('a', 5, box, now, 1)
      ..put('b', 5, box, now, 2)
      ..put('c', 5, box, now, 3);
    expect(cache.length, 2);
    expect(cache.lookup('a', _turkey, now), isNull);
    expect(cache.lookup('c', _turkey, now), 3);
    expect(
      cache.lookup('c', _turkey, now.add(const Duration(seconds: 60))),
      isNull,
    );
  });
}

/// Answers 422 `bbox_too_large` to heatmap requests taller than
/// [maxHeightDegrees], like the server's cell limit at resolution 4.
final class _CellLimitRepository extends RecordingMapRepository {
  _CellLimitRepository({required this.maxHeightDegrees});

  final double maxHeightDegrees;

  @override
  Future<HeatmapOut> heatmap(MapLayerQuery query) async {
    final box = MapBbox.tryParse(query.bbox)!;
    if (box.maxLat - box.minLat > maxHeightDegrees) {
      heatmapQueries.add(query);
      throw const ProblemException(status: 422, code: 'bbox_too_large');
    }
    return super.heatmap(query);
  }
}
