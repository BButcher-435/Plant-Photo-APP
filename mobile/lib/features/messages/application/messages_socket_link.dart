/// The live connection to the direct-message WebSocket (docs/api.md 18):
/// handshake, acknowledgements, heartbeat, token renewal and reconnects.
library;

import 'dart:async';
import 'dart:math';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/logging/app_logger.dart';
import 'package:circuif/features/messages/data/messages_socket_protocol.dart';
import 'package:circuif/features/messages/domain/message_models.dart';

/// Returns a valid access token. [rejected] is the token the socket just
/// refused (4401): the source must then return a different, refreshed one.
typedef SocketTokenSource = Future<String> Function({String? rejected});

/// What the link reports to the sync controller.
abstract interface class MessagesSocketDelegate {
  /// The cursor for `hello` (taken first when none is held).
  Future<String?> helloCursor();

  /// `ready` arrived: the socket delivers from [cursor] on.
  void socketLive(String cursor, UnreadTotalsOut unread);

  /// An `events` frame: apply [items] like a sync page, then hold [cursor].
  /// The link acknowledges [cursor] right after this returns.
  void socketItems(List<SyncItem> items, String cursor);

  /// The socket is not delivering (any more); [wasLive] when it was.
  void socketDown({required bool wasLive});

  /// The cursor was refused (4410 expired, 4422 invalid): drop local state
  /// and start over.
  Future<void> socketCursorInvalid();
}

/// The state of a [MessagesSocketLink].
enum MessagesSocketState {
  /// Not wanted (background, no screen, signed out).
  idle,

  /// Connecting and waiting for `ready`.
  connecting,

  /// Delivering events.
  live,

  /// Waiting for the next attempt after a close or failure.
  waiting,
}

/// One socket at a time while [start]ed: connects, sends `hello` with the
/// sync cursor and the access token (never in the address), applies
/// `events` through the delegate and acknowledges them, answers `ping`,
/// sends `reauth` before the token expires and reconnects after a close.
///
/// Reconnects follow the client contract of docs/api.md 18.4: full-jitter
/// exponential backoff between 1 s and [maxBackoff] (jittered from the
/// first reconnect on, so clients dropped together by a server restart
/// spread out); on 4401 a refreshed token; on 4410/4422 a fresh start;
/// after [failuresBeforeFallback] failed connections only every
/// [fallbackRetry] (the sync controller polls whenever the socket is not
/// live). A connection counts as failed unless it stayed live for
/// [stableAfter]: one that drops right after `ready` again and again backs
/// off like one that never got there.
final class MessagesSocketLink {
  /// Creates a link.
  MessagesSocketLink({
    required this._connector,
    required SocketTokenSource token,
    required this._delegate,
    Random? random,
    DateTime Function()? now,
    this.readyTimeout = const Duration(seconds: 10),
    this.maxBackoff = const Duration(seconds: 30),
    this.fallbackRetry = const Duration(minutes: 2),
    this.failuresBeforeFallback = 3,
    this.reauthLead = const Duration(seconds: 50),
    this.reauthRetry = const Duration(seconds: 15),
    this.stableAfter = const Duration(seconds: 30),
  }) : _tokenSource = token,
       _random = random ?? Random(),
       _now = now ?? DateTime.now;

  final MessagesSocketConnector _connector;
  final SocketTokenSource _tokenSource;
  final MessagesSocketDelegate _delegate;
  final Random _random;
  final DateTime Function() _now;

  /// Time allowed from opening the socket to `ready`.
  final Duration readyTimeout;

  /// Upper bound of the reconnect backoff.
  final Duration maxBackoff;

  /// Retry interval after [failuresBeforeFallback] failed connections.
  final Duration fallbackRetry;

  /// Failed connections before only [fallbackRetry] is used.
  final int failuresBeforeFallback;

  /// How long before the token expires `reauth` is sent.
  final Duration reauthLead;

  /// Next `reauth` try when the session had no fresh token yet.
  final Duration reauthRetry;

  /// How long a connection stays live before the failure count resets.
  final Duration stableAfter;

