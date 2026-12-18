/// Frames and transport of the direct-message WebSocket
/// (`/messages/ws`, docs/api.md section 18).
///
/// The socket only delivers: sending, reading and deleting stay REST. Every
/// frame is one JSON text frame. Frame contents (message texts, tokens,
/// cursors) are never logged.
library;

import 'dart:convert';

import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/features/messages/domain/message_models.dart';

/// Close codes of the socket the client reacts to (docs/api.md 18.4).
abstract final class MessagesSocketCloseCode {
  /// Normal close.
  static const int normal = 1000;

  /// The server shuts down.
  static const int goingAway = 1001;

  /// The token is invalid, revoked or expired: refresh it and connect.
  static const int unauthorized = 4401;

  /// A timeout (authentication, idle, acknowledgement, send).
  static const int timeout = 4408;

  /// The cursor is older than the kept log: start over.
  static const int cursorExpired = 4410;

  /// An invalid cursor or acknowledgement.
  static const int invalidCursor = 4422;

  /// Connection limits or frame flood.
  static const int rateLimited = 4429;
}

/// One open socket. [frames] ends when the socket closes; [closeCode] and
/// [closeReason] are then set (both `null` when the connection was lost
/// without a close frame). A frame that cannot be read arrives as a
/// [FormatException] error.
abstract interface class MessagesSocketChannel {
  /// Incoming frames, parsed.
  Stream<MessagesServerFrame> get frames;

  /// Sends a frame (ignored once closed).
  void send(MessagesClientFrame frame);

  /// Closes the socket with [code].
  Future<void> close([int code = MessagesSocketCloseCode.normal]);

  /// The close code of the server, or `null`.
  int? get closeCode;

  /// The close reason text of the server, or `null`.
  String? get closeReason;
}

/// Opens sockets to `/messages/ws` (dart:io in the app, an in-memory
/// server in fake mode and tests).
abstract interface class MessagesSocketConnector {
  /// Opens a new socket; throws when the connection cannot be made.
  Future<MessagesSocketChannel> connect();
}

/// A frame sent by the server.
sealed class MessagesServerFrame {
  const MessagesServerFrame();

  /// Parses one text frame; unknown types become [UnknownServerFrame].
  /// Throws [FormatException] for invalid JSON or fields.
  factory MessagesServerFrame.parse(String text) {
    final decoded = jsonDecode(text);
    final json = asJsonMap(decoded, 'frame');
    switch (json.strOrNull('type')) {
      case 'ready':
        final unread = json.obj('unread');
        return ReadyServerFrame(
          cursor: json.str('cursor'),
          heartbeat: Duration(
            milliseconds: (json.dbl('heartbeat_seconds') * 1000).round(),
          ),
          maxUnacked: json.integer('max_unacked'),
          tokenExpiresAt: json.time('token_expires_at'),
          unread: UnreadTotalsOut.fromJson(unread),
        );
      case 'events':
        return EventsServerFrame(
          items: json.list('items', SyncItem.fromJson),
          cursor: json.str('cursor'),
        );
      case 'ping':
        return PingServerFrame(json['ts']);
      case 'pong':
        return const PongServerFrame();
      case 'reauthed':
        return ReauthedServerFrame(json.time('token_expires_at'));
      default:
        return const UnknownServerFrame();
    }
  }
}

/// `ready`: sent once after a valid `hello`.
final class ReadyServerFrame extends MessagesServerFrame {
  /// Creates the frame.
  const ReadyServerFrame({
    required this.cursor,
    required this.heartbeat,
    required this.maxUnacked,
    required this.tokenExpiresAt,
    required this.unread,
  });

  /// The start cursor (the `hello` cursor or the current end of the log).
  final String cursor;

  /// Time between server `ping`s (`heartbeat_seconds`).
  final Duration heartbeat;

  /// Unacknowledged `events` frames the server keeps in flight.
  final int maxUnacked;

  /// When the access token of the connection expires (send `reauth`
  /// before).
  final DateTime tokenExpiresAt;

  /// Unread totals for the tab badge.
  final UnreadTotalsOut unread;
}

/// `events`: sync items (the same as `GET /messages/sync`) and the cursor
/// after them, to acknowledge once the items are applied.
final class EventsServerFrame extends MessagesServerFrame {
  /// Creates the frame.
  const EventsServerFrame({required this.items, required this.cursor});

  /// Items in order.
  final List<SyncItem> items;

  /// Cursor after the items.
  final String cursor;
}

/// `ping`: answer with `pong`.
final class PingServerFrame extends MessagesServerFrame {
  /// Creates the frame.
  const PingServerFrame(this.ts);

  /// The server's `ts` (echoed in the `pong`).
  final Object? ts;
}

/// `pong`: the answer to a client `ping`.
final class PongServerFrame extends MessagesServerFrame {
  /// Creates the frame.
  const PongServerFrame();
}

/// `reauthed`: the connection now runs on the last `reauth` token.
final class ReauthedServerFrame extends MessagesServerFrame {
  /// Creates the frame.
  const ReauthedServerFrame(this.tokenExpiresAt);

  /// Expiry of the new token.
  final DateTime tokenExpiresAt;
}

/// A frame type this app version does not know (ignored).
final class UnknownServerFrame extends MessagesServerFrame {
  /// Creates the frame.
  const UnknownServerFrame();
}

/// A frame sent by the client; [encode] gives the JSON text with exactly
/// the fields of the protocol.
sealed class MessagesClientFrame {
  const MessagesClientFrame();

  /// The JSON object of the frame.
  Map<String, Object?> toJson();

  /// The text frame.
  String encode() => jsonEncode(toJson());
}

/// `hello`: the first frame; [cursor] `null` starts at the end of the log.
final class HelloClientFrame extends MessagesClientFrame {
  /// Creates the frame.
  const HelloClientFrame(this.token, this.cursor);

  /// The access token (never in the address or a header).
  final String token;

  /// The sync cursor to resume from.
  final String? cursor;

  @override
  Map<String, Object?> toJson() => {
    'type': 'hello',
    'token': token,
    'cursor': cursor,
  };
}

/// `ack`: the items up to [cursor] are applied.
final class AckClientFrame extends MessagesClientFrame {
  /// Creates the frame.
  const AckClientFrame(this.cursor);

  /// A cursor of an `events` frame of this connection.
  final String cursor;

  @override
  Map<String, Object?> toJson() => {'type': 'ack', 'cursor': cursor};
}

/// `pong`: the answer to a server `ping`.
final class PongClientFrame extends MessagesClientFrame {
  /// Creates the frame.
  const PongClientFrame(this.ts);

  /// The `ts` of the `ping` (only numbers are echoed).
  final Object? ts;

  @override
  Map<String, Object?> toJson() => {
    'type': 'pong',
    'ts': ?(ts is num ? ts : null),
  };
}

/// `reauth`: a fresh access token of the same user.
final class ReauthClientFrame extends MessagesClientFrame {
  /// Creates the frame.
  const ReauthClientFrame(this.token);

  /// The new access token.
  final String token;

  @override
  Map<String, Object?> toJson() => {'type': 'reauth', 'token': token};
}
