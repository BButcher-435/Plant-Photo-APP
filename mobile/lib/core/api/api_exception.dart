/// Exceptions thrown by every repository (HTTP and fake alike).
library;

import 'package:circuif/core/models/json_read.dart';

/// Base class of all API failures. Switch on the subtype; decide on
/// [ProblemException.code], never on the developer `detail` text.
sealed class ApiException implements Exception {
  const ApiException();
}

/// One entry of `errors` in a `request_validation_failed` problem.
final class FieldError {
  /// Creates a [FieldError].
  const FieldError({required this.loc, required this.message, this.type});

  /// Parses an `errors[]` entry.
  factory FieldError.fromJson(Map<String, Object?> json) => FieldError(
    loc: (json['loc'] is List)
        ? asJsonList(json['loc']).map((e) => '$e').toList(growable: false)
        : const [],
    message: json['message'] is String ? json['message']! as String : '',
    type: json['type'] is String ? json['type']! as String : null,
  );

  /// Location, e.g. `["body", "username"]`.
  final List<String> loc;

  /// Developer message (English; not for users).
  final String message;

  /// Error type.
  final String? type;

  /// The body field this error points at, if any (`loc[1]` when
  /// `loc[0] == "body"`).
  String? get bodyField =>
      (loc.length >= 2 && loc.first == 'body') ? loc[1] : null;
}

/// A non-2xx API answer parsed as an RFC 9457 problem document.
final class ProblemException extends ApiException {
  /// Creates a [ProblemException].
  const ProblemException({
    required this.status,
    required this.code,
    this.detail,
    this.requestId,
    this.retryAfter,
    this.errors = const [],
    this.weakPasswordIssues = const [],
    this.maxBytes,
    this.rule,
  });

  /// Parses a problem document. [retryAfterHeader] is the `Retry-After`
  /// header value, which wins over the `retry_after` member.
  factory ProblemException.fromJson(
    int status,
    Map<String, Object?> json, {
    String? retryAfterHeader,
  }) {
    final headerSeconds = int.tryParse(retryAfterHeader?.trim() ?? '');
    final bodySeconds = json['retry_after'] is num
        ? (json['retry_after']! as num).toInt()
        : null;
    final seconds = headerSeconds ?? bodySeconds;
    return ProblemException(
      status: json['status'] is num ? (json['status']! as num).toInt() : status,
      code: json['code'] is String
          ? json['code']! as String
          : codeForStatus(status),
      detail: json['detail'] is String ? json['detail']! as String : null,
      requestId: json['request_id'] is String
          ? json['request_id']! as String
          : null,
      retryAfter: seconds == null ? null : Duration(seconds: seconds),
      errors: json['errors'] is List
          ? asJsonList(json['errors'])
                .whereType<Map<Object?, Object?>>()
                .map((e) => FieldError.fromJson(asJsonMap(e)))
                .toList(growable: false)
          : const [],
      weakPasswordIssues: json['issues'] is List
          ? asJsonList(json['issues'])
                .whereType<String>()
                .toList(growable: false)
          : const [],
      maxBytes: json['max_bytes'] is num
          ? (json['max_bytes']! as num).toInt()
          : null,
      rule: json['rule'] is String ? json['rule']! as String : null,
    );
  }

  /// A problem for a non-JSON error body, classified by status alone.
  factory ProblemException.fromStatus(int status, {String? retryAfterHeader}) {
    final seconds = int.tryParse(retryAfterHeader?.trim() ?? '');
    return ProblemException(
      status: status,
      code: codeForStatus(status),
      retryAfter: seconds == null ? null : Duration(seconds: seconds),
    );
  }

  /// The generic code used when a body carries none.
  static String codeForStatus(int status) => switch (status) {
    400 => 'bad_request',
    401 => 'authentication_required',
    403 => 'permission_denied',
    404 => 'not_found',
    405 => 'method_not_allowed',
    409 => 'conflict',
    410 => 'gone',
    413 => 'payload_too_large',
    415 => 'unsupported_media_type',
    422 => 'request_validation_failed',
    429 => 'rate_limited',
    503 => 'service_unavailable',
    _ => status >= 500 ? 'internal_error' : 'http_$status',
  };

  /// HTTP status.
  final int status;

  /// Stable machine code (`invalid_cursor`, `email_taken`, ...).
  final String code;

  /// Developer text in English. Never show it to users.
  final String? detail;

  /// Server request id, for support.
  final String? requestId;

  /// Wait time for `rate_limited`.
  final Duration? retryAfter;

  /// `errors` of `request_validation_failed`.
  final List<FieldError> errors;

  /// `issues` of `weak_password`.
  final List<String> weakPasswordIssues;

  /// `max_bytes` of `upload_too_large`.
  final int? maxBytes;

  /// `rule` of `content_rejected`.
  final String? rule;

  /// Whether this is a 401 that a token refresh may cure.
  bool get isAuthFailure =>
      status == 401 &&
      (code == 'invalid_token' ||
          code == 'token_revoked' ||
          code == 'authentication_required');

  /// Whether paging must restart from the first page.
  bool get isStalePaging => code == 'invalid_cursor' || code == 'feed_expired';

  @override
  String toString() => 'ProblemException($status, $code)';
}

/// No connection, DNS failure, TLS failure or connection refused.
final class NetworkException extends ApiException {
  /// Creates a [NetworkException].
  const NetworkException();

  @override
  String toString() => 'NetworkException';
}

/// Connect, send or receive timeout.
final class ApiTimeoutException extends ApiException {
  /// Creates an [ApiTimeoutException].
  const ApiTimeoutException();

  @override
  String toString() => 'ApiTimeoutException';
}

/// The presigned storage POST answered non-2xx (XML body, not a problem).
final class StorageUploadException extends ApiException {
  /// Creates a [StorageUploadException].
  const StorageUploadException(this.status);

  /// HTTP status of the storage answer (403: form expired or signature
  /// mismatch; 400: size mismatch).
  final int status;

  @override
  String toString() => 'StorageUploadException($status)';
}

/// The session ended while a request waited for it; the user is signed out.
final class SessionExpiredException extends ApiException {
  /// Creates a [SessionExpiredException].
  const SessionExpiredException({this.security = false});

  /// True when the server detected refresh-token reuse.
  final bool security;

  @override
  String toString() => 'SessionExpiredException';
}

/// A 2xx answer whose body could not be parsed.
final class UnexpectedResponseException extends ApiException {
  /// Creates an [UnexpectedResponseException].
  const UnexpectedResponseException([this.reason = '']);

  /// Short developer reason (never contains body content).
  final String reason;

  @override
  String toString() => 'UnexpectedResponseException($reason)';
}

/// The caller cancelled the request (`CancelToken`).
final class RequestCancelledException extends ApiException {
  /// Creates a [RequestCancelledException].
  const RequestCancelledException();

  @override
  String toString() => 'RequestCancelledException';
}

/// Login answered 403 `account_frozen`: offer `POST /auth/reactivate`.
final class AccountFrozenException extends ApiException {
  /// Creates an [AccountFrozenException].
  const AccountFrozenException(this.problem);

  /// The underlying problem.
  final ProblemException problem;

  @override
  String toString() => 'AccountFrozenException';
}

/// Login answered 403 `account_banned`: explain and stay on login.
final class AccountBannedException extends ApiException {
  /// Creates an [AccountBannedException].
  const AccountBannedException(this.problem);

  /// The underlying problem.
  final ProblemException problem;

  @override
  String toString() => 'AccountBannedException';
}
