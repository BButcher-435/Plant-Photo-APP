/// The fake `/messages/ws` server: an in-memory socket fed by the sync log
/// of [FakeMessagesWorld] (fake mode and tests).
library;

import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/fake_api/messages/fake_messages_world.dart';
import 'package:circuif/features/messages/data/messages_socket_protocol.dart';
import 'package:circuif/features/messages/domain/message_models.dart';

/// Opens [FakeMessagesSocketChannel]s on [world].
///
/// A connection costs one fake call (`messages.socket`): latency, offline
/// simulation and `FakeBackend.failNext('messages.socket', ...)` apply.
final class FakeMessagesSocketConnector implements MessagesSocketConnector {
  /// Creates the connector.
  FakeMessagesSocketConnector(
    this.world, {
    this.heartbeat = const Duration(seconds: 25),
    this.tick = const Duration(seconds: 1),
  });

  /// Operation id of a connection attempt on the fake backend.
  static const String operationId = 'messages.socket';

  /// The messages world.
  final FakeMessagesWorld world;

  /// Interval of server `ping`s (`heartbeat_seconds`).
  final Duration heartbeat;

  /// How often the server runs due fake replies and checks the backend's
  /// offline switch while a socket is open.
  final Duration tick;

  /// Every channel opened so far (tests inspect and close them).
  final List<FakeMessagesSocketChannel> channels = [];

  @override
  Future<MessagesSocketChannel> connect() async {
    await world.backend.call(operationId);
    final channel = FakeMessagesSocketChannel._(this);
    channels.add(channel);
    return channel;
  }
}

/// One fake socket: the server side of docs/api.md 18 on the fake world.
///
/// Follows the protocol: `hello` first (4401 for a bad token, 4410/4422
/// for a bad cursor), `ready` with the unread totals, `events` after the
/// cursor with at most four unacknowledged frames, `ping` every heartbeat
/// (with a token check: 4401 when it is no longer valid), `pong`, `reauth`
/// for a token of the same user, and 4400 for anything else.
final class FakeMessagesSocketChannel implements MessagesSocketChannel {
  FakeMessagesSocketChannel._(this._connector);

  static const int _maxUnacked = 4;

  final FakeMessagesSocketConnector _connector;
  final StreamController<MessagesServerFrame> _frames =
      StreamController<MessagesServerFrame>();
  final List<String> _unacked = [];
  String? _userId;
  String? _token;
  String? _sentCursor;
  Timer? _ticker;
  Timer? _pinger;
  bool _closed = false;
  bool _flushScheduled = false;
  int? _closeCode;
  String? _closeReason;

  /// Client frames received, in order (tests).
  final List<MessagesClientFrame> received = [];

  /// `events` frames sent (tests).
  int eventsSent = 0;

  FakeMessagesWorld get _world => _connector.world;

  /// Whether the socket is closed.
  bool get isClosed => _closed;

  @override
  Stream<MessagesServerFrame> get frames => _frames.stream;

  @override
  int? get closeCode => _closeCode;

  @override
  String? get closeReason => _closeReason;

  @override
  void send(MessagesClientFrame frame) {
    if (_closed) {
      return;
    }
    received.add(frame);
    scheduleMicrotask(() => _handle(frame));
  }

  @override
  Future<void> close([int code = MessagesSocketCloseCode.normal]) async {
    _finish(code, 'normal');
  }

  /// Closes from the server side with [code] and [reason].
  void serverClose(int code, String reason) => _finish(code, reason);

  /// Drops the connection without a close frame.
  void drop() => _finish(null, null);

  /// Sends the log again from [cursor], as the server does when the client
  /// resumes from an older acknowledged cursor (at-least-once delivery).
  void redeliverFrom(String cursor) {
    _sentCursor = cursor;
    _unacked.clear();
    _scheduleFlush();
  }

