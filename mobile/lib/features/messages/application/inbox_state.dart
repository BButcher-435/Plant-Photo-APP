/// Inbox and archive lists and how sync items change their rows.
library;

import 'dart:async';

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/design_system/components/cursor_pager.dart';
import 'package:circuif/features/messages/application/messages_sync.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

CursorPager<ConversationOut> _pager({required bool archived}) => CursorPager(
  fetcher: (ref) {
    final repo = ref.watch(messagesRepositoryProvider);
    final sync = ref.watch(messagesSyncProvider);
    return (cursor) async {
      final page = await repo.listConversations(
        archived: archived,
        cursor: cursor,
      );
      sync.adoptCursor(page.syncCursor);
      return CursorPage(items: page.items, nextCursor: page.nextCursor);
    };
  },
  idOf: (conversation) => conversation.id,
);

/// The inbox (`archived=false`), newest activity first.
final inboxPagerProvider =
    NotifierProvider.autoDispose<
      CursorPager<ConversationOut>,
      PagedState<ConversationOut>
    >(() => _pager(archived: false));

/// The archive (`archived=true`).
final archivePagerProvider =
    NotifierProvider.autoDispose<
      CursorPager<ConversationOut>,
      PagedState<ConversationOut>
    >(() => _pager(archived: true));

/// What a sync item does to one list.
sealed class InboxChange {
  const InboxChange();
}

/// Replace the row in place.
final class InboxReplace extends InboxChange {
  /// Creates the change.
  const InboxReplace(this.row);

  /// The new row.
  final ConversationOut row;
}

/// Move the row (new or changed) to the top.
final class InboxMoveToTop extends InboxChange {
  /// Creates the change.
  const InboxMoveToTop(this.row);

  /// The new row.
  final ConversationOut row;
}

/// Remove the row with this id.
final class InboxRemove extends InboxChange {
  /// Creates the change.
  const InboxRemove(this.conversationId);

  /// The conversation to drop.
  final String conversationId;
}

/// The list does not hold the conversation: reload page 1.
final class InboxReload extends InboxChange {
  /// Creates the change.
  const InboxReload();
}

/// No change.
final class InboxKeep extends InboxChange {
  /// Creates the change.
  const InboxKeep();
}

/// The change [item] makes to a list of [rows] showing the archive
/// ([archived] true) or the inbox.
InboxChange inboxChangeFor(
  List<ConversationOut> rows,
  SyncItem item, {
  required bool archived,
}) {
  ConversationOut? current;
  for (final row in rows) {
    if (row.id == item.conversationId) {
      current = row;
      break;
    }
  }
  switch (item) {
    case SyncConversationItem(:final conversation):
      if (conversation == null || conversation.isArchived != archived) {
        return current == null
            ? const InboxKeep()
            : InboxRemove(item.conversationId);
      }
      if (current == null) {
        return InboxMoveToTop(conversation);
      }
      final newer = (conversation.lastMessageAt ?? conversation.createdAt)
          .isAfter(current.lastMessageAt ?? current.createdAt);
      return newer ? InboxMoveToTop(conversation) : InboxReplace(conversation);
    case SyncMessageItem(:final message):
      if (current == null) {
        return archived ? const InboxKeep() : const InboxReload();
      }
      if (message.seq <= current.lastSeq) {
        final last = current.lastMessage;
        if (last != null && last.id == message.id) {
          return InboxReplace(current.copyWith(lastMessage: message));
        }
        return const InboxKeep();
      }
      final unread = !message.isMine && message.seq > current.lastReadSeq
          ? current.unreadCount + 1
          : current.unreadCount;
      return InboxMoveToTop(
        current.copyWith(
          lastMessage: message,
          lastSeq: message.seq,
          lastMessageAt: message.createdAt,
          unreadCount: unread,
          lastReadSeq: message.isMine ? message.seq : null,
        ),
      );
    case SyncReadItem(
      :final lastReadSeq,
      :final unreadCount,
      :final counterpartLastReadSeq,
    ):
      if (current == null) {
        return const InboxKeep();
      }
      return InboxReplace(
        current.copyWith(
          lastReadSeq: lastReadSeq,
          unreadCount: unreadCount,
          counterpartLastReadSeq: counterpartLastReadSeq,
        ),
      );
    case SyncUnknownItem():
      return const InboxKeep();
  }
}

/// Applies [change] to the list behind [pager].
void applyInboxChange(CursorPager<ConversationOut> pager, InboxChange change) {
  switch (change) {
    case InboxReplace(:final row):
      pager.updateItem(row);
    case InboxMoveToTop(:final row):
      pager
        ..removeWhere((it) => it.id == row.id)
        ..prepend(row);
    case InboxRemove(:final conversationId):
      pager.removeWhere((it) => it.id == conversationId);
    case InboxReload():
      unawaited(pager.refresh());
    case InboxKeep():
      return;
  }
}