  MessagesSocketState _state = MessagesSocketState.idle;
  bool _wanted = false;
  bool _disposed = false;
  int _attempt = 0;
  int _failures = 0;
  MessagesSocketChannel? _channel;
  StreamSubscription<MessagesServerFrame>? _subscription;
  String? _token;
  String? _rejectedToken;
  Duration _heartbeat = const Duration(seconds: 25);
  Timer? _readyTimer;
  Timer? _watchdog;
  Timer? _reauthTimer;
  Timer? _retryTimer;
  Timer? _stableTimer;
  bool _stable = false;
  Duration? _retryDelay;

  /// The current state.
  MessagesSocketState get state => _state;

  /// Whether events are being delivered.
  bool get isLive => _state == MessagesSocketState.live;

  /// Consecutive connections that failed: they did not reach `ready`, or
  /// closed before staying live for [stableAfter].
  int get failures => _failures;

  /// The delay of the scheduled reconnect, or `null`.
  Duration? get pendingRetry => _retryDelay;

  /// Wants a socket: connects now unless one is open or being opened.
  void start() {
    if (_disposed || _wanted) {
      return;
    }
    _wanted = true;
    if (_state == MessagesSocketState.idle) {
      unawaited(_connect());
    }
  }

  /// Wants no socket: closes it and stops reconnecting.
  void stop() {
    if (!_wanted) {
      return;
    }
    _wanted = false;
    _attempt++;
    _cancelRetry();
    _teardown(close: true);
    _state = MessagesSocketState.idle;
  }

  /// Stops for good.
  void dispose() {
    stop();
    _disposed = true;
  }

  Future<void> _connect() async {
    final attempt = ++_attempt;
    _cancelRetry();
    _state = MessagesSocketState.connecting;
    final MessagesSocketChannel channel;
    final String token;
    final String? cursor;
    try {
      cursor = await _delegate.helloCursor();
      if (attempt != _attempt) {
        return;
      }
      token = await _tokenSource(rejected: _rejectedToken);
      if (attempt != _attempt) {
        return;
      }
      channel = await _connector.connect();
    } on SessionExpiredException {
      if (attempt == _attempt) {
        _wanted = false;
        _state = MessagesSocketState.idle;
      }
      return;
    } on Exception catch (e) {
      if (attempt == _attempt) {
        AppLogger.warn('messages socket connect failed', e);
        _ended(attempt, null);
      }
      return;
    }
    if (attempt != _attempt) {
      unawaited(channel.close());
      return;
    }
    _channel = channel;
    _token = token;
    _subscription = channel.frames.listen(
      (frame) => _onFrame(attempt, frame),
      onError: (Object error) {
        AppLogger.warn('messages socket frame unreadable', error);
        _abort(attempt);
      },
      onDone: () => _ended(attempt, channel.closeCode),
    );
    _readyTimer = Timer(readyTimeout, () => _abort(attempt));
    channel.send(HelloClientFrame(token, cursor));
  }

  void _onFrame(int attempt, MessagesServerFrame frame) {
    if (attempt != _attempt) {
      return;
    }
    if (_state == MessagesSocketState.live) {
      _armWatchdog(attempt);
    }
    switch (frame) {
      case ReadyServerFrame():
        if (_state != MessagesSocketState.connecting) {
          return;
        }
        _readyTimer?.cancel();
        _readyTimer = null;
        _state = MessagesSocketState.live;
        _rejectedToken = null;
        _stable = false;
        _stableTimer?.cancel();
        _stableTimer = Timer(stableAfter, () {
          if (attempt == _attempt && _state == MessagesSocketState.live) {
            _stable = true;
            _failures = 0;
          }
        });
        _heartbeat = frame.heartbeat;
        _armWatchdog(attempt);
        _scheduleReauth(attempt, frame.tokenExpiresAt);
        _delegate.socketLive(frame.cursor, frame.unread);
      case EventsServerFrame():
        if (_state != MessagesSocketState.live) {
          return;
        }
        _delegate.socketItems(frame.items, frame.cursor);
        if (attempt == _attempt) {
          _channel?.send(AckClientFrame(frame.cursor));
        }
      case PingServerFrame(:final ts):
        _channel?.send(PongClientFrame(ts));
      case ReauthedServerFrame():
        _scheduleReauth(attempt, frame.tokenExpiresAt);
      case PongServerFrame() || UnknownServerFrame():
        // Answers to client pings and unknown frame types change nothing.
        return;
    }
  }

