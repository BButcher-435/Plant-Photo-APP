/// The HTTP client of the API (TASK.md section 6.4).
library;

import 'dart:convert';
import 'dart:math';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/api_operation.dart';
import 'package:circuif/core/api/retry_policy.dart';
import 'package:circuif/core/api/safe_log_interceptor.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';

/// Waits for a duration; injectable so tests do not sleep.
typedef Sleeper = Future<void> Function(Duration duration);

/// Sends [ApiOperation]s to `{baseUrl}/api/v1`.
///
/// - Headers: `Accept: application/json`, `Accept-Language: tr-TR`, a fresh
///   `X-Request-ID` (32 lowercase hex characters) per attempt, and
///   `Authorization: Bearer` only for [AuthMode.required] operations.
/// - Authenticated calls go through [AccessTokenGate.authorized], which
///   refreshes proactively and once more on 401.
/// - Non-2xx answers become [ProblemException] (problem+json, or status
///   only for non-JSON bodies); transport failures become
///   [NetworkException], [ApiTimeoutException] or
///   [RequestCancelledException].
/// - Transient failures are retried by [RetryPolicy].
///
/// Repositories call [getJson], [sendJson] and [sendVoid] and parse the
/// result with the DTO's `fromJson`.
final class ApiClient {
  /// Creates a client for [baseUrl] (scheme, host and port; no path).
  ApiClient({
    required String baseUrl,
    required this.gate,
    Dio? dio,
    RetryPolicy? retryPolicy,
    Sleeper? sleep,
    Random? random,
    bool logRequests = kDebugMode,
  }) : _retryPolicy = retryPolicy ?? RetryPolicy(),
       _sleep = sleep ?? Future<void>.delayed,
       _random = random ?? Random.secure(),
       dio = dio ?? Dio() {
    this.dio.options
      ..baseUrl = '$baseUrl/api/v1'
      ..connectTimeout = connectTimeout
      ..receiveTimeout = receiveTimeout
      ..listFormat = ListFormat.multi;
    if (logRequests) {
      this.dio.interceptors.add(SafeLogInterceptor());
    }
  }

  /// API connect timeout (API_NOTES.md 8.3).
  static const Duration connectTimeout = Duration(seconds: 10);

  /// API receive timeout (API_NOTES.md 8.3).
  static const Duration receiveTimeout = Duration(seconds: 20);

  /// The underlying dio instance (tests replace its adapter).
  final Dio dio;

  /// Returns the token gate (read lazily to avoid a provider cycle).
  final AccessTokenGate Function() gate;
  final RetryPolicy _retryPolicy;
  final Sleeper _sleep;
  final Random _random;

  /// Sends [op] and returns the decoded JSON object.
  Future<Map<String, Object?>> getJson(
    ApiOperation op, {
    Map<String, String> path = const {},
    Map<String, Object?> query = const {},
    CancelToken? cancelToken,
  }) async => _object(
    await send(op, path: path, query: query, cancelToken: cancelToken),
    op,
  );

  /// Sends [op] with [body] and returns the decoded JSON object.
  Future<Map<String, Object?>> sendJson(
    ApiOperation op, {
    Map<String, String> path = const {},
    Map<String, Object?> query = const {},
    Object? body,
    bool retryable = false,
    String? accessToken,
    CancelToken? cancelToken,
  }) async => _object(
    await send(
      op,
      path: path,
      query: query,
      body: body,
      retryable: retryable,
      accessToken: accessToken,
      cancelToken: cancelToken,
    ),
    op,
  );

  /// Sends [op] and ignores the body (204 answers).
  Future<void> sendVoid(
    ApiOperation op, {
    Map<String, String> path = const {},
    Map<String, Object?> query = const {},
    Object? body,
    bool retryable = false,
    String? accessToken,
    CancelToken? cancelToken,
  }) async {
    await send(
      op,
      path: path,
      query: query,
      body: body,
      retryable: retryable,
      accessToken: accessToken,
      cancelToken: cancelToken,
    );
  }

  /// Sends [op] and returns the decoded JSON body (`null` when empty).
  ///
  /// [path] fills the `{param}` placeholders; `null` query values are
  /// dropped, `DateTime`s are sent as UTC ISO strings. [retryable] marks a
  /// non-idempotent method as safe to resend. [accessToken] bypasses the
  /// gate (used by `SessionController` itself).
  Future<Object?> send(
    ApiOperation op, {
    Map<String, String> path = const {},
    Map<String, Object?> query = const {},
    Object? body,
    bool retryable = false,
    String? accessToken,
    CancelToken? cancelToken,
  }) {
    final resolved = op.resolve(path);
    final cleanQuery = _cleanQuery(query);
    Future<Object?> attempt(String? token) => _withRetries(
      op,
      resolved,
      cleanQuery,
      body,
      token,
      retryable || op.isIdempotentMethod,
      cancelToken,
    );
    if (op.auth == AuthMode.none) {
      return attempt(null);
    }
    if (accessToken != null) {
      return attempt(accessToken);
    }
    return gate().authorized(attempt);
  }

