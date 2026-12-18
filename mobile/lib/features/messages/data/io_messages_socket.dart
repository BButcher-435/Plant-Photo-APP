/// [MessagesSocketConnector] on `dart:io` WebSockets (Android and desktop).
library;

import 'dart:async';
import 'dart:io';

import 'package:circuif/core/logging/app_logger.dart';
import 'package:circuif/features/messages/data/messages_operations.dart';
import 'package:circuif/features/messages/data/messages_socket_protocol.dart';

/// The socket address for the API root [apiRoot] (`{base}/api/v1`):
/// `http` becomes `ws`, `https` becomes `wss`, plus
/// [MessagesOperations.socketPath]. No credentials in the address: the
/// token goes in the first frame.
Uri messagesSocketUri(String apiRoot) {
  final root = Uri.parse(apiRoot);
  final scheme = root.scheme == 'https' ? 'wss' : 'ws';
  final path = root.path.endsWith('/')
      ? root.path.substring(0, root.path.length - 1)
      : root.path;
  return root.replace(
    scheme: scheme,
    path: '$path${MessagesOperations.socketPath}',
  );
}

/// Opens `dart:io` WebSockets to [uri].
final class IoMessagesSocketConnector implements MessagesSocketConnector {
  /// Creates the connector.
  IoMessagesSocketConnector(
    this.uri, {
    this.connectTimeout = const Duration(seconds: 10),
  });

  /// The `ws://` or `wss://` address of `/messages/ws`.
  final Uri uri;

  /// Limit for the TCP connection and the upgrade.
  final Duration connectTimeout;

  @override
  Future<MessagesSocketChannel> connect() async {
    return _IoChannel(
      await WebSocket.connect(uri.toString()).timeout(connectTimeout),
    );
  }
}

final class _IoChannel implements MessagesSocketChannel {
  _IoChannel(this._socket) {
    _socket.listen(
      (data) {
        if (data is! String) {
          return;
        }
        try {
          _frames.add(MessagesServerFrame.parse(data));
        } on FormatException catch (e) {
          _frames.addError(e);
        }
      },
      onError: (Object _) => _finish(),
      onDone: _finish,
      cancelOnError: true,
    );
  }

  final WebSocket _socket;
  final StreamController<MessagesServerFrame> _frames =
      StreamController<MessagesServerFrame>();
  bool _closed = false;

  /// Ends [frames]. Not awaited: a paused listener would hold the close.
  void _finish() {
    if (!_frames.isClosed) {
      unawaited(_frames.close());
    }
  }

  @override
  Stream<MessagesServerFrame> get frames => _frames.stream;

  @override
  void send(MessagesClientFrame frame) {
    if (_closed || _socket.readyState != WebSocket.open) {
      return;
    }
    _socket.add(frame.encode());
  }

  @override
  Future<void> close([int code = MessagesSocketCloseCode.normal]) async {
    if (_closed) {
      return;
    }
    _closed = true;
    try {
      await _socket.close(code).timeout(const Duration(seconds: 2));
    } on Exception catch (e) {
      // No close handshake (timeout or a socket that is already gone): the
      // channel ends below either way.
      AppLogger.warn('messages socket close without handshake', e);
    }
    _finish();
  }

  @override
  int? get closeCode => _socket.closeCode;

  @override
  String? get closeReason => _socket.closeReason;
}
