/// Live direct messages over the backend WebSocket (`/messages/ws`).
///
/// Skipped unless `CIRCUIF_REAL_BACKEND_URL`, `CIRCUIF_REAL_BACKEND_EMAIL`
/// and `CIRCUIF_REAL_BACKEND_PEER_EMAIL` are set (both accounts use
/// `CIRCUIF_REAL_BACKEND_PASSWORD`; the first must be allowed to message
/// the second). The first account sends over REST, the second receives
/// over the socket through the app's [MessagesSyncController]. The run
/// deletes its messages, clears the conversation for the sender and marks
/// the receiver's new message notifications read.
///
/// ```sh
/// CIRCUIF_REAL_BACKEND_URL=http://127.0.0.1:8000 \
/// CIRCUIF_REAL_BACKEND_EMAIL=... CIRCUIF_REAL_BACKEND_PEER_EMAIL=... \
/// CIRCUIF_REAL_BACKEND_PASSWORD=... flutter test test/real_backend
/// ```
@Timeout(Duration(minutes: 3))
library;

import 'dart:async';
import 'dart:io';

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/auth/token_store.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/features/messages/application/chat_controller.dart';
import 'package:circuif/features/messages/application/messages_socket_link.dart';
import 'package:circuif/features/messages/application/messages_sync.dart';
import 'package:circuif/features/messages/data/io_messages_socket.dart';
import 'package:circuif/features/messages/data/messages_socket_protocol.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:circuif/features/notifications/domain/notification_models.dart';
import 'package:circuif/features/notifications/notifications_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

final Map<String, String> _env = Platform.environment;
final String _baseUrl = _env['CIRCUIF_REAL_BACKEND_URL'] ?? '';
final String? _skip = _baseUrl.isEmpty
    ? 'CIRCUIF_REAL_BACKEND_URL is not set'
    : (_env['CIRCUIF_REAL_BACKEND_EMAIL'] == null ||
              _env['CIRCUIF_REAL_BACKEND_PEER_EMAIL'] == null
          ? 'CIRCUIF_REAL_BACKEND_EMAIL or _PEER_EMAIL is not set'
          : null);

ProviderContainer _container() {
  late final ProviderContainer container;
  container = ProviderContainer(
    overrides: [
      tokenStoreProvider.overrideWithValue(InMemoryTokenStore()),
      apiClientProvider.overrideWith(
        (ref) => ApiClient(
          baseUrl: _baseUrl,
          gate: () => ref.read(accessTokenGateProvider),
          logRequests: false,
        ),
      ),
    ],
  );
  return container;
}

Future<ProviderContainer> _signedIn(String email) async {
  final container = _container();
  final session = container.read(sessionControllerProvider.notifier);
  await session.restore();
  await session.signIn(email, _env['CIRCUIF_REAL_BACKEND_PASSWORD'] ?? '');
  expect(container.read(sessionControllerProvider), isA<SessionSignedIn>());
  return container;
}

Future<void> _until(bool Function() done, String what) async {
  for (var i = 0; i < 100 && !done(); i++) {
    await Future<void>.delayed(const Duration(milliseconds: 100));
  }
  expect(done(), isTrue, reason: what);
}

