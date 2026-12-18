/// A per-second countdown for rate-limit waits (SCREENS.md 0.7).
library;

import 'dart:async';

import 'package:material_ui/material_ui.dart';

/// The whole seconds left until [until] at [now], rounded up; 0 when
/// [until] is `null` or has passed.
int secondsUntil(DateTime? until, DateTime now) {
  if (until == null) {
    return 0;
  }
  final left = until.difference(now);
  return left <= Duration.zero ? 0 : (left.inMilliseconds / 1000).ceil();
}

/// Rebuilds [builder] whenever the whole seconds left until [until] change,
/// and once more when they reach 0; no timer runs while nothing is left.
///
/// A countdown is content, not decoration: it keeps ticking under reduced
/// motion (DESIGN_SYSTEM.md 9.3).
class CountdownBuilder extends StatefulWidget {
  /// Creates the countdown.
  const CountdownBuilder({
    super.key,
    required this.until,
    required this.now,
    required this.builder,
  });

  /// End of the wait; `null` means no wait.
  final DateTime? until;

  /// The time source (the app clock, so tests can move it).
  final DateTime Function() now;

  /// Builds the content for the seconds left.
  final Widget Function(BuildContext context, int secondsLeft) builder;

  @override
  State<CountdownBuilder> createState() => _CountdownBuilderState();
}

class _CountdownBuilderState extends State<CountdownBuilder> {
  Timer? _timer;

  int get _secondsLeft => secondsUntil(widget.until, widget.now());

  /// Schedules the next wake; [previous] is the clock reading of the wake
  /// that calls it (`null` for a new end).
  void _schedule({DateTime? previous}) {
    _timer?.cancel();
    _timer = null;
    final until = widget.until;
    final now = widget.now();
    final seconds = secondsUntil(until, now);
    if (until == null || seconds <= 0) {
      return;
    }
    // Wake when the shown value changes: the remaining time drops to
    // `seconds - 1` whole seconds (always more than zero from now).
    var wait = until.difference(now) - Duration(seconds: seconds - 1);
    if (previous != null && !now.isAfter(previous)) {
      // The clock did not move since the last wake (a test clock): the
      // same wait would come again and again, so wait a whole second.
      wait = const Duration(seconds: 1);
    } else {
      // Timers count whole milliseconds; rounding up keeps the wake from
      // landing just before the change.
      wait = Duration(milliseconds: (wait.inMicroseconds / 1000).ceil());
    }
    _timer = Timer(wait, () {
      if (!mounted) {
        return;
      }
      setState(() => _schedule(previous: now));
    });
  }

  @override
  void initState() {
    super.initState();
    _schedule();
  }

  @override
  void didUpdateWidget(covariant CountdownBuilder oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.until != widget.until) {
      _schedule();
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.builder(context, _secondsLeft);
}
