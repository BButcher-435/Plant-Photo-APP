import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';

/// One recorded request.
final class RecordedRequest {
  RecordedRequest(this.options, this.body);

  final RequestOptions options;
  final String body;

  String get method => options.method;
  Uri get uri => options.uri;
  Map<String, dynamic> get headers => options.headers;
}

/// A canned answer.
final class CannedResponse {
  const CannedResponse(
    this.status, {
    this.body = '',
    this.headers = const {},
    this.error,
  });

  factory CannedResponse.json(
    int status,
    Object? json, {
    String contentType = 'application/json',
    Map<String, List<String>> headers = const {},
  }) => CannedResponse(
    status,
    body: jsonEncode(json),
    headers: {
      'content-type': [contentType],
      ...headers,
    },
  );

  factory CannedResponse.problem(
    int status,
    String code, {
    Map<String, Object?> extra = const {},
    Map<String, List<String>> headers = const {},
  }) => CannedResponse.json(
    status,
    {
      'type': 'urn:circuif:problem:$code',
      'title': 'Error',
      'status': status,
      'detail': 'developer text',
      'code': code,
      'request_id': 'r1',
      ...extra,
    },
    contentType: 'application/problem+json',
    headers: headers,
  );

  final int status;
  final String body;
  final Map<String, List<String>> headers;

  /// When set, the adapter throws this transport error instead.
  final DioExceptionType? error;
}

/// A dio adapter that answers from a handler and records every request.
final class FakeHttpAdapter implements HttpClientAdapter {
  FakeHttpAdapter(this.handler);

  /// Returns the answer for a request.
  CannedResponse Function(RecordedRequest request) handler;

  final List<RecordedRequest> requests = [];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    final bytes = <int>[];
    if (requestStream != null) {
      await for (final chunk in requestStream) {
        bytes.addAll(chunk);
      }
    }
    final recorded = RecordedRequest(
      options,
      utf8.decode(bytes, allowMalformed: true),
    );
    requests.add(recorded);
    final answer = handler(recorded);
    if (answer.error != null) {
      throw DioException(requestOptions: options, type: answer.error!);
    }
    return ResponseBody.fromString(
      answer.body,
      answer.status,
      headers: answer.headers,
    );
  }

  @override
  void close({bool force = false}) {}
}