void main() {
  // The sync controller listens to the app lifecycle; the test binding's
  // HTTP mock is removed again so the backend is reached.
  TestWidgetsFlutterBinding.ensureInitialized();
  HttpOverrides.global = null;

  group('messages socket', skip: _skip, () {
    late ProviderContainer sender;
    late ProviderContainer receiver;
    final startedAt = DateTime.now().toUtc();
    final sent = <(String, String)>[];

    setUpAll(() async {
      sender = await _signedIn(_env['CIRCUIF_REAL_BACKEND_EMAIL']!);
      receiver = await _signedIn(_env['CIRCUIF_REAL_BACKEND_PEER_EMAIL']!);
    });

    tearDownAll(() async {
      final messages = sender.read(messagesRepositoryProvider);
      final conversations = {for (final (c, _) in sent) c};
      for (final (conversationId, messageId) in sent) {
        await messages.deleteMessage(conversationId, messageId);
      }
      for (final conversationId in conversations) {
        await messages.clearConversation(conversationId);
      }
      final notifications = receiver.read(notificationsRepositoryProvider);
      for (var i = 0; i < 10; i++) {
        final unread = await notifications.list(unreadOnly: true, limit: 50);
        final mine = unread.items.where(
          (n) =>
              n.kind == NotificationKind.messageReceived &&
              n.createdAt.isAfter(startedAt),
        );
        for (final n in mine) {
          await notifications.markRead(n.id);
        }
        if (mine.isNotEmpty || i >= 3) {
          break;
        }
        await Future<void>.delayed(const Duration(seconds: 1));
      }
      sender.dispose();
      receiver.dispose();
    });

    test('protocol: a bad token closes 4401, hello gets ready', () async {
      final connector = IoMessagesSocketConnector(
        messagesSocketUri(
          receiver.read(apiClientProvider).dio.options.baseUrl,
        ),
      );
      final refused = await connector.connect();
      final refusedFrames = refused.frames.toList();
      refused.send(const HelloClientFrame('not-a-token', null));
      expect(await refusedFrames, isEmpty);
      expect(refused.closeCode, MessagesSocketCloseCode.unauthorized);
      expect(refused.closeReason, 'invalid_token');

      final token = await socketTokenSource(
        receiver.read(accessTokenGateProvider),
      )();
      final channel = await connector.connect();
      final frames = StreamIterator(channel.frames);
      channel.send(HelloClientFrame(token, null));
      expect(await frames.moveNext(), isTrue);
      final ready = frames.current as ReadyServerFrame;
      expect(ready.cursor, isNotEmpty);
      expect(ready.heartbeat, greaterThan(Duration.zero));
      expect(ready.maxUnacked, greaterThan(0));
      expect(ready.tokenExpiresAt.isAfter(DateTime.now().toUtc()), isTrue);
      await channel.close();
      await frames.cancel();
    });

    test('a message sent over REST arrives over the socket', () async {
      final sync = receiver.read(messagesSyncProvider);
      final items = <SyncItem>[];
      final subscription = sync.events.listen((event) {
        if (event is MessagesSyncItems) {
          items.addAll(event.items);
        }
      });
      addTearDown(subscription.cancel);
      final owner = Object();
      sync.hold(owner, fast: true);
      addTearDown(() => sync.release(owner));
      await _until(() => sync.socketLive, 'the socket reaches ready');
      expect(sync.socketState, MessagesSocketState.live);
      expect(sync.currentInterval, isNull, reason: 'no polling while live');
      final before = await receiver
          .read(messagesRepositoryProvider)
          .unreadCount();

      final receiverId = receiver.read(currentUserProvider)!.id;
      final messages = sender.read(messagesRepositoryProvider);
      final conversation = await messages.openConversation(receiverId);
      final text = 'Canlı bağlantı denemesi ${startedAt.millisecondsSinceEpoch}';
      final message = await messages.sendMessage(
        conversation.id,
        SendMessageRequest.text(
          clientMessageId: newClientMessageId(),
          body: text,
        ),
      );
      sent.add((conversation.id, message.id));

      await _until(
        () => items.whereType<SyncMessageItem>().any(
          (i) => i.message.id == message.id,
        ),
        'the message arrives as a socket event',
      );
      final arrived = items
          .whereType<SyncMessageItem>()
          .firstWhere((i) => i.message.id == message.id)
          .message;
      expect(arrived.body, text);
      expect(arrived.isMine, isFalse);
      expect(arrived.clientMessageId, isNull);
      expect(sync.socketLive, isTrue);

      // Unsent again: the receiver gets the deletion live, and the unread
      // total goes back.
      await messages.deleteMessage(conversation.id, message.id);
      sent.remove((conversation.id, message.id));
      await _until(
        () => items.whereType<SyncMessageItem>().any(
          (i) => i.message.id == message.id && i.message.deleted,
        ),
        'the deletion arrives as a socket event',
      );
      final after = await receiver
          .read(messagesRepositoryProvider)
          .unreadCount();
      expect(after.messages, before.messages);
      await messages.clearConversation(conversation.id);
    });

    test('the socket resumes from the acknowledged cursor', () async {
      final sync = receiver.read(messagesSyncProvider);
      final items = <SyncItem>[];
      final subscription = sync.events.listen((event) {
        if (event is MessagesSyncItems) {
          items.addAll(event.items);
        }
      });
      addTearDown(subscription.cancel);
      final owner = Object();
      sync.hold(owner, fast: false);
      addTearDown(() => sync.release(owner));
      await _until(() => sync.socketLive, 'the socket reaches ready');

      // Background: no socket and no polling.
      sync.setForeground(false);
      expect(sync.socketState, MessagesSocketState.idle);
      expect(sync.currentInterval, isNull);

      final receiverId = receiver.read(currentUserProvider)!.id;
      final messages = sender.read(messagesRepositoryProvider);
      final conversation = await messages.openConversation(receiverId);
      final message = await messages.sendMessage(
        conversation.id,
        SendMessageRequest.text(
          clientMessageId: newClientMessageId(),
          body: 'Arka plandayken gelen mesaj',
        ),
      );
      sent.add((conversation.id, message.id));
      expect(items, isEmpty);

      sync.setForeground(true);
      await _until(
        () => items.whereType<SyncMessageItem>().any(
          (i) => i.message.id == message.id,
        ),
        'the missed message arrives after the resume',
      );
      await _until(() => sync.socketLive, 'the socket is live again');
    });
  });
}