  Future<Object?> _withRetries(
    ApiOperation op,
    String path,
    Map<String, Object?> query,
    Object? body,
    String? token,
    bool idempotent,
    CancelToken? cancelToken,
  ) async {
    var retries = 0;
    while (true) {
      try {
        return await _sendOnce(op, path, query, body, token, cancelToken);
      } on ApiException catch (e) {
        final delay = _retryPolicy.delayFor(
          e,
          retriesDone: retries,
          idempotent: idempotent,
        );
        if (delay == null) {
          rethrow;
        }
        retries++;
        await _sleep(delay);
      }
    }
  }

  Future<Object?> _sendOnce(
    ApiOperation op,
    String path,
    Map<String, Object?> query,
    Object? body,
    String? token,
    CancelToken? cancelToken,
  ) async {
    final Response<String> response;
    try {
      response = await dio.request<String>(
        path,
        data: body == null ? null : jsonEncode(body),
        queryParameters: query.isEmpty ? null : query,
        cancelToken: cancelToken,
        options: Options(
          method: op.method,
          headers: {
            'Accept': 'application/json',
            'Accept-Language': 'tr-TR',
            'X-Request-ID': newRequestId(),
            'Authorization': ?(token == null ? null : 'Bearer $token'),
          },
          contentType: body == null ? null : Headers.jsonContentType,
          responseType: ResponseType.plain,
          validateStatus: (_) => true,
          extra: {SafeLogInterceptor.operationKey: op},
        ),
      );
    } on DioException catch (e) {
      throw mapDioException(e);
    }
    final status = response.statusCode ?? 0;
    final text = response.data ?? '';
    if (status >= 200 && status < 300) {
      if (text.trim().isEmpty) {
        return null;
      }
      try {
        return jsonDecode(text);
      } on FormatException {
        throw UnexpectedResponseException('invalid JSON from ${op.id}');
      }
    }
    throw problemFromBody(
      status,
      text,
      retryAfterHeader: response.headers.value('retry-after'),
    );
  }

  /// 32 random lowercase hex characters.
  String newRequestId() {
    final buffer = StringBuffer();
    for (var i = 0; i < 16; i++) {
      buffer.write(_random.nextInt(256).toRadixString(16).padLeft(2, '0'));
    }
    return buffer.toString();
  }

  Map<String, Object?> _object(Object? decoded, ApiOperation op) {
    if (decoded is Map) {
      return decoded.cast<String, Object?>();
    }
    throw UnexpectedResponseException('expected an object from ${op.id}');
  }

  static Map<String, Object?> _cleanQuery(Map<String, Object?> query) {
    final out = <String, Object?>{};
    query.forEach((key, value) {
      if (value == null) {
        return;
      }
      out[key] = switch (value) {
        final DateTime time => utcIso(time),
        final bool flag => flag ? 'true' : 'false',
        final Iterable<Object?> list => list.map((e) => '$e').toList(),
        _ => '$value',
      };
    });
    return out;
  }
}

/// Parses an error body: a problem document when it is JSON with a `code`
/// or `status`, otherwise a problem classified by [status] alone.
ProblemException problemFromBody(
  int status,
  String body, {
  String? retryAfterHeader,
}) {
  if (body.trim().startsWith('{')) {
    try {
      final decoded = jsonDecode(body);
      if (decoded is Map) {
        return ProblemException.fromJson(
          status,
          decoded.cast<String, Object?>(),
          retryAfterHeader: retryAfterHeader,
        );
      }
    } on FormatException {
      return ProblemException.fromStatus(
        status,
        retryAfterHeader: retryAfterHeader,
      );
    }
  }
  return ProblemException.fromStatus(
    status,
    retryAfterHeader: retryAfterHeader,
  );
}

/// Maps a dio transport failure to an [ApiException].
ApiException mapDioException(DioException e) => switch (e.type) {
  DioExceptionType.connectionTimeout ||
  DioExceptionType.sendTimeout ||
  DioExceptionType.receiveTimeout ||
  DioExceptionType.transformTimeout => const ApiTimeoutException(),
  DioExceptionType.cancel => const RequestCancelledException(),
  DioExceptionType.badResponse => ProblemException.fromStatus(
    e.response?.statusCode ?? 0,
  ),
  DioExceptionType.connectionError ||
  DioExceptionType.badCertificate ||
  DioExceptionType.unknown => const NetworkException(),
};