  /// No frame for two heartbeats and a margin: the connection is dead.
  void _armWatchdog(int attempt) {
    _watchdog?.cancel();
    _watchdog = Timer(
      _heartbeat * 2 + const Duration(seconds: 10),
      () => _abort(attempt),
    );
  }

  void _scheduleReauth(int attempt, DateTime expiresAt) {
    _reauthTimer?.cancel();
    var wait = expiresAt.difference(_now()) - reauthLead;
    if (wait < const Duration(seconds: 1)) {
      wait = const Duration(seconds: 1);
    }
    _reauthTimer = Timer(wait, () => unawaited(_reauth(attempt, expiresAt)));
  }

  Future<void> _reauth(int attempt, DateTime expiresAt) async {
    String? fresh;
    try {
      fresh = await _tokenSource();
    } on SessionExpiredException {
      return;
    } on ApiException catch (e) {
      AppLogger.warn('messages socket token renewal failed', e);
    }
    if (attempt != _attempt || _state != MessagesSocketState.live) {
      return;
    }
    if (fresh == null || fresh == _token) {
      // No new token yet. Try again while the current one is valid; once it
      // expires the server closes with 4401 and the link reconnects with a
      // refreshed token.
      if (expiresAt.isAfter(_now())) {
        _reauthTimer = Timer(
          reauthRetry,
          () => unawaited(_reauth(attempt, expiresAt)),
        );
      }
      return;
    }
    _token = fresh;
    _channel?.send(ReauthClientFrame(fresh));
  }

  /// Gives up the connection of [attempt] locally (no `ready` in time, a
  /// dead connection, an unreadable frame).
  void _abort(int attempt) {
    if (attempt != _attempt) {
      return;
    }
    _ended(attempt, null, close: true);
  }

  void _ended(int attempt, int? code, {bool close = false}) {
    if (attempt != _attempt) {
      return;
    }
    _attempt++;
    final wasLive = _state == MessagesSocketState.live;
    final wasStable = wasLive && _stable;
    final token = _token;
    _teardown(close: close);
    if (!_wanted) {
      _state = MessagesSocketState.idle;
      return;
    }
    if (!wasStable) {
      _failures++;
    }
    var restart = false;
    switch (code) {
      case MessagesSocketCloseCode.unauthorized:
        _rejectedToken = token;
      case MessagesSocketCloseCode.cursorExpired ||
          MessagesSocketCloseCode.invalidCursor:
        restart = true;
    }
    _state = MessagesSocketState.waiting;
    _delegate.socketDown(wasLive: wasLive);
    if (restart) {
      unawaited(_delegate.socketCursorInvalid());
    }
    _scheduleRetry();
  }

  void _scheduleRetry() {
    if (!_wanted || _disposed) {
      _state = MessagesSocketState.idle;
      return;
    }
    final delay = _failures >= failuresBeforeFallback
        ? fallbackRetry
        : backoff(_failures);
    _retryDelay = delay;
    _retryTimer = Timer(delay, () {
      _retryTimer = null;
      _retryDelay = null;
      if (_wanted && _state == MessagesSocketState.waiting) {
        unawaited(_connect());
      }
    });
  }

  /// Full-jitter exponential backoff: uniformly 1 s up to
  /// `min(maxBackoff, 2^(failures + 1) s)`; the first reconnect after a
  /// stable connection waits 1-2 s.
  Duration backoff(int failures) {
    const floor = 1000;
    final cap = min(maxBackoff.inMilliseconds, floor << min(failures + 1, 16));
    return Duration(milliseconds: floor + _random.nextInt(cap - floor + 1));
  }

  void _cancelRetry() {
    _retryTimer?.cancel();
    _retryTimer = null;
    _retryDelay = null;
  }

  void _teardown({required bool close}) {
    _readyTimer?.cancel();
    _readyTimer = null;
    _stableTimer?.cancel();
    _stableTimer = null;
    _stable = false;
    _watchdog?.cancel();
    _watchdog = null;
    _reauthTimer?.cancel();
    _reauthTimer = null;
    unawaited(_subscription?.cancel());
    _subscription = null;
    final channel = _channel;
    _channel = null;
    _token = null;
    if (close && channel != null) {
      unawaited(channel.close());
    }
  }
}
