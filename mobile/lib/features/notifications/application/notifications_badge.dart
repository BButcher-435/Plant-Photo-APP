/// The notifications unread badge (SCREENS.md S04): `GET
/// /notifications/unread-count` at shell start, on app resume, every 60 s
/// in the foreground and after S22 marks items read; never in background.
library;

import 'dart:async';

import 'package:circuif/app/unread_badges.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/features/notifications/domain/notifications_repository.dart';
import 'package:circuif/features/notifications/notifications_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// Polls the unread notification count and reports it to [onCount].
final class NotificationsBadgeController {
  /// Creates the controller; call [start] to begin polling.
  NotificationsBadgeController({
    required NotificationsRepository repository,
    required this.onCount,
    this.interval = const Duration(seconds: 60),
  }) : _repo = repository;

  final NotificationsRepository _repo;

  /// Receives every successfully loaded count.
  final void Function(int count) onCount;

  /// Poll interval while the app is in the foreground.
  final Duration interval;

  Timer? _timer;
  bool _foreground = true;
  bool _started = false;
  bool _disposed = false;
  Future<void>? _running;

  /// Loads the count now and polls every [interval].
  void start() {
    if (_started || _disposed) {
      return;
    }
    _started = true;
    unawaited(refresh());
    _schedule();
  }

  /// Foreground changes: polling stops in the background and the count is
  /// requested again on resume.
  void setForeground(bool foreground) {
    if (_foreground == foreground || _disposed) {
      return;
    }
    _foreground = foreground;
    if (!_started) {
      return;
    }
    if (foreground) {
      unawaited(refresh());
      _schedule();
    } else {
      _timer?.cancel();
      _timer = null;
    }
  }

  void _schedule() {
    _timer?.cancel();
    _timer = Timer.periodic(interval, (_) => unawaited(refresh()));
  }

  /// Requests the count once (joined with a request already running).
  /// Failures keep the last shown count.
  Future<void> refresh() {
    if (_disposed || !_foreground) {
      return Future.value();
    }
    return _running ??= _load().whenComplete(() => _running = null);
  }

  Future<void> _load() async {
    try {
      final count = await _repo.unreadCount();
      if (!_disposed) {
        onCount(count);
      }
    } on ApiException {
      return;
    }
  }

  /// Stops polling.
  void dispose() {
    _disposed = true;
    _timer?.cancel();
    _timer = null;
  }
}

/// The session's badge controller; polls only while signed in. Watch it
/// from a widget that lives as long as the shell
/// (`ref.watch(notificationsShellSyncProvider)`); S22 calls
/// `refresh()` after marking items read.
final notificationsShellSyncProvider = Provider<NotificationsBadgeController>((
  ref,
) {
  ref.watch(sessionGenerationProvider);
  final signedIn = ref.watch(
    sessionControllerProvider.select((s) => s is SessionSignedIn),
  );
  final controller = NotificationsBadgeController(
    repository: ref.watch(notificationsRepositoryProvider),
    onCount: (count) =>
        ref.read(notificationsUnreadCountProvider.notifier).set(count),
  );
  final lifecycle = AppLifecycleListener(
    onStateChange: (state) =>
        controller.setForeground(state == AppLifecycleState.resumed),
  );
  ref.onDispose(() {
    lifecycle.dispose();
    controller.dispose();
  });
  if (signedIn) {
    controller.start();
  }
  return controller;
});
