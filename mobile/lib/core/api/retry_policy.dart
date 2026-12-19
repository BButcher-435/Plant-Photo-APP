/// Automatic retry rules (API_NOTES.md sections 5.4, 7.2 and 7.3).
library;

import 'dart:math';

import 'package:circuif/core/api/api_exception.dart';

/// Decides whether and when a failed request is sent again.
///
/// - Transient failures (network error, timeout, 500, 502, 503, 504) are
///   retried up to [maxRetries] times after 1 s and 3 s plus up to 20 %
///   jitter; a 503 with `Retry-After` waits that long instead.
/// - 429 waits `Retry-After` (else 30 s); waits longer than
///   [maxAutomaticWait] are not taken automatically: the error reaches the
///   UI, which shows the countdown.
/// - Only idempotent requests are retried: GET, PUT, DELETE, and POSTs the
///   caller marks as safe to repeat (`retryable: true`, e.g.
///   `POST /observations`, logout, mark-read). `POST /auth/refresh` is never
///   marked.
final class RetryPolicy {
  /// Creates a policy. [random] drives the jitter (seeded in tests).
  RetryPolicy({
    this.maxRetries = 2,
    this.maxAutomaticWait = const Duration(seconds: 10),
    Random? random,
  }) : _random = random ?? Random();

  /// Maximum number of automatic resends.
  final int maxRetries;

  /// Longest `Retry-After` the client waits for by itself.
  final Duration maxAutomaticWait;

  final Random _random;

  static const List<Duration> _baseDelays = [
    Duration(seconds: 1),
    Duration(seconds: 3),
  ];

  /// Default wait for a 429 without `Retry-After`.
  static const Duration defaultRateLimitWait = Duration(seconds: 30);

  /// The delay before resend number `retriesDone + 1`, or `null` when
  /// [error] must be surfaced.
  Duration? delayFor(
    ApiException error, {
    required int retriesDone,
    required bool idempotent,
  }) {
    if (!idempotent || retriesDone >= maxRetries) {
      return null;
    }
    switch (error) {
      case NetworkException() || ApiTimeoutException():
        return _backoff(retriesDone);
      case ProblemException(status: 429, :final retryAfter):
        final wait = retryAfter ?? defaultRateLimitWait;
        return wait <= maxAutomaticWait ? wait : null;
      case ProblemException(:final status, :final retryAfter)
          when status == 500 || status == 502 || status == 503 || status == 504:
        if (retryAfter != null) {
          return retryAfter <= maxAutomaticWait ? retryAfter : null;
        }
        return _backoff(retriesDone);
      default:
        return null;
    }
  }

  Duration _backoff(int retriesDone) {
    final base =
        _baseDelays[retriesDone < _baseDelays.length
            ? retriesDone
            : _baseDelays.length - 1];
    final jitterMs = (base.inMilliseconds * 0.2 * _random.nextDouble()).round();
    return base + Duration(milliseconds: jitterMs);
  }
}
