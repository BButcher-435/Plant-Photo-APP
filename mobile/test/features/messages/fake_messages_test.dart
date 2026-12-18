import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/messages/domain/messages_repository.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:flutter_test/flutter_test.dart';

import 'messages_test_support.dart';

Matcher _problem(String code) =>
    throwsA(isA<ProblemException>().having((e) => e.code, 'code', code));

void main() {
  late MessagesRepository repo;

  setUp(() async {
    final (container, _, _) = await signedInContainer();
    addTearDown(container.dispose);
    repo = container.read(messagesRepositoryProvider);
  });

  test('the demo user has two inbox conversations and one archived', () async {
    final inbox = await repo.listConversations();
    expect(inbox.items, hasLength(2));
    expect(inbox.syncCursor, isNotEmpty);
    final elif = inbox.items.first;
    expect(elif.counterpart!.username, 'elif.yildiz');
    expect(elif.unreadCount, 2);
    final archive = await repo.listConversations(archived: true);
    expect(archive.items.single.isArchived, isTrue);
    final totals = await repo.unreadCount();
    expect(totals.conversations, 1);
    expect(totals.messages, 2);
  });

  test('history is newest first and pages with a cursor', () async {
    final inbox = await repo.listConversations();
    final expert = inbox.items.last;
    final first = await repo.listMessages(expert.id, limit: 2);
    expect(first.items.map((m) => m.seq), [4, 3]);
    final second = await repo.listMessages(
      expert.id,
      cursor: first.nextCursor,
      limit: 2,
    );
    expect(second.items.map((m) => m.seq), [2, 1]);
    expect(second.nextCursor, isNull);
    final card = first.items[1];
    expect(card.kind, MessageKind.observationCard);
    expect(card.attachment!.isReady, isTrue);
  });

  test('sending is idempotent per client_message_id', () async {
    final c = (await repo.listConversations()).items.first;
    const request = SendMessageRequest.text(
      clientMessageId: '11111111-1111-4111-8111-111111111111',
      body: 'Merhaba',
    );
    final a = await repo.sendMessage(c.id, request);
    final b = await repo.sendMessage(c.id, request);
    expect(b.id, a.id);
    expect(a.isMine, isTrue);
    expect(a.clientMessageId, request.clientMessageId);
    await expectLater(
      repo.sendMessage(
        c.id,
        const SendMessageRequest.text(
          clientMessageId: '11111111-1111-4111-8111-111111111111',
          body: 'Başka',
        ),
      ),
      _problem('client_message_id_conflict'),
    );
  });

  test('only own messages can be deleted; they stay without content', () async {
    final c = (await repo.listConversations()).items.first;
    final history = await repo.listMessages(c.id);
    final theirs = history.items.firstWhere((m) => !m.isMine);
    final mine = history.items.firstWhere((m) => m.isMine);
    await expectLater(
      repo.deleteMessage(c.id, theirs.id),
      _problem('not_message_sender'),
    );
    await repo.deleteMessage(c.id, mine.id);
    final after = await repo.getMessage(c.id, mine.id);
    expect(after.deleted, isTrue);
    expect(after.body, isNull);
  });

  test('read markers, mute, archive and clear', () async {
    final c = (await repo.listConversations()).items.first;
    final read = await repo.markRead(c.id, c.lastSeq);
    expect(read.unreadCount, 0);
    expect((await repo.unreadCount()).messages, 0);

    final muted = await repo.updateConversation(
      c.id,
      const UpdateConversationRequest(isMuted: true),
    );
    expect(muted.isMuted, isTrue);
    final archived = await repo.updateConversation(
      c.id,
      const UpdateConversationRequest(isArchived: true),
    );
    expect(archived.isArchived, isTrue);
    expect((await repo.listConversations()).items, hasLength(1));

    await repo.clearConversation(c.id);
    expect((await repo.listMessages(c.id)).items, isEmpty);
    expect((await repo.getConversation(c.id)).clearedThroughSeq, c.lastSeq);
  });

  test('opening: existing, new, self and unknown users', () async {
    final (container, backend, _) = await signedInContainer();
    addTearDown(container.dispose);
    final repository = container.read(messagesRepositoryProvider);
    final expertId = backend.userIdsByKey['expert']!;
    final existing = await repository.openConversation(expertId);
    expect(existing.counterpart!.id, expertId);
    final me = container.read(currentUserProvider)!.id;
    await expectLater(
      repository.openConversation(me),
      _problem('cannot_message_self'),
    );
    await expectLater(
      repository.openConversation('00000000-0000-4000-8000-000000000000'),
      _problem('user_not_found'),
    );
    expect(await repository.lookupUserId('elif.yildiz'), isNotEmpty);
  });

  test(
    'sync returns new items after the cursor and follows has_more',
    () async {
      final (container, backend, _) = await signedInContainer();
      addTearDown(container.dispose);
      final repository = container.read(messagesRepositoryProvider);
      final start = await repository.sync();
      expect(start.items, isEmpty);
      expect(start.hasMore, isFalse);
      final c = (await repository.listConversations()).items.first;
      await repository.sendMessage(
        c.id,
        const SendMessageRequest.text(
          clientMessageId: '22222222-2222-4222-8222-222222222222',
          body: 'Selam',
        ),
      );
      backend.advance(const Duration(seconds: 7));
      final page = await repository.sync(cursor: start.cursor, limit: 1);
      expect(page.items.single, isA<SyncMessageItem>());
      expect(page.hasMore, isTrue);
      final rest = await repository.sync(cursor: page.cursor);
      expect(rest.hasMore, isFalse);
      final replies = rest.items.whereType<SyncMessageItem>().where(
        (i) => !i.message.isMine,
      );
      expect(replies, hasLength(1));
      expect(rest.items.whereType<SyncReadItem>(), isNotEmpty);
      await expectLater(
        repository.sync(cursor: 'not-a-cursor'),
        _problem('invalid_cursor'),
      );
    },
  );
}
