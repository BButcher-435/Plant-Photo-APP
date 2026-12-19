import 'dart:math';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/safe_log_interceptor.dart';
import 'package:circuif/core/logging/app_logger.dart';
import 'package:circuif/features/observations/data/observation_operations.dart';
import 'package:circuif/features/species/data/species_operations.dart';
import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../helpers/fake_http_adapter.dart';

final class _Gate implements AccessTokenGate {
  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) =>
      call('secret-access-token');
}

void main() {
  test(
    'P5: logs only method, template, status, duration and request id',
    () async {
      final lines = <String>[];
      final dio = Dio()
        ..httpClientAdapter = FakeHttpAdapter(
          (_) => CannedResponse.json(202, {'id': 'o1', 'latitude': 38.5536}),
        )
        ..interceptors.add(SafeLogInterceptor(log: lines.add));
      final client = ApiClient(
        baseUrl: 'http://10.0.2.2:8000',
        gate: _Gate.new,
        dio: dio,
        random: Random(3),
        logRequests: false,
      );
      await client.sendJson(
        ObservationOperations.submit,
        body: {
          'media_id': 'm1',
          'latitude': 38.5536,
          'longitude': 27.418,
          'note': 'demo@example.com',
        },
        retryable: true,
      );
      await client.getJson(
        SpeciesOperations.observations,
        path: {'species_id': 'abc-123'},
        query: {'cursor': 'opaque-cursor'},
      );
      expect(lines, hasLength(2));
      expect(lines[0], startsWith('POST /observations -> 202 '));
      expect(lines[0], matches(RegExp(r'rid=[0-9a-f]{32}$')));
      expect(
        lines[1],
        startsWith('GET /species/{species_id}/observations -> 202'),
      );
      for (final line in lines) {
        expect(line, isNot(contains('38.5')));
        expect(line, isNot(contains('27.4')));
        expect(line, isNot(contains('secret-access-token')));
        expect(line, isNot(contains('@')));
        expect(line, isNot(contains('abc-123')));
        expect(line, isNot(contains('opaque-cursor')));
      }
    },
  );

  test('AppLogger reduces arbitrary errors to their type', () {
    final lines = <String>[];
    AppLogger.sink = lines.add;
    addTearDown(() => AppLogger.sink = null);
    AppLogger.warn('upload failed', StateError('lat=38.55 lng=27.41'));
    expect(lines.single, 'WARN upload failed (StateError)');
  });
}
