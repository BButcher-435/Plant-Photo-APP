import 'package:circuif/app/unread_badges.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/messages/fake_messages_overrides.dart';
import 'package:circuif/fake_api/messages/fake_messages_socket.dart';
import 'package:circuif/fake_api/messages/fake_messages_world.dart';
import 'package:circuif/features/messages/application/chat_controller.dart';
import 'package:circuif/features/messages/application/messages_socket_link.dart';
import 'package:circuif/features/messages/application/messages_sync.dart';
import 'package:circuif/features/messages/data/messages_socket_protocol.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import 'messages_test_support.dart';

Future<void> _settle() async {
  for (var i = 0; i < 30; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late ProviderContainer container;
  late FakeBackend backend;
  late FakeMessagesWorld world;
  late FakeMessagesSocketConnector socket;
  late String demoId;

  setUp(() async {
    backend = newTestBackend();
    container = ProviderContainer(
      overrides: [
        ...coreFakeOverrides(backend),
        ...messagesFakeOverrides(
          socket: (w) => socket = FakeMessagesSocketConnector(w),
        ),
      ],
    );
    addTearDown(container.dispose);
    await container
        .read(sessionControllerProvider.notifier)
        .signIn('demo@example.com', testPassword);
    world = container.read(fakeMessagesWorldProvider);
    demoId = backend.userIdsByKey['demo']!;
  });

  MessagesSyncController sync() => container.read(messagesSyncProvider);

  test('the shell holder opens the socket; polling pauses while it is live, '
      'the badge comes from ready', () async {
    final owner = Object();
    sync().hold(owner, fast: false);
    await _settle();
    expect(sync().socketLive, isTrue);
    expect(sync().currentInterval, isNull);
    final hello = socket.channels.single.received.first as HelloClientFrame;
    expect(hello.cursor, isNotNull, reason: 'a cursor is taken first');
    expect(
      container.read(messagesUnreadCountProvider),
      world.unreadTotals(demoId).messages,
    );
    sync().setForeground(false);
    expect(sync().socketState, MessagesSocketState.idle);
    expect(socket.channels.single.isClosed, isTrue);
    expect(sync().currentInterval, isNull);
  });

  group('open chat', () {
    late String conversationId;
    late ProviderSubscription<ChatState> keepAlive;

    ChatState state() => container.read(chatControllerProvider(conversationId));
    ChatController chat() =>
        container.read(chatControllerProvider(conversationId).notifier);

    setUp(() async {
      final inbox = await container
          .read(messagesRepositoryProvider)
          .listConversations();
      conversationId = inbox.items.first.id;
      keepAlive = container.listen(
        chatControllerProvider(conversationId),
        (previous, next) {},
      );
      addTearDown(keepAlive.close);
      await _settle();
      expect(sync().socketLive, isTrue);
    });

    test('an own message arrives once although the POST answer and the '
        'socket both bring it', () async {
      await chat().sendText('Soket üzerinden');
      await _settle();
      expect(state().pending, isEmpty);
      expect(
        state().messages.where((m) => m.body == 'Soket üzerinden'),
        hasLength(1),
      );
      expect(socket.channels.single.eventsSent, greaterThan(0));
    });

    test('a reply arrives over the socket without polling and is marked '
        'read; redelivered events change nothing', () async {
      await chat().sendText('Hafta sonu olur');
      await _settle();
      final before = world.sync(demoId).cursor;
      backend.advance(FakeMessagesWorld.replyDelay);
      world.runDue();
      await _settle();
      expect(sync().currentInterval, isNull);
      final reply = state().messages.first;
      expect(reply.isMine, isFalse);
      expect(state().conversation!.lastReadSeq, reply.seq);
      final count = state().messages.length;

      socket.channels.single.redeliverFrom(before);
      await _settle();
      expect(state().messages, hasLength(count));
      expect(state().messages.where((m) => m.id == reply.id), hasLength(1));
      expect(world.unreadTotals(demoId).messages, 0);
    });

    test(
      'when the socket drops, polling takes over until it is back',
      () async {
        socket.channels.single.drop();
        await _settle();
        expect(sync().socketLive, isFalse);
        expect(sync().currentInterval, sync().fastInterval);

        // A reply while the socket is down comes by polling.
        await chat().sendText('Orada mısın?');
        backend.advance(FakeMessagesWorld.replyDelay);
        await sync().pollNow();
        await _settle();
        final reply = state().messages.first;
        expect(reply.isMine, isFalse);

        // The link reconnects after its jittered backoff (1-4 s: the
        // connection dropped right after ready) and resumes after the
        // polled cursor: the reply is not applied twice.
        for (var i = 0; i < 50 && !sync().socketLive; i++) {
          await Future<void>.delayed(const Duration(milliseconds: 100));
          await _settle();
        }
        expect(sync().socketLive, isTrue);
        expect(sync().currentInterval, isNull);
        expect(socket.channels, hasLength(2));
        expect(state().messages.where((m) => m.id == reply.id), hasLength(1));
      },
    );
  });

  test('a refused connection leaves polling on', () async {
    backend.failNext(
      FakeMessagesSocketConnector.operationId,
      const NetworkException(),
    );
    final owner = Object();
    sync().hold(owner, fast: false);
    await _settle();
    expect(sync().socketLive, isFalse);
    expect(sync().socketState, MessagesSocketState.waiting);
    expect(sync().currentInterval, sync().slowInterval);
    sync().release(owner);
  });

  group('fake server', () {
    Future<FakeMessagesSocketChannel> open() async {
      container.read(messagesSocketConnectorProvider);
      return await socket.connect() as FakeMessagesSocketChannel;
    }

    Future<String> token() =>
        socketTokenSource(container.read(accessTokenGateProvider))();

    test('a bad token closes 4401', () async {
      final channel = await open();
      final frames = channel.frames.toList();
      channel.send(const HelloClientFrame('nope', null));
      expect(await frames, isEmpty);
      expect(channel.closeCode, MessagesSocketCloseCode.unauthorized);
      expect(channel.closeReason, 'invalid_token');
    });

    test('a foreign cursor closes 4422', () async {
      final channel = await open();
      final frames = channel.frames.toList();
      channel.send(HelloClientFrame(await token(), 'bm90LWEtY3Vyc29y'));
      expect(await frames, isEmpty);
      expect(channel.closeCode, MessagesSocketCloseCode.invalidCursor);
    });

    test('ready, then an ack of a cursor never sent closes 4422', () async {
      final channel = await open();
      final frames = channel.frames.toList();
      channel.send(HelloClientFrame(await token(), null));
      await _settle();
      channel.send(const AckClientFrame('never-sent'));
      final received = await frames;
      expect(received.single, isA<ReadyServerFrame>());
      expect(channel.closeReason, 'invalid_ack');
    });
  });
}
