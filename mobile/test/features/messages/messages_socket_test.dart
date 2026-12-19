import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/features/messages/application/messages_socket_link.dart';
import 'package:circuif/features/messages/data/io_messages_socket.dart';
import 'package:circuif/features/messages/data/messages_socket_protocol.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:flutter_test/flutter_test.dart';

final DateTime _now = DateTime.utc(2026, 4, 12, 7, 30);

/// A socket whose server side the test drives.
final class _Channel implements MessagesSocketChannel {
  final StreamController<MessagesServerFrame> _server =
      StreamController<MessagesServerFrame>();
  final List<MessagesClientFrame> sent = [];
  bool closedByClient = false;
  @override
  int? closeCode;
  @override
  String? closeReason;

  @override
  Stream<MessagesServerFrame> get frames => _server.stream;

  @override
  void send(MessagesClientFrame frame) => sent.add(frame);

  @override
  Future<void> close([int code = MessagesSocketCloseCode.normal]) async {
    closedByClient = true;
    unawaited(_server.close());
  }

  void push(MessagesServerFrame frame) => _server.add(frame);

  void pushError(Object error) => _server.addError(error);

  void serverClose(int? code, [String? reason]) {
    closeCode = code;
    closeReason = reason;
    unawaited(_server.close());
  }
}

final class _Connector implements MessagesSocketConnector {
  final List<_Channel> channels = [];
  Exception? failWith;
  int attempts = 0;

  _Channel get last => channels.last;

  @override
  Future<MessagesSocketChannel> connect() async {
    attempts++;
    final failure = failWith;
    if (failure != null) {
      throw failure;
    }
    final channel = _Channel();
    channels.add(channel);
    return channel;
  }
}

final class _Delegate implements MessagesSocketDelegate {
  String? cursor = 'held-0';
  final List<String> live = [];
  final List<List<SyncItem>> items = [];
  final List<bool> downs = [];
  int resets = 0;
  int unread = -1;

  @override
  Future<String?> helloCursor() async => cursor;

  @override
  void socketLive(String cursor, UnreadTotalsOut unread) {
    live.add(cursor);
    this.unread = unread.messages;
  }

  @override
  void socketItems(List<SyncItem> items, String cursor) {
    this.items.add(items);
    this.cursor = cursor;
  }

  @override
  void socketDown({required bool wasLive}) => downs.add(wasLive);

  @override
  Future<void> socketCursorInvalid() async {
    resets++;
    cursor = null;
  }
}

/// Always the largest value: backoff delays at their upper bound.
final class _MaxRandom implements Random {
  @override
  int nextInt(int max) => max - 1;

  @override
  double nextDouble() => 1;

  @override
  bool nextBool() => true;
}

/// Always the smallest value: backoff delays at their lower bound.
final class _MinRandom implements Random {
  @override
  int nextInt(int max) => 0;

  @override
  double nextDouble() => 0;

  @override
  bool nextBool() => false;
}

ReadyServerFrame _ready({
  String cursor = 'ready-1',
  Duration expiresIn = const Duration(minutes: 15),
}) => ReadyServerFrame(
  cursor: cursor,
  heartbeat: const Duration(seconds: 25),
  maxUnacked: 4,
  tokenExpiresAt: _now.add(expiresIn),
  unread: const UnreadTotalsOut(conversations: 1, messages: 3),
);

const SyncItem _item = SyncReadItem(
  'c1',
  lastReadSeq: 4,
  unreadCount: 0,
  counterpartLastReadSeq: 4,
);

