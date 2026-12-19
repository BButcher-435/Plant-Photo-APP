/// Live message updates: the WebSocket `/messages/ws` while it is up,
/// polling `GET /messages/sync` whenever it is not (API_NOTES_PHASE4.md 6,
/// docs/api.md 17.5 and 18).
library;

import 'dart:async';

import 'package:circuif/app/unread_badges.dart';
import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/features/messages/application/messages_socket_link.dart';
import 'package:circuif/features/messages/data/messages_socket_protocol.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/messages/domain/messages_repository.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// What the sync loop tells the inbox and the open chat.
sealed class MessagesSyncEvent {
  const MessagesSyncEvent();
}

/// New sync items, in server order.
final class MessagesSyncItems extends MessagesSyncEvent {
  /// Creates the event.
  const MessagesSyncItems(this.items);

  /// The items to apply in order.
  final List<SyncItem> items;
}

/// The sync cursor expired (410 `sync_cursor_expired`): drop local message
/// state and load inbox and history again.
final class MessagesSyncReset extends MessagesSyncEvent {
  /// Creates the event.
  const MessagesSyncReset();
}

/// Follows the sync log while a messages screen (or the shell) holds it
/// and the app is in the foreground; nothing in the background.
///
/// With a [socket] connector, a [MessagesSocketLink] keeps the WebSocket
/// open and its `events` go through the same path as polled pages
/// ([events]); whenever the socket is not live, `GET /messages/sync` is
/// polled every [fastInterval] while a chat is open and every
/// [slowInterval] otherwise. Both channels share one cursor: the socket
/// starts (`hello`) from the last applied cursor and polling resumes from
/// the last acknowledged one. Items can arrive twice around a switch; the
/// inbox and the chat apply them by id.
///
/// The cursor is opaque and kept in memory only. It is taken before the
/// first REST load: from the inbox page (`sync_cursor`, see [adoptCursor])
/// or from `GET /messages/sync` without a cursor ([ensureCursor]).
final class MessagesSyncController {
  /// Creates the controller. [onUnread] receives the unread message total
  /// for the tab badge. [socket] and [socketToken] enable the WebSocket;
  /// [link] replaces the link built from them (tests).
  MessagesSyncController({
    required MessagesRepository repository,
    required this.onUnread,
    MessagesSocketConnector? socket,
    SocketTokenSource? socketToken,
    MessagesSocketLink Function(MessagesSocketDelegate delegate)? link,
    this.fastInterval = const Duration(seconds: 5),
    this.slowInterval = const Duration(seconds: 30),
  }) : _repo = repository {
    final delegate = _SyncSocketDelegate(this);
    if (link != null) {
      _link = link(delegate);
    } else if (socket != null && socketToken != null) {
      _link = MessagesSocketLink(
        connector: socket,
        token: socketToken,
        delegate: delegate,
      );
    }
  }

  final MessagesRepository _repo;

  /// Receives the unread message total (tab badge).
  final void Function(int messages) onUnread;

  /// Poll interval while a chat is open.
  final Duration fastInterval;

  /// Poll interval otherwise.
  final Duration slowInterval;

  final StreamController<MessagesSyncEvent> _events =
      StreamController<MessagesSyncEvent>.broadcast(sync: true);
  final Map<Object, bool> _holders = {};
  String? _cursor;
  Timer? _timer;
  Duration? _timerPeriod;
  bool _foreground = true;
  Future<void>? _running;
  bool _disposed = false;
  MessagesSocketLink? _link;

  /// The last poll failure, cleared by a successful poll.
  Object? lastError;

  /// Sync events for the inbox and the chat.
  Stream<MessagesSyncEvent> get events => _events.stream;

  /// Whether a cursor is held.
  bool get hasCursor => _cursor != null;

  /// The current poll interval, or `null` when not polling.
  Duration? get currentInterval => _timerPeriod;

  /// The WebSocket state ([MessagesSocketState.idle] without a socket).
  MessagesSocketState get socketState =>
      _link?.state ?? MessagesSocketState.idle;

  /// Whether the WebSocket delivers events (polling is paused then).
  bool get socketLive => _link?.isLive ?? false;

  /// Uses [cursor] (the inbox page's `sync_cursor`) unless one is held.
  void adoptCursor(String cursor) {
    _cursor ??= cursor;
  }

  /// Takes the current cursor when none is held.
  Future<void> ensureCursor() async {
    if (_cursor != null) {
      return;
    }
    final page = await _repo.sync();
    _cursor ??= page.cursor;
  }

  /// Registers [owner] as a visible messages screen; [fast] for a chat.
  void hold(Object owner, {required bool fast}) {
    _holders[owner] = fast;
    _reschedule();
    unawaited(refreshUnread());
  }

  /// Unregisters [owner].
  void release(Object owner) {
    _holders.remove(owner);
    _reschedule();
  }

  /// Foreground (resumed) or background; polls at once on resume.
  void setForeground(bool foreground) {
    if (_foreground == foreground) {
      return;
    }
    _foreground = foreground;
    _reschedule();
    if (foreground && _holders.isNotEmpty) {
      unawaited(pollNow());
    }
  }

