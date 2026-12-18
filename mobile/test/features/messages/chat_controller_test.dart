import 'dart:io';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/messages/fake_messages_world.dart';
import 'package:circuif/features/messages/application/chat_controller.dart';
import 'package:circuif/features/messages/application/messages_sync.dart';
import 'package:circuif/features/messages/data/messages_operations.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:circuif/features/observations/observations_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import 'messages_test_support.dart';

Future<void> _settle() async {
  for (var i = 0; i < 20; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late ProviderContainer container;
  late FakeBackend backend;
  late FakeMessagesWorld world;
  late String elifConversation;
  late ProviderSubscription<ChatState> keepAlive;

  ChatState state() => container.read(chatControllerProvider(elifConversation));
  ChatController controller() =>
      container.read(chatControllerProvider(elifConversation).notifier);

  setUp(() async {
    (container, backend, world) = await signedInContainer();
    addTearDown(container.dispose);
    final inbox = await container
        .read(messagesRepositoryProvider)
        .listConversations();
    elifConversation = inbox.items.first.id;
    keepAlive = container.listen(
      chatControllerProvider(elifConversation),
      (previous, next) {},
    );
    addTearDown(keepAlive.close);
    await _settle();
  });

  test('loads history newest first and marks it read', () async {
    expect(state().hasLoaded, isTrue);
    expect(state().messages.map((m) => m.seq), [3, 2, 1]);
    expect(state().conversation!.unreadCount, 0);
    final totals = await container
        .read(messagesRepositoryProvider)
        .unreadCount();
    expect(totals.messages, 0);
  });

  test(
    'a text appears at once and is replaced by the server message',
    () async {
      final sending = controller().sendText('Merhaba Elif');
      expect(state().pending.single.status, PendingStatus.sending);
      expect(state().pending.single.body, 'Merhaba Elif');
      await sending;
      expect(state().pending, isEmpty);
      expect(state().messages.first.body, 'Merhaba Elif');
      expect(state().messages.first.isMine, isTrue);
    },
  );

  test('a failed send keeps the bubble and retries with the same id', () async {
    backend.failNext(
      MessagesOperations.sendMessage.id,
      const NetworkException(),
    );
    await controller().sendText('Tekrar');
    final failed = state().pending.single;
    expect(failed.status, PendingStatus.failed);
    await controller().retrySend(failed.clientMessageId);
    expect(state().pending, isEmpty);
    final sent = state().messages.first;
    expect(sent.clientMessageId, failed.clientMessageId);
    expect(state().messages.where((m) => m.body == 'Tekrar'), hasLength(1));
  });

  test('a rejected text leaves the list and is rethrown', () async {
    backend.failNext(
      MessagesOperations.sendMessage.id,
      const ProblemException(status: 422, code: 'content_rejected'),
    );
    await expectLater(
      controller().sendText('kötü'),
      throwsA(isA<ProblemException>()),
    );
    expect(state().pending, isEmpty);
  });

  test('replies arrive through sync polling and are marked read', () async {
    await controller().sendText('Hafta sonu olur');
    backend.advance(FakeMessagesWorld.replyDelay);
    await container.read(messagesSyncProvider).pollNow();
    await _settle();
    final newest = state().messages.first;
    expect(newest.isMine, isFalse);
    expect(state().conversation!.counterpartLastReadSeq, greaterThan(3));
    expect(state().conversation!.lastReadSeq, newest.seq);
    expect(world.unreadTotals(backend.userIdsByKey['demo']!).messages, 0);
  });

  test('shares an own observation as a card', () async {
    final mine = await container.read(observationRepositoryProvider).mine();
    final shared = mine.items.first;
    await controller().sendObservation(shared);
    final m = state().messages.first;
    expect(m.kind, MessageKind.observationCard);
    expect(m.attachment!.observation!.id, shared.id);
  });

  test('a photo is uploaded with purpose message and sent', () async {
    final source = File('assets/fixtures/upload/without_gps.jpg');
    final dir = Directory.systemTemp.createTempSync('chat');
    addTearDown(() => dir.deleteSync(recursive: true));
    final copy = File('${dir.path}/photo.jpg')
      ..writeAsBytesSync(source.readAsBytesSync());
    await controller().sendImage(copy);
    expect(state().pending, isEmpty);
    final m = state().messages.first;
    expect(m.kind, MessageKind.image);
    expect(m.attachment!.image!.displayUrl, startsWith('asset://'));
    final media = backend.media.values.single;
    expect(media.purpose, UploadPurpose.message);
    expect(media.used, isTrue);
    // P5: the picked copy (EXIF included) is deleted once it is sent.
    for (var i = 0; i < 100 && copy.existsSync(); i++) {
      await Future<void>.delayed(const Duration(milliseconds: 10));
    }
    expect(copy.existsSync(), isFalse);
  });

  test('delete, mute, archive and clear', () async {
    await controller().sendText('Silinecek');
    final own = state().messages.first;
    await controller().deleteMessage(own.id);
    expect(state().messages.first.deleted, isTrue);
    await controller().setMuted(true);
    expect(state().conversation!.isMuted, isTrue);
    await controller().setArchived(true);
    expect(state().conversation!.isArchived, isTrue);
    await controller().clear();
    expect(state().messages, isEmpty);
  });

  test('client message ids are uuid v4', () {
    final id = newClientMessageId();
    expect(
      RegExp(
        r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$',
      ).hasMatch(id),
      isTrue,
    );
    expect(newClientMessageId(), isNot(id));
  });
}