void main() {
  group('protocol frames', () {
    test('server frames parse from the backend JSON', () {
      final ready = MessagesServerFrame.parse(
        jsonEncode({
          'type': 'ready',
          'cursor': 'eyJzIjoi',
          'heartbeat_seconds': 25.0,
          'max_unacked': 4,
          'token_expires_at': '2026-04-12T07:45:00Z',
          'unread': {'conversations': 1, 'messages': 2},
        }),
      );
      expect(ready, isA<ReadyServerFrame>());
      ready as ReadyServerFrame;
      expect(ready.heartbeat, const Duration(seconds: 25));
      expect(ready.maxUnacked, 4);
      expect(ready.tokenExpiresAt, DateTime.utc(2026, 4, 12, 7, 45));
      expect(ready.unread.messages, 2);

      final events = MessagesServerFrame.parse(
        jsonEncode({
          'type': 'events',
          'cursor': 'c2',
          'items': [
            {
              'type': 'read',
              'conversation_id': 'conv',
              'last_read_seq': 3,
              'unread_count': 0,
              'counterpart_last_read_seq': 2,
            },
            {'type': 'conversation', 'conversation_id': 'gone'},
          ],
        }),
      );
      events as EventsServerFrame;
      expect(events.cursor, 'c2');
      expect(events.items.first, isA<SyncReadItem>());
      expect((events.items.last as SyncConversationItem).conversation, isNull);

      final ping = MessagesServerFrame.parse('{"type":"ping","ts":17.5}');
      expect((ping as PingServerFrame).ts, 17.5);
      expect(
        MessagesServerFrame.parse('{"type":"pong"}'),
        isA<PongServerFrame>(),
      );
      final reauthed = MessagesServerFrame.parse(
        '{"type":"reauthed","token_expires_at":"2026-04-12T08:00:00+00:00"}',
      );
      expect(
        (reauthed as ReauthedServerFrame).tokenExpiresAt,
        DateTime.utc(2026, 4, 12, 8),
      );
      expect(
        MessagesServerFrame.parse('{"type":"typing"}'),
        isA<UnknownServerFrame>(),
      );
    });

    test('broken frames are format errors', () {
      expect(
        () => MessagesServerFrame.parse('not json'),
        throwsFormatException,
      );
      expect(
        () => MessagesServerFrame.parse('{"type":"events","items":[]}'),
        throwsFormatException,
      );
    });

    test('client frames carry exactly the protocol fields', () {
      expect(jsonDecode(const HelloClientFrame('tok', null).encode()), {
        'type': 'hello',
        'token': 'tok',
        'cursor': null,
      });
      expect(jsonDecode(const HelloClientFrame('tok', 'c1').encode()), {
        'type': 'hello',
        'token': 'tok',
        'cursor': 'c1',
      });
      expect(jsonDecode(const AckClientFrame('c2').encode()), {
        'type': 'ack',
        'cursor': 'c2',
      });
      expect(jsonDecode(const PongClientFrame(12.25).encode()), {
        'type': 'pong',
        'ts': 12.25,
      });
      expect(jsonDecode(const PongClientFrame('x').encode()), {'type': 'pong'});
      expect(jsonDecode(const ReauthClientFrame('new').encode()), {
        'type': 'reauth',
        'token': 'new',
      });
    });

    test('the socket address follows the API root, without credentials', () {
      expect(
        messagesSocketUri('http://10.0.2.2:8000/api/v1').toString(),
        'ws://10.0.2.2:8000/api/v1/messages/ws',
      );
      expect(
        messagesSocketUri('https://api.example.org/api/v1/').toString(),
        'wss://api.example.org/api/v1/messages/ws',
      );
    });
  });

  group('link', () {
    late _Connector connector;
    late _Delegate delegate;
    late List<String?> tokenRequests;
    late MessagesSocketLink link;
    var issued = 0;

    MessagesSocketLink build() => MessagesSocketLink(
      connector: connector,
      token: ({String? rejected}) async {
        tokenRequests.add(rejected);
        issued++;
        return 'token-$issued';
      },
      delegate: delegate,
      random: _MaxRandom(),
      now: () => _now,
    );

    setUp(() {
      connector = _Connector();
      delegate = _Delegate();
      tokenRequests = [];
      issued = 0;
      link = build();
    });

    tearDown(() => link.dispose());

    /// A widget test on fake time; the link is disposed before the pending
    /// timer check.
    void linkTest(
      String description,
      Future<void> Function(WidgetTester) body,
    ) {
      testWidgets(description, (tester) async {
        await body(tester);
        link.dispose();
      });
    }

    linkTest('hello carries the token and the held cursor; ready goes '
        'live; events are applied, then acknowledged; ping gets pong', (
      tester,
    ) async {
      link.start();
      await tester.pump();
      expect(link.state, MessagesSocketState.connecting);
      final hello = connector.last.sent.single as HelloClientFrame;
      expect(hello.token, 'token-1');
      expect(hello.cursor, 'held-0');

      connector.last.push(_ready());
      await tester.pump();
      expect(link.isLive, isTrue);
      expect(delegate.live, ['ready-1']);
      expect(delegate.unread, 3);

      connector.last.push(
        const EventsServerFrame(items: [_item], cursor: 'ev-1'),
      );
      await tester.pump();
      expect(delegate.items.single.single, same(_item));
      expect(delegate.cursor, 'ev-1');
      expect((connector.last.sent.last as AckClientFrame).cursor, 'ev-1');

      connector.last.push(const PingServerFrame(99.5));
      await tester.pump();
      expect((connector.last.sent.last as PongClientFrame).ts, 99.5);
      link.stop();
      expect(connector.last.closedByClient, isTrue);
      expect(link.state, MessagesSocketState.idle);
    });

    linkTest('a drop after a stable connection reconnects within 1-2 s '
        'from the applied cursor', (tester) async {
      link.start();
      await tester.pump();
      connector.last
        ..push(_ready())
        ..push(const EventsServerFrame(items: [_item], cursor: 'ev-7'));
      await tester.pump();
      await tester.pump(link.stableAfter);
      connector.last.serverClose(MessagesSocketCloseCode.goingAway);
      await tester.pump();
      expect(delegate.downs, [true]);
      expect(link.state, MessagesSocketState.waiting);
      expect(link.failures, 0);
      // Jittered even after a stable connection (here at its upper bound).
      expect(link.pendingRetry, const Duration(seconds: 2));

      await tester.pump(const Duration(seconds: 2));
      expect(connector.attempts, 2);
      expect((connector.last.sent.single as HelloClientFrame).cursor, 'ev-7');
    });

    linkTest('a connection that drops right after ready backs off like a '
        'failed one', (tester) async {
      link.start();
      await tester.pump();
      final delays = <Duration>[];
      for (var i = 0; i < 3; i++) {
        connector.last.push(_ready());
        await tester.pump();
        expect(link.isLive, isTrue);
        connector.last.serverClose(MessagesSocketCloseCode.goingAway);
        await tester.pump();
        expect(link.failures, i + 1);
        delays.add(link.pendingRetry!);
        await tester.pump(link.pendingRetry!);
      }
      expect(delays, const [
        Duration(seconds: 4),
        Duration(seconds: 8),
        Duration(minutes: 2),
      ]);
      expect(delegate.downs, [true, true, true]);

      // A connection that stays live resets the count.
      connector.last.push(_ready());
      await tester.pump();
      await tester.pump(link.stableAfter);
      expect(link.failures, 0);
    });

    linkTest('failed connections back off up to the cap, then retry only '
        'every 2 minutes', (tester) async {
      connector.failWith = const NetworkException();
      link.start();
      await tester.pump();
      expect(link.failures, 1);
      expect(link.pendingRetry, const Duration(seconds: 4));
      expect(delegate.downs, [false]);
      await tester.pump(const Duration(seconds: 4));
      expect(link.failures, 2);
      expect(link.pendingRetry, const Duration(seconds: 8));
      await tester.pump(const Duration(seconds: 8));
      expect(link.failures, 3);
      expect(link.pendingRetry, const Duration(minutes: 2));
      expect(connector.attempts, 3);

      connector.failWith = null;
      await tester.pump(const Duration(minutes: 2));
      expect(connector.attempts, 4);
      connector.last.push(_ready());
      await tester.pump();
      expect(link.isLive, isTrue);
      expect(link.failures, 3, reason: 'not stable yet');
      await tester.pump(link.stableAfter);
      expect(link.failures, 0);
    });

    test('backoff is full jitter between 1 s and 30 s, also for the first '
        'reconnect', () {
      expect(link.backoff(0), const Duration(seconds: 2));
      expect(link.backoff(3), const Duration(seconds: 16));
      expect(link.backoff(10), const Duration(seconds: 30));
      final low = MessagesSocketLink(
        connector: connector,
        token: ({String? rejected}) async => 'token',
        delegate: delegate,
        random: _MinRandom(),
      );
      addTearDown(low.dispose);
      expect(low.backoff(0), const Duration(seconds: 1));
      expect(low.backoff(10), const Duration(seconds: 1));
    });

    linkTest('4401 asks for a refreshed token on the next attempt', (
      tester,
    ) async {
      link.start();
      await tester.pump();
      connector.last.serverClose(
        MessagesSocketCloseCode.unauthorized,
        'token_expired',
      );
      await tester.pump();
      await tester.pump(link.pendingRetry!);
      expect(tokenRequests, [null, 'token-1']);
      expect((connector.last.sent.single as HelloClientFrame).token, 'token-2');
    });

    linkTest('4410 and 4422 start over through the delegate', (tester) async {
      link.start();
      await tester.pump();
      connector.last.serverClose(
        MessagesSocketCloseCode.cursorExpired,
        'sync_cursor_expired',
      );
      await tester.pump();
      expect(delegate.resets, 1);
      await tester.pump(link.pendingRetry!);
      expect((connector.last.sent.single as HelloClientFrame).cursor, isNull);
      connector.last.serverClose(
        MessagesSocketCloseCode.invalidCursor,
        'invalid_cursor',
      );
      await tester.pump();
      expect(delegate.resets, 2);
    });

    linkTest('no ready in time, a silent connection or an unreadable '
        'frame give the socket up', (tester) async {
      link.start();
      await tester.pump();
      await tester.pump(link.readyTimeout);
      expect(connector.channels.first.closedByClient, isTrue);
      expect(link.failures, 1);

      await tester.pump(link.pendingRetry!);
      connector.last.push(_ready());
      await tester.pump();
      expect(link.isLive, isTrue);
      // Two heartbeats and a margin without any frame.
      await tester.pump(const Duration(seconds: 60));
      expect(link.isLive, isFalse);
      expect(delegate.downs.last, isTrue);

      await tester.pump(link.pendingRetry!);
      connector.last.push(_ready());
      await tester.pump();
      connector.last.pushError(const FormatException('bad'));
      await tester.pump();
      expect(link.isLive, isFalse);
      expect(connector.last.closedByClient, isTrue);
    });

    linkTest('reauth sends a fresh token before the old one expires', (
      tester,
    ) async {
      link.start();
      await tester.pump();
      connector.last.push(_ready(expiresIn: const Duration(seconds: 70)));
      await tester.pump();
      await tester.pump(const Duration(seconds: 20));
      final reauth = connector.last.sent.last as ReauthClientFrame;
      expect(reauth.token, 'token-2');
      connector.last.push(
        ReauthedServerFrame(_now.add(const Duration(minutes: 15))),
      );
      await tester.pump();
      expect(link.isLive, isTrue);
    });

    linkTest('stop while connecting closes the late socket', (tester) async {
      link
        ..start()
        ..stop();
      await tester.pump();
      expect(connector.channels, hasLength(lessThanOrEqualTo(1)));
      for (final channel in connector.channels) {
        expect(channel.closedByClient, isTrue);
      }
      expect(link.state, MessagesSocketState.idle);
    });
  });
}
