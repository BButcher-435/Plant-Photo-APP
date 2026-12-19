import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/messages/application/messages_sync.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/messages/domain/messages_repository.dart';
import 'package:flutter_test/flutter_test.dart';

/// Answers sync calls from a script and records the cursors sent.
final class _ScriptedRepository implements MessagesRepository {
  final List<String?> cursors = [];
  final List<Object> answers = [];
  int unreadCalls = 0;
  int unreadMessages = 0;

  @override
  Future<SyncPage> sync({String? cursor, int limit = 100}) async {
    cursors.add(cursor);
    final next = answers.removeAt(0);
    if (next is Exception) {
      throw next;
    }
    return next as SyncPage;
  }

  @override
  Future<UnreadTotalsOut> unreadCount() async {
    unreadCalls++;
    return UnreadTotalsOut(conversations: 1, messages: unreadMessages);
  }

  @override
  Future<ConversationPage> listConversations({
    bool archived = false,
    String? cursor,
    int limit = 20,
  }) => throw UnimplementedError();

  @override
  Future<ConversationOut> openConversation(String userId) =>
      throw UnimplementedError();

  @override
  Future<ConversationOut> getConversation(String conversationId) =>
      throw UnimplementedError();

  @override
  Future<ConversationOut> updateConversation(
    String conversationId,
    UpdateConversationRequest update,
  ) => throw UnimplementedError();

  @override
  Future<void> clearConversation(String conversationId) =>
      throw UnimplementedError();

  @override
  Future<CursorPage<MessageOut>> listMessages(
    String conversationId, {
    String? cursor,
    int limit = 30,
  }) => throw UnimplementedError();

  @override
  Future<MessageOut> sendMessage(
    String conversationId,
    SendMessageRequest request,
  ) => throw UnimplementedError();

  @override
  Future<MessageOut> getMessage(String conversationId, String messageId) =>
      throw UnimplementedError();

  @override
  Future<void> deleteMessage(String conversationId, String messageId) =>
      throw UnimplementedError();

  @override
  Future<ReadStateOut> markRead(String conversationId, int upToSeq) =>
      throw UnimplementedError();

  @override
  Future<String> lookupUserId(String username) => throw UnimplementedError();
}

SyncPage _page(String cursor, {int items = 0, bool more = false}) => SyncPage(
  cursor: cursor,
  hasMore: more,
  items: [
    for (var i = 0; i < items; i++)
      SyncReadItem(
        'c$i',
        lastReadSeq: 1,
        unreadCount: 0,
        counterpartLastReadSeq: null,
      ),
  ],
);

void main() {
  late _ScriptedRepository repo;
  late MessagesSyncController sync;
  late List<int> badge;
  late List<MessagesSyncEvent> events;
  late StreamSubscription<MessagesSyncEvent> subscription;

  setUp(() {
    repo = _ScriptedRepository();
    badge = [];
    events = [];
    sync = MessagesSyncController(repository: repo, onUnread: badge.add);
    subscription = sync.events.listen(events.add);
  });

  tearDown(() async {
    await subscription.cancel();
    sync.dispose();
  });

  test('takes a cursor first, then polls after it', () async {
    repo.answers.addAll([_page('c1'), _page('c2', items: 1)]);
    await sync.pollNow();
    expect(repo.cursors, [null]);
    expect(events, isEmpty);
    await sync.pollNow();
    expect(repo.cursors, [null, 'c1']);
    expect(events.single, isA<MessagesSyncItems>());
  });

  test('the inbox page cursor is adopted only when none is held', () async {
    sync
      ..adoptCursor('inbox-1')
      ..adoptCursor('inbox-2');
    repo.answers.add(_page('c2'));
    await sync.pollNow();
    expect(repo.cursors, ['inbox-1']);
  });

  test('keeps calling while has_more and refreshes the badge', () async {
    sync.adoptCursor('a');
    repo
      ..unreadMessages = 4
      ..answers.addAll([
        _page('b', items: 2, more: true),
        _page('c', items: 1),
      ]);
    await sync.pollNow();
    expect(repo.cursors, ['a', 'b']);
    expect(events, hasLength(2));
    expect(badge, [4]);
    repo.answers.add(_page('d'));
    await sync.pollNow();
    expect(repo.cursors.last, 'c');
  });

  test(
    '410 sync_cursor_expired drops the cursor and asks for a reset',
    () async {
      sync.adoptCursor('old');
      repo.answers.addAll([
        const ProblemException(status: 410, code: 'sync_cursor_expired'),
        _page('fresh'),
      ]);
      await sync.pollNow();
      expect(events.single, isA<MessagesSyncReset>());
      expect(sync.hasCursor, isFalse);
      await sync.pollNow();
      expect(repo.cursors, ['old', null]);
      expect(sync.hasCursor, isTrue);
    },
  );

  test('network errors keep the cursor for the next tick', () async {
    sync.adoptCursor('keep');
    repo.answers.addAll([const NetworkException(), _page('next')]);
    await sync.pollNow();
    expect(sync.lastError, isA<NetworkException>());
    await sync.pollNow();
    expect(repo.cursors, ['keep', 'keep']);
    expect(sync.lastError, isNull);
  });

  test('polls fast while a chat holds it, slow otherwise, never in the '
      'background', () {
    final inbox = Object();
    final chat = Object();
    expect(sync.currentInterval, isNull);
    sync.hold(inbox, fast: false);
    expect(sync.currentInterval, const Duration(seconds: 30));
    sync.hold(chat, fast: true);
    expect(sync.currentInterval, const Duration(seconds: 5));
    sync.setForeground(false);
    expect(sync.currentInterval, isNull);
    repo.answers.add(_page('resumed'));
    sync
      ..setForeground(true)
      ..release(chat);
    expect(sync.currentInterval, const Duration(seconds: 30));
    sync.release(inbox);
    expect(sync.currentInterval, isNull);
  });
}
