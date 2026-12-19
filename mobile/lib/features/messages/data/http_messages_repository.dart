/// [MessagesRepository] over HTTP.
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/messages/data/messages_operations.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/messages/domain/messages_repository.dart';

/// [MessagesRepository] on the [ApiClient]. Bodies are never logged.
final class HttpMessagesRepository implements MessagesRepository {
  /// Creates the repository.
  HttpMessagesRepository(this._api);

  final ApiClient _api;

  static Map<String, String> _conv(String id) => {'conversation_id': id};

  @override
  Future<ConversationPage> listConversations({
    bool archived = false,
    String? cursor,
    int limit = 20,
  }) async => ConversationPage.fromJson(
    await _api.getJson(
      MessagesOperations.listConversations,
      query: {'archived': archived, 'cursor': cursor, 'limit': limit},
    ),
  );

  @override
  Future<ConversationOut> openConversation(String userId) async =>
      ConversationOut.fromJson(
        await _api.sendJson(
          MessagesOperations.openConversation,
          body: {'user_id': userId},
          retryable: true,
        ),
      );

  @override
  Future<ConversationOut> getConversation(String conversationId) async =>
      ConversationOut.fromJson(
        await _api.getJson(
          MessagesOperations.getConversation,
          path: _conv(conversationId),
        ),
      );

  @override
  Future<ConversationOut> updateConversation(
    String conversationId,
    UpdateConversationRequest update,
  ) async => ConversationOut.fromJson(
    await _api.sendJson(
      MessagesOperations.updateConversation,
      path: _conv(conversationId),
      body: update.toJson(),
      retryable: true,
    ),
  );

  @override
  Future<void> clearConversation(String conversationId) => _api.sendVoid(
    MessagesOperations.clearConversation,
    path: _conv(conversationId),
  );

  @override
  Future<CursorPage<MessageOut>> listMessages(
    String conversationId, {
    String? cursor,
    int limit = 30,
  }) async => CursorPage.fromJson(
    await _api.getJson(
      MessagesOperations.listMessages,
      path: _conv(conversationId),
      query: {'cursor': cursor, 'limit': limit},
    ),
    MessageOut.fromJson,
  );

  @override
  Future<MessageOut> sendMessage(
    String conversationId,
    SendMessageRequest request,
  ) async => MessageOut.fromJson(
    await _api.sendJson(
      MessagesOperations.sendMessage,
      path: _conv(conversationId),
      body: request.toJson(),
      retryable: true,
    ),
  );

  @override
  Future<MessageOut> getMessage(
    String conversationId,
    String messageId,
  ) async => MessageOut.fromJson(
    await _api.getJson(
      MessagesOperations.getMessage,
      path: {'conversation_id': conversationId, 'message_id': messageId},
    ),
  );

  @override
  Future<void> deleteMessage(String conversationId, String messageId) =>
      _api.sendVoid(
        MessagesOperations.deleteMessage,
        path: {'conversation_id': conversationId, 'message_id': messageId},
      );

  @override
  Future<ReadStateOut> markRead(String conversationId, int upToSeq) async =>
      ReadStateOut.fromJson(
        await _api.sendJson(
          MessagesOperations.markRead,
          path: _conv(conversationId),
          body: {'up_to_seq': upToSeq},
          retryable: true,
        ),
      );

  @override
  Future<UnreadTotalsOut> unreadCount() async => UnreadTotalsOut.fromJson(
    await _api.getJson(MessagesOperations.unreadCount),
  );

  @override
  Future<SyncPage> sync({String? cursor, int limit = 100}) async =>
      SyncPage.fromJson(
        await _api.getJson(
          MessagesOperations.sync,
          query: {'cursor': cursor, 'limit': limit},
        ),
      );

  @override
  Future<String> lookupUserId(String username) async {
    final json = await _api.getJson(
      MessagesOperations.lookupUser,
      query: {'username': username},
    );
    final id = json['id'];
    if (id is String) {
      return id;
    }
    throw const FormatException('Field "id" must be a string');
  }
}
