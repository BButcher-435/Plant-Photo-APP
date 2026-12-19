/// API operations of the messages feature.
library;

import 'package:circuif/core/api/api_operation.dart';

/// Operations of `/messages/...` and the username lookup.
abstract final class MessagesOperations {
  /// `GET /messages/conversations`.
  static const listConversations = ApiOperation(
    'messages.conversations.list',
    'GET',
    '/messages/conversations',
  );

  /// `POST /messages/conversations`.
  static const openConversation = ApiOperation(
    'messages.conversations.open',
    'POST',
    '/messages/conversations',
  );

  /// `GET /messages/conversations/{conversation_id}`.
  static const getConversation = ApiOperation(
    'messages.conversations.get',
    'GET',
    '/messages/conversations/{conversation_id}',
  );

  /// `PATCH /messages/conversations/{conversation_id}`.
  static const updateConversation = ApiOperation(
    'messages.conversations.update',
    'PATCH',
    '/messages/conversations/{conversation_id}',
  );

  /// `DELETE /messages/conversations/{conversation_id}`.
  static const clearConversation = ApiOperation(
    'messages.conversations.clear',
    'DELETE',
    '/messages/conversations/{conversation_id}',
  );

  /// `GET /messages/conversations/{conversation_id}/messages`.
  static const listMessages = ApiOperation(
    'messages.list',
    'GET',
    '/messages/conversations/{conversation_id}/messages',
  );

  /// `POST /messages/conversations/{conversation_id}/messages`.
  static const sendMessage = ApiOperation(
    'messages.send',
    'POST',
    '/messages/conversations/{conversation_id}/messages',
  );

  /// `GET /messages/conversations/{conversation_id}/messages/{message_id}`.
  static const getMessage = ApiOperation(
    'messages.get',
    'GET',
    '/messages/conversations/{conversation_id}/messages/{message_id}',
  );

  /// `DELETE /messages/conversations/{conversation_id}/messages/{message_id}`.
  static const deleteMessage = ApiOperation(
    'messages.delete',
    'DELETE',
    '/messages/conversations/{conversation_id}/messages/{message_id}',
  );

  /// `POST /messages/conversations/{conversation_id}/read`.
  static const markRead = ApiOperation(
    'messages.read',
    'POST',
    '/messages/conversations/{conversation_id}/read',
  );

  /// `GET /messages/unread-count`.
  static const unreadCount = ApiOperation(
    'messages.unreadCount',
    'GET',
    '/messages/unread-count',
  );

  /// `GET /messages/sync`.
  static const sync = ApiOperation('messages.sync', 'GET', '/messages/sync');

  /// Path of the receive-only WebSocket below the API root
  /// (docs/api.md section 18). It is not an openapi operation, so it is not
  /// an [ApiOperation]; `messagesSocketUri` turns it into a `ws` address.
  static const socketPath = '/messages/ws';

  /// `GET /users/lookup`.
  static const lookupUser = ApiOperation(
    'messages.users.lookup',
    'GET',
    '/users/lookup',
  );
}
