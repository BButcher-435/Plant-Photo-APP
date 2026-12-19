/// Fake [MessagesRepository] on [FakeMessagesWorld].
library;

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/api_operation.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_records.dart';
import 'package:circuif/fake_api/messages/fake_messages_world.dart';
import 'package:circuif/features/messages/data/messages_operations.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/messages/domain/messages_repository.dart';

/// [MessagesRepository] answering from the fake world.
final class FakeMessagesRepository implements MessagesRepository {
  /// Creates the repository.
  FakeMessagesRepository(this._world, this._gate);

  final FakeMessagesWorld _world;
  final AccessTokenGate _gate;

  FakeBackend get _backend => _world.backend;

  Future<T> _run<T>(ApiOperation op, T Function(FakeUser user) body) =>
      _gate.authorized((token) async {
        await _backend.call(op.id);
        final user = _backend.userForToken(token);
        _world.runDue();
        return body(user);
      });

  @override
  Future<ConversationPage> listConversations({
    bool archived = false,
    String? cursor,
    int limit = 20,
  }) => _run(
    MessagesOperations.listConversations,
    (user) => _world.listConversations(
      user.id,
      archived: archived,
      cursor: cursor,
      limit: limit,
    ),
  );

  @override
  Future<ConversationOut> openConversation(String userId) => _run(
    MessagesOperations.openConversation,
    (user) => _world.open(user.id, userId).$1,
  );

  @override
  Future<ConversationOut> getConversation(String conversationId) => _run(
    MessagesOperations.getConversation,
    (user) => _world.getConversation(user.id, conversationId),
  );

  @override
  Future<ConversationOut> updateConversation(
    String conversationId,
    UpdateConversationRequest update,
  ) => _run(
    MessagesOperations.updateConversation,
    (user) => _world.update(user.id, conversationId, update),
  );

  @override
  Future<void> clearConversation(String conversationId) => _run(
    MessagesOperations.clearConversation,
    (user) => _world.clear(user.id, conversationId),
  );

  @override
  Future<CursorPage<MessageOut>> listMessages(
    String conversationId, {
    String? cursor,
    int limit = 30,
  }) => _run(
    MessagesOperations.listMessages,
    (user) => _world.listMessages(
      user.id,
      conversationId,
      cursor: cursor,
      limit: limit,
    ),
  );

  @override
  Future<MessageOut> sendMessage(
    String conversationId,
    SendMessageRequest request,
  ) => _run(
    MessagesOperations.sendMessage,
    (user) => _world.send(user, conversationId, request).$1,
  );

  @override
  Future<MessageOut> getMessage(String conversationId, String messageId) =>
      _run(
        MessagesOperations.getMessage,
        (user) => _world.getMessage(user.id, conversationId, messageId),
      );

  @override
  Future<void> deleteMessage(String conversationId, String messageId) => _run(
    MessagesOperations.deleteMessage,
    (user) => _world.deleteMessage(user.id, conversationId, messageId),
  );

  @override
  Future<ReadStateOut> markRead(String conversationId, int upToSeq) => _run(
    MessagesOperations.markRead,
    (user) => _world.markRead(user.id, conversationId, upToSeq),
  );

  @override
  Future<UnreadTotalsOut> unreadCount() => _run(
    MessagesOperations.unreadCount,
    (user) => _world.unreadTotals(user.id),
  );

  @override
  Future<SyncPage> sync({String? cursor, int limit = 100}) => _run(
    MessagesOperations.sync,
    (user) => _world.sync(user.id, cursor: cursor, limit: limit),
  );

  @override
  Future<String> lookupUserId(String username) =>
      _run(MessagesOperations.lookupUser, (user) {
        final found = _backend.userByUsername(username);
        if (found == null || !found.isActive) {
          throw const ProblemException(status: 404, code: 'user_not_found');
        }
        return found.id;
      });
}
