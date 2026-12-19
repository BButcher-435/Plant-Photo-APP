/// Direct messages: conversations, history, sending, read markers, sync.
library;

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/messages/domain/message_models.dart';

/// `/messages/...` operations (API_NOTES_PHASE4.md 6) plus the username
/// lookup used by "Yeni mesaj". Implemented by `HttpMessagesRepository` and
/// `FakeMessagesRepository`; errors are `ApiException`s.
abstract interface class MessagesRepository {
  /// `GET /messages/conversations`: the inbox ([archived] false) or the
  /// archive, newest activity first.
  Future<ConversationPage> listConversations({
    bool archived = false,
    String? cursor,
    int limit = 20,
  });

  /// `POST /messages/conversations`: the existing or a new conversation
  /// with [userId]. 403 `messaging_not_allowed`, 422 `cannot_message_self`.
  Future<ConversationOut> openConversation(String userId);

  /// `GET /messages/conversations/{conversation_id}`.
  Future<ConversationOut> getConversation(String conversationId);

  /// `PATCH /messages/conversations/{conversation_id}` (mute, archive).
  Future<ConversationOut> updateConversation(
    String conversationId,
    UpdateConversationRequest update,
  );

  /// `DELETE /messages/conversations/{conversation_id}`: clears the history
  /// for the caller only.
  Future<void> clearConversation(String conversationId);

  /// `GET /messages/conversations/{conversation_id}/messages`, newest first.
  Future<CursorPage<MessageOut>> listMessages(
    String conversationId, {
    String? cursor,
    int limit = 30,
  });

  /// `POST /messages/conversations/{conversation_id}/messages`. Resending
  /// the same `client_message_id` with the same content is safe.
  Future<MessageOut> sendMessage(
    String conversationId,
    SendMessageRequest request,
  );

  /// `GET /messages/conversations/{conversation_id}/messages/{message_id}`
  /// (fresh presigned image URLs).
  Future<MessageOut> getMessage(String conversationId, String messageId);

  /// `DELETE .../messages/{message_id}` (own messages only).
  Future<void> deleteMessage(String conversationId, String messageId);

  /// `POST /messages/conversations/{conversation_id}/read`.
  Future<ReadStateOut> markRead(String conversationId, int upToSeq);

  /// `GET /messages/unread-count`.
  Future<UnreadTotalsOut> unreadCount();

  /// `GET /messages/sync`: without [cursor] it returns no items and the
  /// current cursor.
  Future<SyncPage> sync({String? cursor, int limit = 100});

  /// `GET /users/lookup?username=`: the id of the user named [username]
  /// (404 `user_not_found`).
  Future<String> lookupUserId(String username);
}
