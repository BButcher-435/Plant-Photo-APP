/// Page-level 429 lock of the feed (SCREENS.md S05 "Rate limit").
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Wait after a 429 without `Retry-After`.
const Duration feedDefaultRateLimitWait = Duration(seconds: 30);

/// Whether [error] is a 429 answer.
bool isRateLimited(Object? error) =>
    error is ProblemException && error.status == 429;

/// The end of the feed's 429 wait, or `null` when no wait was started in
/// this session. Both tabs share it: the server counts the feed and the map
/// against one per-user limit, so a 429 on one tab locks the whole page.
final feedRateLimitProvider = NotifierProvider<FeedRateLimit, DateTime?>(
  FeedRateLimit.new,
);

/// Holds the feed's 429 lock; reset at every sign-in.
class FeedRateLimit extends Notifier<DateTime?> {
  @override
  DateTime? build() {
    ref.watch(sessionGenerationProvider);
    return null;
  }

  /// The rest of the wait, or `null` when loads are allowed.
  Duration? remaining() {
    final until = state;
    if (until == null) {
      return null;
    }
    final left = until.difference(ref.read(clockProvider).now());
    return left > Duration.zero ? left : null;
  }

  /// Starts (or extends) the wait after a 429 answer.
  void lock(Duration? retryAfter) {
    final until = ref
        .read(clockProvider)
        .now()
        .add(retryAfter ?? feedDefaultRateLimitWait);
    final current = state;
    if (current == null || until.isAfter(current)) {
      state = until;
    }
  }

  /// Runs [load] unless the wait is still running; then it throws a local
  /// 429 with the remaining time and sends nothing. A 429 from [load]
  /// starts the wait.
  Future<T> guard<T>(Future<T> Function() load) async {
    final left = remaining();
    if (left != null) {
      throw ProblemException(
        status: 429,
        code: 'rate_limited',
        retryAfter: Duration(seconds: (left.inMilliseconds / 1000).ceil()),
      );
    }
    try {
      return await load();
    } on ProblemException catch (e) {
      if (e.status == 429 && ref.mounted) {
        lock(e.retryAfter);
      }
      rethrow;
    }
  }
}
