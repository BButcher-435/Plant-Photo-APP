import 'dart:convert';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/features/map/data/http_map_repository.dart';
import 'package:circuif/features/map/domain/map_models.dart';
import 'package:circuif/features/map/domain/map_repository.dart';
import 'package:circuif/features/map/domain/map_viewport.dart';
import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../helpers/fake_http_adapter.dart';
import 'map_fixtures.dart';

final class _Gate implements AccessTokenGate {
  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) =>
      call('tok');
}

Map<String, Object?> _decode(String json) =>
    (jsonDecode(json) as Map).cast<String, Object?>();

void main() {
  group('DTOs', () {
    test('heatmap parses cells, centres and max_count', () {
      final heatmap = HeatmapOut.fromJson(_decode(heatmapJson));
      expect(heatmap.resolution, 4);
      expect(heatmap.cells, hasLength(3));
      expect(heatmap.cells.first.h3, '841ec91ffffffff');
      expect(heatmap.cells.last.count, 5);
      expect(heatmap.maxCount, 5);
      expect(heatmap.totalCount, 8);
      expect(HeatmapOut.fromJson(heatmap.toJson()).cells, hasLength(3));
    });

    test('observations switch on mode', () {
      final points = MapObservationsOut.fromJson(_decode(pointsJson));
      expect(points, isA<MapPointsOut>());
      final list = (points as MapPointsOut).points;
      expect(list, hasLength(2));
      expect(list[0].locationVisibility, MapPointVisibility.generalized);
      expect(list[0].isArea, isTrue);
      expect(list[0].cell, '872c00072ffffff');
      expect(list[0].species.displayName, 'Ağrı Dağı');
      expect(list[0].observedAt, DateTime.utc(2026, 12, 17, 10, 3));
      expect(list[1].isArea, isFalse);
      expect(list[1].cell, isNull);
      expect(list[1].media.thumbUrl, isNull);

      final clusters = MapObservationsOut.fromJson(_decode(clustersJson));
      expect(clusters, isA<MapClustersOut>());
      expect((clusters as MapClustersOut).clusters.first.count, 14);

      final unknown = MapObservationsOut.fromJson({'mode': 'tiles'});
      expect(unknown.isEmpty, isTrue);
    });

    test('unknown location_visibility is drawn as an area', () {
      final json = _decode(pointsJson);
      final first = ((json['points']! as List).first as Map)
          .cast<String, Object?>();
      first['location_visibility'] = 'future_value';
      expect(MapPointOut.fromJson(first).isArea, isTrue);
    });
  });

  group('viewport rules', () {
    test('pads by 25 %, rounds outward to 4 decimals', () {
      const viewport = MapViewport(
        west: 26.12345,
        south: 36.5,
        east: 30.12345,
        north: 38.5,
        zoom: 7.8,
      );
      final box = MapBbox.forViewport(viewport)!;
      expect(box.minLon, closeTo(25.1234, 1e-9));
      expect(box.maxLon, closeTo(31.1235, 1e-9));
      expect(box.minLat, closeTo(36, 1e-9));
      expect(box.maxLat, closeTo(39, 1e-9));
      expect(box.query, '25.1234,36,31.1235,39');
      expect(viewport.requestZoom, 7);
      expect(box.containsViewport(viewport), isTrue);
    });

    test('query has four numbers with at most 4 decimals in range', () {
      const viewport = MapViewport(
        west: -10.333333,
        south: 70.111111,
        east: 12.777777,
        north: 84.999,
        zoom: 3.2,
      );
      final query = MapBbox.forViewport(viewport)!.query;
      final parts = query.split(',');
      expect(parts, hasLength(4));
      for (final part in parts) {
        expect(RegExp(r'^-?\d+(\.\d{1,4})?$').hasMatch(part), isTrue);
      }
      expect(double.parse(parts[1]), greaterThanOrEqualTo(-85));
      expect(double.parse(parts[3]), lessThanOrEqualTo(85));
      expect(MapBbox.tryParse(query), isNotNull);
    });

    test('wide views and antimeridian crossings are not requested', () {
      expect(
        MapBbox.forViewport(
          const MapViewport(west: -100, south: 0, east: 80, north: 10, zoom: 1),
        ),
        isNull,
      );
      expect(
        MapBbox.forViewport(
          const MapViewport(west: 170, south: 0, east: 185, north: 10, zoom: 4),
        ),
        isNull,
      );
      final wide = MapBbox.forViewport(
        const MapViewport(west: -80, south: 0, east: 70, north: 10, zoom: 2),
      )!;
      expect(wide.maxLon - wide.minLon, lessThan(180));
    });

    test('server-side bbox validation', () {
      expect(MapBbox.tryParse('1,2,3'), isNull);
      expect(MapBbox.tryParse('3,2,1,4'), isNull);
      expect(MapBbox.tryParse('0,-86,1,0'), isNull);
      expect(MapBbox.tryParse('-100,0,100,1'), isNull);
      expect(MapBbox.tryParse('26,36,30,39'), isNotNull);
    });

    test('resolution, intensity and cell size helpers', () {
      expect(heatmapResolutionForZoom(5), 4);
      expect(heatmapResolutionForZoom(8), 5);
      expect(heatmapResolutionForZoom(12), 6);
      expect(clusterResolutionForZoom(3), 2);
      expect(clusterResolutionForZoom(20), 9);
      expect(heatmapIntensity(0, 0), 0);
      expect(heatmapIntensity(5, 5), 1);
      expect(heatmapIntensity(1, 5), closeTo(0.3869, 1e-3));
      expect(cellRadiusMeters(6), 3725);
      expect(metersPerPixel(0, 0), closeTo(156543.03, 0.01));
    });
  });

  group('HttpMapRepository', () {
    late FakeHttpAdapter adapter;
    late ApiClient client;

    setUp(() {
      adapter = FakeHttpAdapter((request) {
        final path = request.uri.path;
        if (path.endsWith('/map/heatmap')) {
          return const CannedResponse(
            200,
            body: heatmapJson,
            headers: {
              'content-type': ['application/json'],
            },
          );
        }
        if (request.uri.queryParameters['zoom'] == '4') {
          return CannedResponse.problem(
            429,
            'rate_limited',
            headers: {
              'retry-after': ['20'],
            },
          );
        }
        return const CannedResponse(
          200,
          body: clustersJson,
          headers: {
            'content-type': ['application/json'],
          },
        );
      });
      client = ApiClient(
        baseUrl: 'http://10.0.2.2:8000',
        gate: _Gate.new,
        dio: Dio()..httpClientAdapter = adapter,
        sleep: (_) async {},
        logRequests: false,
      );
    });

    test('heatmap and observations send bbox, zoom and filters only', () async {
      final repo = HttpMapRepository(client);
      const query = MapLayerQuery(
        bbox: '25.1234,36,31.1235,39',
        zoom: 7,
        category: 'flower',
        speciesId: 's1',
        month: 4,
      );
      final heatmap = await repo.heatmap(query);
      final layer = await repo.observations(query);
      expect(heatmap.cells, hasLength(3));
      expect(layer, isA<MapClustersOut>());
      final heat = adapter.requests[0];
      final points = adapter.requests[1];
      expect(heat.method, 'GET');
      expect(heat.uri.path, '/api/v1/map/heatmap');
      expect(heat.uri.queryParameters, {
        'bbox': '25.1234,36,31.1235,39',
        'zoom': '7',
        'category': 'flower',
        'species_id': 's1',
        'month': '4',
      });
      expect(points.uri.path, '/api/v1/map/observations');
      expect(points.uri.queryParameters, {
        'bbox': '25.1234,36,31.1235,39',
        'zoom': '7',
        'category': 'flower',
        'species_id': 's1',
      });
      for (final r in adapter.requests) {
        expect(r.uri.queryParameters.containsKey('near'), isFalse);
        expect(r.uri.queryParameters.containsKey('resolution'), isFalse);
        expect(r.headers['Authorization'], 'Bearer tok');
      }
    });

    test('null filters are not sent and 429 carries Retry-After', () async {
      final repo = HttpMapRepository(client);
      await repo.heatmap(const MapLayerQuery(bbox: '1,2,3,4', zoom: 5));
      expect(adapter.requests.single.uri.queryParameters.keys.toSet(), {
        'bbox',
        'zoom',
      });
      await expectLater(
        repo.observations(const MapLayerQuery(bbox: '1,2,3,4', zoom: 4)),
        throwsA(
          isA<ProblemException>()
              .having((e) => e.status, 'status', 429)
              .having(
                (e) => e.retryAfter,
                'retryAfter',
                const Duration(seconds: 20),
              ),
        ),
      );
    });
  });
}
