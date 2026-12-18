import 'package:circuif/features/messages/application/inbox_state.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:flutter_test/flutter_test.dart';

final _t0 = DateTime.utc(2026, 12, 18, 7);

MessageOut _message(String conversation, int seq, {bool mine = false}) =>
    MessageOut(
      id: '$conversation-m$seq',
      conversationId: conversation,
      seq: seq,
      kind: MessageKind.text,
      isMine: mine,
      clientMessageId: null,
      body: 'Merhaba $seq',
      attachment: null,
      deleted: false,
      createdAt: _t0.add(Duration(minutes: seq)),
    );

ConversationOut _row(String id, {int lastSeq = 3, bool archived = false}) =>
    ConversationOut(
      id: id,
      counterpart: null,
      canSend: true,
      isMuted: false,
      isArchived: archived,
      unreadCount: 0,
      lastReadSeq: lastSeq,
      counterpartLastReadSeq: lastSeq,
      clearedThroughSeq: 0,
      lastSeq: lastSeq,
      lastMessage: _message(id, lastSeq),
      lastMessageAt: _t0.add(Duration(minutes: lastSeq)),
      createdAt: _t0,
    );

void main() {
  final rows = [_row('a'), _row('b')];

  test('a new incoming message moves the row up and counts unread', () {
    final change = inboxChangeFor(
      rows,
      SyncMessageItem('b', _message('b', 4)),
      archived: false,
    );
    final row = (change as InboxMoveToTop).row;
    expect(row.id, 'b');
    expect(row.lastSeq, 4);
    expect(row.unreadCount, 1);
    expect(row.lastMessage!.body, 'Merhaba 4');
  });

  test('an own message moves the row up without unread', () {
    final change = inboxChangeFor(
      rows,
      SyncMessageItem('a', _message('a', 4, mine: true)),
      archived: false,
    );
    final row = (change as InboxMoveToTop).row;
    expect(row.unreadCount, 0);
    expect(row.lastReadSeq, 4);
  });

  test('a deleted last message replaces the preview in place', () {
    final change = inboxChangeFor(
      rows,
      SyncMessageItem('a', _message('a', 3).asDeleted()),
      archived: false,
    );
    expect((change as InboxReplace).row.lastMessage!.deleted, isTrue);
  });

  test('a message of an unknown conversation reloads the inbox only', () {
    final item = SyncMessageItem('z', _message('z', 1));
    expect(inboxChangeFor(rows, item, archived: false), isA<InboxReload>());
    expect(inboxChangeFor(rows, item, archived: true), isA<InboxKeep>());
  });

  test('read items update the markers', () {
    final change = inboxChangeFor(
      rows,
      const SyncReadItem(
        'a',
        lastReadSeq: 3,
        unreadCount: 0,
        counterpartLastReadSeq: 3,
      ),
      archived: false,
    );
    expect((change as InboxReplace).row.unreadCount, 0);
  });

  test('archived or gone conversations leave the inbox', () {
    expect(
      inboxChangeFor(
        rows,
        SyncConversationItem('a', _row('a', archived: true)),
        archived: false,
      ),
      isA<InboxRemove>(),
    );
    expect(
      inboxChangeFor(
        rows,
        const SyncConversationItem('b', null),
        archived: false,
      ),
      isA<InboxRemove>(),
    );
    expect(
      inboxChangeFor(
        rows,
        SyncConversationItem('n', _row('n')),
        archived: false,
      ),
      isA<InboxMoveToTop>(),
    );
    expect(
      inboxChangeFor(
        rows,
        SyncConversationItem('a', _row('a')),
        archived: false,
      ),
      isA<InboxReplace>(),
    );
  });
}