  void _handle(MessagesClientFrame frame) {
    if (_closed) {
      return;
    }
    if (_userId == null) {
      if (frame is HelloClientFrame) {
        _hello(frame);
      } else {
        _finish(4400, 'unexpected_frame');
      }
      return;
    }
    switch (frame) {
      case HelloClientFrame():
        _finish(4400, 'unexpected_frame');
      case AckClientFrame(:final cursor):
        final index = _unacked.indexOf(cursor);
        if (index < 0) {
          _finish(MessagesSocketCloseCode.invalidCursor, 'invalid_ack');
          return;
        }
        _unacked.removeRange(0, index + 1);
        _scheduleFlush();
      case PongClientFrame():
        return;
      case ReauthClientFrame(:final token):
        final user = _authenticate(token);
        if (user == null) {
          return;
        }
        if (user != _userId) {
          _finish(MessagesSocketCloseCode.unauthorized, 'reauth_user_mismatch');
          return;
        }
        _token = token;
        _frames.add(ReauthedServerFrame(_expiry()));
    }
  }

  void _hello(HelloClientFrame hello) {
    final userId = _authenticate(hello.token);
    if (userId == null) {
      return;
    }
    final String start;
    try {
      start = hello.cursor == null
          ? _world.sync(userId).cursor
          : _validCursor(userId, hello.cursor!);
    } on ProblemException catch (e) {
      _finish(
        e.status == 410
            ? MessagesSocketCloseCode.cursorExpired
            : MessagesSocketCloseCode.invalidCursor,
        e.code,
      );
      return;
    }
    _userId = userId;
    _token = hello.token;
    _sentCursor = start;
    _frames.add(
      ReadyServerFrame(
        cursor: start,
        heartbeat: _connector.heartbeat,
        maxUnacked: _maxUnacked,
        tokenExpiresAt: _expiry(),
        unread: _world.unreadTotals(userId),
      ),
    );
    _world.addLogListener(_scheduleFlush);
    _ticker = Timer.periodic(_connector.tick, (_) => _onTick());
    _pinger = Timer.periodic(_connector.heartbeat, (_) => _onHeartbeat());
    _scheduleFlush();
  }

  String _validCursor(String userId, String cursor) {
    _world.sync(userId, cursor: cursor, limit: 1);
    return cursor;
  }

  /// The user of [token], or `null` after closing with 4401.
  String? _authenticate(String token) {
    try {
      return _world.backend.userForToken(token).id;
    } on ProblemException catch (e) {
      _finish(MessagesSocketCloseCode.unauthorized, e.code);
      return null;
    }
  }

  DateTime _expiry() =>
      DateTime.now().toUtc().add(_world.backend.accessTokenLifetime);

  void _onTick() {
    if (_closed) {
      return;
    }
    if (_world.backend.offline) {
      drop();
      return;
    }
    _world.runDue();
  }

  void _onHeartbeat() {
    final token = _token;
    if (_closed || token == null || _authenticate(token) == null) {
      return;
    }
    _frames.add(PingServerFrame(DateTime.now().millisecondsSinceEpoch / 1000));
  }

  void _scheduleFlush() {
    if (_flushScheduled || _closed) {
      return;
    }
    _flushScheduled = true;
    scheduleMicrotask(() {
      _flushScheduled = false;
      _flush();
    });
  }

  void _flush() {
    final userId = _userId;
    while (!_closed && userId != null && _unacked.length < _maxUnacked) {
      final SyncPage page;
      try {
        page = _world.sync(userId, cursor: _sentCursor);
      } on ProblemException catch (e) {
        _finish(
          e.status == 410
              ? MessagesSocketCloseCode.cursorExpired
              : MessagesSocketCloseCode.invalidCursor,
          e.code,
        );
        return;
      }
      _sentCursor = page.cursor;
      if (page.items.isEmpty) {
        return;
      }
      _unacked.add(page.cursor);
      eventsSent++;
      _frames.add(EventsServerFrame(items: page.items, cursor: page.cursor));
      if (!page.hasMore) {
        return;
      }
    }
  }

  void _finish(int? code, String? reason) {
    if (_closed) {
      return;
    }
    _closed = true;
    _closeCode = code;
    _closeReason = reason;
    _ticker?.cancel();
    _pinger?.cancel();
    _world.removeLogListener(_scheduleFlush);
    unawaited(_frames.close());
  }
}