  void _reschedule() {
    if (_disposed) {
      return;
    }
    final active = _foreground && _holders.isNotEmpty;
    if (active) {
      _link?.start();
    } else {
      _link?.stop();
    }
    final Duration? period = (!active || socketLive)
        ? null
        : (_holders.values.any((fast) => fast) ? fastInterval : slowInterval);
    if (period == _timerPeriod && (_timer != null) == (period != null)) {
      return;
    }
    _timer?.cancel();
    _timer = null;
    _timerPeriod = period;
    if (period != null) {
      _timer = Timer.periodic(period, (_) => unawaited(pollNow()));
    }
  }

  /// Refreshes the tab badge from `GET /messages/unread-count`.
  Future<void> refreshUnread() async {
    try {
      final totals = await _repo.unreadCount();
      if (!_disposed) {
        onUnread(totals.messages);
      }
    } on ApiException catch (e) {
      lastError = e;
    }
  }

  /// Polls once (follows `has_more`); concurrent calls share one run.
  Future<void> pollNow() => _running ??= _poll().whenComplete(() {
    _running = null;
  });

  Future<void> _poll() async {
    try {
      if (_cursor == null) {
        await ensureCursor();
        lastError = null;
        return;
      }
      var changed = false;
      while (!_disposed) {
        final page = await _repo.sync(cursor: _cursor);
        _cursor = page.cursor;
        if (page.items.isNotEmpty) {
          changed = true;
          _deliver(page.items);
        }
        if (!page.hasMore) {
          break;
        }
      }
      lastError = null;
      if (changed) {
        await refreshUnread();
      }
    } on ProblemException catch (e) {
      lastError = e;
      if (e.status == 410 || e.code == 'sync_cursor_expired') {
        _cursor = null;
        if (!_disposed) {
          _events.add(const MessagesSyncReset());
        }
      }
    } on ApiException catch (e) {
      lastError = e;
    }
  }

  /// The one path of polled pages and socket `events` to the inbox and the
  /// chat.
  void _deliver(List<SyncItem> items) {
    if (!_disposed) {
      _events.add(MessagesSyncItems(items));
    }
  }

  /// Stops polling and the socket and closes the event stream.
  void dispose() {
    _link?.dispose();
    _disposed = true;
    _timer?.cancel();
    _timer = null;
    _timerPeriod = null;
    unawaited(_events.close());
  }
}

/// The socket side of [MessagesSyncController].
final class _SyncSocketDelegate implements MessagesSocketDelegate {
  _SyncSocketDelegate(this._sync);

  final MessagesSyncController _sync;

  @override
  Future<String?> helloCursor() async {
    final running = _sync._running;
    if (running != null) {
      await running;
    }
    if (_sync._cursor == null) {
      await _sync.ensureCursor();
    }
    return _sync._cursor;
  }

  @override
  void socketLive(String cursor, UnreadTotalsOut unread) {
    _sync
      .._cursor = cursor
      ..lastError = null
      .._reschedule();
    if (!_sync._disposed) {
      _sync.onUnread(unread.messages);
    }
  }

  @override
  void socketItems(List<SyncItem> items, String cursor) {
    _sync._cursor = cursor;
    if (items.isNotEmpty) {
      _sync._deliver(items);
      unawaited(_sync.refreshUnread());
    }
  }

  @override
  void socketDown({required bool wasLive}) {
    _sync._reschedule();
    if (wasLive && _sync._foreground && _sync._holders.isNotEmpty) {
      unawaited(_sync.pollNow());
    }
  }

  @override
  Future<void> socketCursorInvalid() async {
    _sync._cursor = null;
    try {
      await _sync.ensureCursor();
    } on ApiException catch (e) {
      _sync.lastError = e;
    }
    if (!_sync._disposed) {
      _sync._events.add(const MessagesSyncReset());
    }
  }
}

/// A [SocketTokenSource] on the session: a valid token, or a refreshed one
/// when the socket refused [rejected] (the gate refreshes once on a 401;
/// a session that cannot be refreshed ends as for any other call).
SocketTokenSource socketTokenSource(AccessTokenGate gate) =>
    ({String? rejected}) => gate.authorized((token) async {
      if (rejected != null && token == rejected) {
        throw const ProblemException(status: 401, code: 'invalid_token');
      }
      return token;
    });

/// The session's sync controller (rebuilt at every sign-in and sign-out).
final messagesSyncProvider = Provider<MessagesSyncController>((ref) {
  ref.watch(sessionGenerationProvider);
  final controller = MessagesSyncController(
    repository: ref.watch(messagesRepositoryProvider),
    onUnread: (count) =>
        ref.read(messagesUnreadCountProvider.notifier).set(count),
    socket: ref.watch(messagesSocketConnectorProvider),
    socketToken: socketTokenSource(ref.read(accessTokenGateProvider)),
  );
  final lifecycle = AppLifecycleListener(
    onStateChange: (state) =>
        controller.setForeground(state == AppLifecycleState.resumed),
  );
  ref.onDispose(() {
    lifecycle.dispose();
    controller.dispose();
  });
  return controller;
});

/// Keeps the unread badge current from the shell (the socket, or 30 s
/// polling while it is down; only while the app is in the foreground). Watch it once from a widget that lives as
/// long as the shell: `ref.watch(messagesShellSyncProvider)`.
final messagesShellSyncProvider = Provider<void>((ref) {
  final controller = ref.watch(messagesSyncProvider);
  final owner = Object();
  controller.hold(owner, fast: false);
  ref.onDispose(() => controller.release(owner));
});
