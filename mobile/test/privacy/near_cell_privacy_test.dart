// Privacy rules P1, P2 and P5 for the "near me" code: NearCell validation,
// the coarse location service and its in-memory controller, and the
// requests and logs of the feed and map reads that carry `near`.

import 'dart:convert';
import 'dart:io';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/safe_log_interceptor.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/h3/h3_providers.dart';
import 'package:circuif/core/location/coarse_location.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:circuif/core/location/nearby.dart';
import 'package:circuif/core/time/clock.dart';
import 'package:circuif/fake_api/fake_cells.dart';
import 'package:circuif/fake_api/fake_coarse_location.dart';
import 'package:circuif/features/feed/data/http_feed_repository.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/map/data/http_map_repository.dart';
import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fake_http_adapter.dart';
import '../helpers/test_h3_service.dart';

final class _Gate implements AccessTokenGate {
  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) =>
      call('tok');
}

/// Fixture coordinates must never appear in a request (P1, P4).
void _expectNoCoordinates(String text) {
  for (final value in ['38.6191', '27.4289', '38,6191', '27,4289', '38.61']) {
    expect(text.contains(value), isFalse, reason: 'contains $value');
  }
  expect(RegExp(r'\d{1,3}[.,]\d{4,}').hasMatch(text), isFalse);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const h3 = TestH3Service();

  group('P1 NearCell', () {
    test('accepts only valid resolution-6 cells', () {
      expect(NearCell.parse(spilCell6, h3).value, spilCell6);
      expect(NearCell.tryParse(spilCell6.toUpperCase(), h3)?.value, spilCell6);
      for (final invalid in [
        '',
        'zzz',
        '8',
        spilCell5,
        spilCell7,
        '863f6460fffffff0',
        '38.6191,27.4289',
      ]) {
        expect(NearCell.tryParse(invalid, h3), isNull, reason: invalid);
        expect(() => NearCell.parse(invalid, h3), throwsFormatException);
      }
      for (var resolution = 0; resolution <= 9; resolution++) {
        final cell = fakeCellFor(39, 35, resolution).cell.h3;
        expect(
          NearCell.tryParse(cell, h3) != null,
          resolution == kNearResolution,
          reason: 'resolution $resolution',
        );
      }
    });

    test('is computed directly at resolution 6 and hides its value', () {
      final recording = _RecordingH3();
      final cell = NearCell.forPoint(spilLatitude, spilLongitude, recording);
      expect(cell?.value, spilCell6);
      expect(recording.resolutions, [kNearResolution]);
      expect(recording.parentCalls, 0, reason: 'never a finer cell first');
      expect(cell.toString(), isNot(contains(spilCell6)));
      expect(
        NearCell.forPoint(spilLatitude, spilLongitude, const _NoH3()),
        isNull,
      );
    });
  });

  group('P2 CoarseLocationService', () {
    test('returns only a NearCell from the coarse position', () async {
      final service = FakeCoarseLocationService(h3);
      final result = await service.currentNearCell();
      expect(result, isA<NearCellFound>());
      expect((result as NearCellFound).cell.value, spilCell6);

      service.failure = LocationFailure.denied;
      final failed = await service.currentNearCell();
      expect((failed as NearCellFailed).reason, LocationFailure.denied);
    });

    test('the public API exposes no coordinate type and asks low '
        'accuracy first', () {
      final source = File('lib/core/location/coarse_location.dart')
          .readAsStringSync();
      final api = source.substring(
        source.indexOf('abstract interface class CoarseLocationService'),
        source.indexOf('/// [CoarseLocationService] on `geolocator`'),
      );
      for (final type in ['double', 'LatLng', 'Position', 'RawGpsFix']) {
        expect(api.contains(type), isFalse, reason: type);
      }
      expect(source.contains('RawGpsFix'), isFalse);
      // Low accuracy is asked first; a precise fix only when no low-power
      // fix comes (geolocator_location_test.dart), converted the same way.
      final low = source.indexOf('LocationAccuracy.low,');
      final high = source.indexOf('LocationAccuracy.high,');
      expect(low, isNonNegative);
      expect(high, greaterThan(low));
      expect(
        RegExp(
          r'^\s+(final|late|var)?\s*Position\??\s+_',
          multiLine: true,
        ).hasMatch(source),
        isFalse,
        reason: 'no position field',
      );
      final nearby = File('lib/core/location/nearby.dart').readAsStringSync();
      expect(nearby.contains('SharedPreferences'), isFalse);
      expect(nearby.contains('JsonDiskCache'), isFalse);
    });

    test('the controller keeps the cell in memory and reads the position '
        'at most every 5 minutes', () async {
      final clock = FakeClock();
      final service = FakeCoarseLocationService(h3);
      final container = ProviderContainer(
        overrides: [
          clockProvider.overrideWithValue(clock),
          h3ServiceProvider.overrideWithValue(h3),
          coarseLocationServiceProvider.overrideWithValue(service),
        ],
      );
      addTearDown(container.dispose);
      final controller = container.read(nearbyProvider.notifier);

      expect(await controller.current(), isNull);
      expect(service.calls, 0, reason: 'no read before the opt-in');

      expect((await controller.enable())?.value, spilCell6);
      expect(container.read(nearbyProvider).enabled, isTrue);
      clock.advance(const Duration(minutes: 4));
      expect((await controller.current())?.value, spilCell6);
      expect(service.calls, 1);

      clock.advance(const Duration(minutes: 2));
      expect((await controller.current())?.value, spilCell6);
      expect(service.calls, 2);

      controller.disable();
      expect(container.read(nearbyProvider).cell, isNull);
      expect(await controller.current(), isNull);
      expect(service.calls, 2);
    });

    test('a withdrawn permission turns near me off without a prompt', () async {
      final clock = FakeClock();
      final service = FakeCoarseLocationService(h3);
      final container = ProviderContainer(
        overrides: [
          clockProvider.overrideWithValue(clock),
          coarseLocationServiceProvider.overrideWithValue(service),
        ],
      );
      addTearDown(container.dispose);
      final controller = container.read(nearbyProvider.notifier);
      await controller.enable();
      service.permissionPromptPending = true;
      clock.advance(const Duration(minutes: 6));
      expect(await controller.current(), isNull);
      expect(service.calls, 1);
      expect(container.read(nearbyProvider).enabled, isFalse);
    });

    test('a refused permission leaves near me off', () async {
      final service = FakeCoarseLocationService(
        h3,
        failure: LocationFailure.deniedForever,
      );
      final container = ProviderContainer(
        overrides: [coarseLocationServiceProvider.overrideWithValue(service)],
      );
      addTearDown(container.dispose);
      expect(await container.read(nearbyProvider.notifier).enable(), isNull);
      final state = container.read(nearbyProvider);
      expect(state.enabled, isFalse);
      expect(state.failure, LocationFailure.deniedForever);
    });
  });

  group('P1 and P5 requests with near', () {
    late FakeHttpAdapter adapter;
    late ApiClient client;
    late List<String> log;

    setUp(() {
      log = [];
      adapter = FakeHttpAdapter((request) {
        final path = request.uri.path;
        if (path.endsWith('/map/discoverable')) {
          return CannedResponse.json(200, {'month': 4, 'items': <Object>[]});
        }
        if (path.endsWith('/map/recent')) {
          return CannedResponse.json(200, {'items': <Object>[]});
        }
        return CannedResponse.json(200, {
          'items': <Object>[],
          'next_cursor': null,
        });
      });
      client = ApiClient(
        baseUrl: 'http://10.0.2.2:8000',
        gate: _Gate.new,
        dio: Dio()
          ..httpClientAdapter = adapter
          ..interceptors.add(SafeLogInterceptor(log: log.add)),
        sleep: (_) async {},
        logRequests: false,
      );
    });

    test('feed, discoverable and recent carry near and no coordinates; the '
        'log never shows the cell', () async {
      final near = NearCell.parse(spilCell6, h3);
      final feed = HttpFeedRepository(client);
      final map = HttpMapRepository(client);
      await feed.page(FeedTab.home, near: near);
      await feed.page(FeedTab.explore, near: near);
      await feed.page(FeedTab.home);
      await map.discoverable(near);
      await map.recent(near, limit: 10);

      final uris = [for (final r in adapter.requests) r.uri];
      expect(uris[0].path, '/api/v1/feed');
      expect(uris[0].queryParameters, {'limit': '20', 'near': spilCell6});
      expect(uris[1].path, '/api/v1/feed/explore');
      expect(uris[1].queryParameters['near'], spilCell6);
      expect(uris[2].queryParameters.containsKey('near'), isFalse);
      expect(uris[3].path, '/api/v1/map/discoverable');
      expect(uris[3].queryParameters, {'near': spilCell6, 'limit': '20'});
      expect(uris[4].path, '/api/v1/map/recent');
      expect(uris[4].queryParameters, {'near': spilCell6, 'limit': '10'});
      for (final r in adapter.requests) {
        expect(r.method, 'GET');
        expect(r.body, isEmpty);
        _expectNoCoordinates(r.uri.toString());
      }
      final logged = log.join('\n');
      expect(logged, isNotEmpty);
      expect(logged.contains(spilCell6), isFalse);
      expect(logged.contains('near'), isFalse);
      _expectNoCoordinates(logged);
      expect(jsonEncode(log), isNot(contains('863f')));
    });
  });
}

/// Records the resolutions asked from [latLngToCell] and every
/// [cellToParent] call.
final class _RecordingH3 extends TestH3Service {
  _RecordingH3();

  final List<int> resolutions = [];
  int parentCalls = 0;

  @override
  String? latLngToCell(double latitude, double longitude, int resolution) {
    resolutions.add(resolution);
    return super.latLngToCell(latitude, longitude, resolution);
  }

  @override
  String? cellToParent(String cell, int resolution) {
    parentCalls++;
    return super.cellToParent(cell, resolution);
  }
}

final class _NoH3 extends TestH3Service {
  const _NoH3();

  @override
  String? latLngToCell(double latitude, double longitude, int resolution) =>
      null;
}
