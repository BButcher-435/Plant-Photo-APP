/// Injectable wall clock and monotonic time.
library;

/// The app's time source. The app uses [SystemClock]; tests and the fake
/// backend's tests use [FakeClock].
abstract interface class Clock {
  /// Current wall-clock time in UTC.
  DateTime now();

  /// Monotonic elapsed time since an arbitrary origin; used for token
  /// expiry so the device's wall clock never matters.
  Duration monotonic();
}

/// The real clock.
final class SystemClock implements Clock {
  /// Creates a system clock.
  SystemClock() : _watch = Stopwatch()..start();

  final Stopwatch _watch;

  @override
  DateTime now() => DateTime.now().toUtc();

  @override
  Duration monotonic() => _watch.elapsed;
}

/// A manually advanced clock for tests.
final class FakeClock implements Clock {
  /// Creates a clock at [start] (default `2026-04-12T07:30:00Z`).
  FakeClock([DateTime? start])
    : _now = (start ?? DateTime.utc(2026, 4, 12, 7, 30)).toUtc();

  DateTime _now;
  Duration _mono = Duration.zero;

  @override
  DateTime now() => _now;

  @override
  Duration monotonic() => _mono;

  /// Moves both clocks forward by [by].
  void advance(Duration by) {
    _now = _now.add(by);
    _mono += by;
  }
}
