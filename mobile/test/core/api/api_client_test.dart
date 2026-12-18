import 'dart:math';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/api_operation.dart';
import 'package:circuif/core/api/retry_policy.dart';
import 'package:circuif/features/auth/data/auth_operations.dart';
import 'package:circuif/features/auth/data/http_auth_repository.dart';
import 'package:circuif/features/observations/data/observation_operations.dart';
import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../helpers/fake_http_adapter.dart';

/// Hands out a fixed token and records how often it was asked.
final class _StaticGate implements AccessTokenGate {
  int calls = 0;

  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) {
    calls++;
    return call('tok-1');
  }
}

const _get = ApiOperation('test.get', 'GET', '/observations/{observation_id}');
const _post = ApiOperation('test.post', 'POST', '/observations');
const _public = ApiOperation(
  'test.public',
  'GET',
  '/species',
  auth: AuthMode.none,
);

void main() {
  late FakeHttpAdapter adapter;
  late ApiClient client;
  late _StaticGate gate;
  late List<Duration> sleeps;

  ApiClient build({RetryPolicy? policy}) {
    final dio = Dio()..httpClientAdapter = adapter;
    return ApiClient(
      baseUrl: 'http://10.0.2.2:8000',
      gate: () => gate,
      dio: dio,
      retryPolicy: policy ?? RetryPolicy(random: Random(1)),
      sleep: (d) async => sleeps.add(d),
      random: Random(7),
      logRequests: false,
    );
  }

  setUp(() {
    gate = _StaticGate();
    sleeps = [];
    adapter = FakeHttpAdapter((_) => CannedResponse.json(200, {'ok': true}));
    client = build();
  });

  test('sends base URL with /api/v1, default headers and bearer', () async {
    await client.getJson(_get, path: {'observation_id': 'a b'});
    final request = adapter.requests.single;
    expect(
      request.uri.toString(),
      'http://10.0.2.2:8000/api/v1/observations/a%20b',
    );
    expect(request.headers['Accept'], 'application/json');
    expect(request.headers['Accept-Language'], 'tr-TR');
    expect(request.headers['Authorization'], 'Bearer tok-1');
    expect(request.headers['X-Request-ID'], matches(RegExp(r'^[0-9a-f]{32}$')));
    expect(gate.calls, 1);
  });

  test('public operations never carry a token', () async {
    await client.getJson(_public, query: {'q': 'cigdem', 'endemic': true});
    final request = adapter.requests.single;
    expect(request.headers.containsKey('Authorization'), isFalse);
    expect(request.uri.queryParameters, {'q': 'cigdem', 'endemic': 'true'});
    expect(gate.calls, 0);
  });

  test('null query values are dropped and DateTimes sent as UTC', () async {
    await client.getJson(
      _public,
      query: {'cursor': null, 'since': DateTime.utc(2026, 4, 12, 7, 30)},
    );
    expect(adapter.requests.single.uri.queryParameters, {
      'since': '2026-04-12T07:30:00.000Z',
    });
  });

  test('every attempt gets a fresh request id', () async {
    await client.getJson(_public);
    await client.getJson(_public);
    final ids = adapter.requests.map((r) => r.headers['X-Request-ID']).toSet();
    expect(ids, hasLength(2));
  });

  test('JSON bodies are encoded and 204 returns null', () async {
    adapter.handler = (_) => const CannedResponse(204);
    final result = await client.send(_post, body: {'media_id': 'm1'});
    expect(result, isNull);
    expect(adapter.requests.single.body, '{"media_id":"m1"}');
    expect(
      adapter.requests.single.options.contentType,
      startsWith('application/json'),
    );
  });

  test('problem+json bodies become ProblemException with extensions', () async {
    adapter.handler = (_) => CannedResponse.problem(
      422,
      'weak_password',
      extra: {
        'issues': ['too_short', 'too_common'],
        'errors': [
          {
            'loc': ['body', 'password'],
            'message': 'x',
            'type': 'value_error',
          },
        ],
      },
    );
    final error = await client
        .send(_post, body: const {})
        .then<Object?>((_) => null, onError: (Object e) => e);
    expect(error, isA<ProblemException>());
    final problem = error! as ProblemException;
    expect(problem.status, 422);
    expect(problem.code, 'weak_password');
    expect(problem.weakPasswordIssues, ['too_short', 'too_common']);
    expect(problem.errors.single.bodyField, 'password');
    expect(problem.requestId, 'r1');
  });

  test('non-JSON error bodies are classified by status', () async {
    adapter.handler = (_) => const CannedResponse(
      502,
      body: '<html>bad gateway</html>',
      headers: {
        'content-type': ['text/html'],
      },
    );
    await expectLater(
      client.send(_post, body: const {}),
      throwsA(
        isA<ProblemException>()
            .having((e) => e.status, 'status', 502)
            .having((e) => e.code, 'code', 'internal_error'),
      ),
    );
  });

  test('GET retries 503 twice with backoff, then surfaces', () async {
    adapter.handler = (_) => CannedResponse.problem(503, 'service_unavailable');
    await expectLater(
      client.getJson(_public),
      throwsA(isA<ProblemException>()),
    );
    expect(adapter.requests, hasLength(3));
    expect(sleeps, hasLength(2));
    expect(sleeps[0].inMilliseconds, inInclusiveRange(1000, 1200));
    expect(sleeps[1].inMilliseconds, inInclusiveRange(3000, 3600));
  });

  test('GET retry succeeds after one transient failure', () async {
    var n = 0;
    adapter.handler = (_) => n++ == 0
        ? const CannedResponse(0, error: DioExceptionType.connectionError)
        : CannedResponse.json(200, {'ok': true});
    expect(await client.getJson(_public), {'ok': true});
    expect(adapter.requests, hasLength(2));
  });

  test('429 honours Retry-After when short', () async {
    var n = 0;
    adapter.handler = (_) => n++ == 0
        ? CannedResponse.problem(
            429,
            'rate_limited',
            headers: {
              'retry-after': ['2'],
            },
          )
        : CannedResponse.json(200, {'ok': true});
    await client.getJson(_public);
    expect(sleeps, [const Duration(seconds: 2)]);
  });

  test('429 with a long Retry-After reaches the caller', () async {
    adapter.handler = (_) =>
        CannedResponse.problem(429, 'rate_limited', extra: {'retry_after': 45});
    await expectLater(
      client.getJson(_public),
      throwsA(
        isA<ProblemException>().having(
          (e) => e.retryAfter,
          'retryAfter',
          const Duration(seconds: 45),
        ),
      ),
    );
    expect(adapter.requests, hasLength(1));
  });

  test('non-idempotent POST is not retried', () async {
    adapter.handler = (_) => CannedResponse.problem(503, 'service_unavailable');
    await expectLater(
      client.send(_post, body: const {}),
      throwsA(isA<ProblemException>()),
    );
    expect(adapter.requests, hasLength(1));
  });

  test('POST marked retryable is retried', () async {
    var n = 0;
    adapter.handler = (_) => n++ == 0
        ? const CannedResponse(0, error: DioExceptionType.receiveTimeout)
        : CannedResponse.json(202, {'id': 'o1'});
    await client.sendJson(_post, body: const {}, retryable: true);
    expect(adapter.requests, hasLength(2));
  });

  test('POST /auth/refresh is never retried', () async {
    adapter.handler = (_) =>
        const CannedResponse(0, error: DioExceptionType.connectionError);
    final repo = HttpAuthRepository(client);
    await expectLater(
      repo.refresh('r-token'),
      throwsA(isA<NetworkException>()),
    );
    expect(adapter.requests, hasLength(1));
    expect(
      adapter.requests.single.headers.containsKey('Authorization'),
      isFalse,
    );
    expect(AuthOperations.refresh.auth, AuthMode.none);
  });

  test('transport errors map to typed exceptions', () async {
    adapter.handler = (_) =>
        const CannedResponse(0, error: DioExceptionType.connectionTimeout);
    await expectLater(
      client.send(ObservationOperations.submit, body: const {}),
      throwsA(isA<ApiTimeoutException>()),
    );
  });

  test('an explicit access token bypasses the gate', () async {
    await client.sendJson(AuthOperations.me, accessToken: 'direct');
    expect(adapter.requests.single.headers['Authorization'], 'Bearer direct');
    expect(gate.calls, 0);
  });

  test(
    'a 2xx body that is not JSON is an UnexpectedResponseException',
    () async {
      adapter.handler = (_) => const CannedResponse(200, body: 'nope');
      await expectLater(
        client.getJson(_public),
        throwsA(isA<UnexpectedResponseException>()),
      );
    },
  );

  test('a missing path parameter is a programming error', () {
    expect(() => _get.resolve(), throwsArgumentError);
  });
}
