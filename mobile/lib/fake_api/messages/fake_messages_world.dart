/// Fake state of direct messages (conversations, messages, sync log).
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_paging.dart';
import 'package:circuif/fake_api/fake_records.dart';
import 'package:circuif/fake_api/fixtures/world_seed.dart';
import 'package:circuif/features/messages/domain/message_models.dart';

/// Direct messages of the fake world, reading users, observations, media
/// and the clock from [FakeBackend].
///
/// Rules follow API_NOTES_PHASE4.md 6: idempotent sends per
/// `client_message_id` (409 `client_message_id_conflict` for other
/// content), own-message deletion only, per-user read markers, mute,
/// archive and clear, and a sync log with opaque cursors. To make polling
/// visible in the demo, a seed user answers a text message after a few
/// seconds of fake time.
final class FakeMessagesWorld {
  /// Creates the world on [backend] and seeds it.
  FakeMessagesWorld(this.backend) {
    backend.addResetListener(() {
      _seed();
      _notifyLog();
    });
    _seed();
  }

  /// The core fake server.
  final FakeBackend backend;

  /// Conversations by id.
  final Map<String, FakeConversation> conversations = {};

  final List<_LogEntry> _log = [];
  final List<void Function()> _logListeners = [];
  final List<_ScheduledReply> _replies = [];
  final Map<String, _SentRecord> _sent = {};
  int _replyCounter = 0;

  /// Delay before a seed user answers a message.
  static const Duration replyDelay = Duration(seconds: 6);

  /// Delay before a seed user reads a message.
  static const Duration readDelay = Duration(seconds: 3);

  static const List<String> _replyTexts = [
    'Harika! Fotoğrafları da paylaşır mısın?',
    'Bu hafta sonu ben de oradayım.',
    'Teşekkürler, not aldım.',
    'Çok güzel bir gözlem olmuş.',
  ];

  // ---------------------------------------------------------------- seed

  void _seed() {
    conversations.clear();
    _log.clear();
    _replies.clear();
    _sent.clear();
    _replyCounter = 0;
    final demo = backend.userIdsByKey['demo'];
    final expert = backend.userIdsByKey['expert'];
    final elif = backend.userIdsByKey['elif'];
    final can = backend.userIdsByKey['can'];
    if (demo == null || expert == null || elif == null || can == null) {
      return;
    }
    final now = backend.now;
    FakeObservation? shared;
    for (final o in backend.observationsOf(demo)) {
      if (o.status == ObservationStatus.verified &&
          o.visibility == ContentVisibility.public) {
        shared = o;
        break;
      }
    }

    final withExpert = _newConversation(
      demo,
      expert,
      now.subtract(const Duration(days: 2, hours: 1)),
    );
    _append(
      withExpert,
      expert,
      MessageKind.text,
      at: now.subtract(const Duration(days: 2)),
      body: 'Merhaba! Spil Dağı’ndaki gözlemini gördüm, çok güzel.',
    );
    _append(
      withExpert,
      demo,
      MessageKind.text,
      at: now.subtract(const Duration(days: 1, hours: 23)),
      body: 'Teşekkürler! Tür tanımı sence doğru mu?',
    );
    if (shared != null) {
      _append(
        withExpert,
        demo,
        MessageKind.observationCard,
        at: now.subtract(const Duration(days: 1, hours: 22)),
        body: 'Bu gözlemden bahsediyorum.',
        observationId: shared.id,
      );
    }
    _append(
      withExpert,
      expert,
      MessageKind.text,
      at: now.subtract(const Duration(days: 1, hours: 20)),
      body: 'Evet, tanım doğru. Çiçeklenme dönemi de uyuyor.',
    );
    _readAll(withExpert, demo);
    _readAll(withExpert, expert);

    final withElif = _newConversation(
      elif,
      demo,
      now.subtract(const Duration(hours: 5)),
    );
    _append(
      withElif,
      demo,
      MessageKind.text,
      at: now.subtract(const Duration(hours: 4)),
      body: 'Beytepe’de bu sabah neler gördün?',
    );
    _readAll(withElif, demo);
    _readAll(withElif, elif);
    _append(
      withElif,
      elif,
      MessageKind.image,
      at: now.subtract(const Duration(hours: 3)),
      body: 'Göletin kenarından bir kare.',
      imageUrl: fixtureImageUrl('post_2'),
    );
    _append(
      withElif,
      elif,
      MessageKind.text,
      at: now.subtract(const Duration(hours: 2)),
      body: 'Hafta sonu birlikte gözleme çıkalım mı?',
    );
    _readAll(withElif, elif);

    final withCan = _newConversation(
      can,
      demo,
      now.subtract(const Duration(days: 12)),
    );
    _append(
      withCan,
      can,
      MessageKind.text,
      at: now.subtract(const Duration(days: 11)),
      body: 'Etkinlikte görüşmek üzere.',
    );
    _append(
      withCan,
      demo,
      MessageKind.text,
      at: now.subtract(const Duration(days: 10)),
      body: 'Görüşürüz!',
    );
    _readAll(withCan, demo);
    _readAll(withCan, can);
    withCan.sideOf(demo).archived = true;
    _log.clear();
  }

  FakeConversation _newConversation(String a, String b, DateTime at) {
    final conversation = FakeConversation(
      id: backend.nextId(),
      createdBy: a,
      userIds: [a, b],
      createdAt: at,
    );
    conversations[conversation.id] = conversation;
    return conversation;
  }

  FakeMessage _append(
    FakeConversation c,
    String senderId,
    MessageKind kind, {
    required DateTime at,
    String? body,
    String? imageUrl,
    String? observationId,
    String? clientMessageId,
  }) {
    final message = FakeMessage(
      id: backend.nextId(),
      seq: c.lastSeq + 1,
      senderId: senderId,
      kind: kind,
      body: body,
      imageUrl: imageUrl,
      observationId: observationId,
      clientMessageId: clientMessageId,
      createdAt: at,
    );
    c.messages.add(message);
    c.sideOf(senderId).lastReadSeq = message.seq;
    for (final userId in c.userIds) {
      _record(_LogEntry(userId, 'message', c.id, messageId: message.id));
    }
    return message;
  }

  void _readAll(FakeConversation c, String userId) {
    c.sideOf(userId).lastReadSeq = c.lastSeq;
  }

  // ---------------------------------------------------------------- time

  /// Delivers scheduled reads and replies that are due. Every fake
  /// repository call runs this after `FakeBackend.call`.
  void runDue() {
    final now = backend.now;
    final due = _replies.where((r) => !r.due.isAfter(now)).toList()
      ..sort((a, b) => a.due.compareTo(b.due));
    for (final reply in due) {
      _replies.remove(reply);
      final c = conversations[reply.conversationId];
      final sender = backend.users[reply.senderId];
      if (c == null || sender == null || !sender.isActive) {
        continue;
      }
      if (reply.text == null) {
        _markRead(c, reply.senderId, reply.readUpTo);
      } else {
        _markRead(c, reply.senderId, c.lastSeq);
        _append(
          c,
          reply.senderId,
          MessageKind.text,
          at: reply.due,
          body: reply.text,
        );
      }
    }
  }

  // ---------------------------------------------------------------- reads

  FakeConversation _requireMember(String conversationId, String userId) {
    final c = conversations[conversationId];
    if (c == null || !c.userIds.contains(userId)) {
      throw const ProblemException(status: 404, code: 'conversation_not_found');
    }
    return c;
  }

  /// `GET /messages/conversations` for [userId].
  ConversationPage listConversations(
    String userId, {
    required bool archived,
    String? cursor,
    int limit = 20,
  }) {
    if (limit < 1 || limit > 50) {
      throw const ProblemException(
        status: 422,
        code: 'request_validation_failed',
      );
    }
    final rows =
        conversations.values
            .where(
              (c) =>
                  c.userIds.contains(userId) &&
                  c.sideOf(userId).archived == archived &&
                  (c.createdBy == userId ||
                      c.lastSeq > c.sideOf(userId).clearedThroughSeq),
            )
            .toList()
          ..sort((a, b) => _activity(b).compareTo(_activity(a)));
    final page = fakePage(
      rows,
      scope: 'conversations|$userId|$archived',
      cursor: cursor,
      limit: limit,
      maxLimit: 50,
    );
    return ConversationPage(
      items: [for (final c in page.items) conversationFor(c, userId)],
      nextCursor: page.nextCursor,
      syncCursor: encodeFakeCursor(_syncScope(userId), _log.length),
    );
  }

  DateTime _activity(FakeConversation c) =>
      c.messages.isEmpty ? c.createdAt : c.messages.last.createdAt;

  /// The `ConversationOut` of [c] for [userId].
  ConversationOut conversationFor(FakeConversation c, String userId) {
    final side = c.sideOf(userId);
    final otherId = c.otherOf(userId);
    final other = backend.users[otherId];
    final visible = c.messages
        .where((m) => m.seq > side.clearedThroughSeq)
        .toList();
    final unread = visible
        .where(
          (m) => m.senderId != userId && !m.deleted && m.seq > side.lastReadSeq,
        )
        .length;
    final last = visible.isEmpty ? null : visible.last;
    return ConversationOut(
      id: c.id,
      counterpart: backend.publicUser(otherId),
      canSend: other != null && other.isActive,
      isMuted: side.muted,
      isArchived: side.archived,
      unreadCount: unread,
      lastReadSeq: side.lastReadSeq,
      counterpartLastReadSeq: c.sideOf(otherId).lastReadSeq,
      clearedThroughSeq: side.clearedThroughSeq,
      lastSeq: c.lastSeq,
      lastMessage: last == null ? null : messageFor(c, last, userId),
      lastMessageAt: last?.createdAt,
      createdAt: c.createdAt,
    );
  }

  /// The `MessageOut` of [m] for [userId].
  MessageOut messageFor(FakeConversation c, FakeMessage m, String userId) {
    final mine = m.senderId == userId;
    return MessageOut(
      id: m.id,
      conversationId: c.id,
      seq: m.seq,
      kind: m.kind,
      isMine: mine,
      clientMessageId: mine ? m.clientMessageId : null,
      body: m.deleted ? null : m.body,
      attachment: m.deleted ? null : _attachmentFor(m, userId),
      deleted: m.deleted,
      createdAt: m.createdAt,
    );
  }

  MessageAttachmentOut? _attachmentFor(FakeMessage m, String userId) {
    switch (m.kind) {
      case MessageKind.image:
        final url = m.imageUrl;
        if (url == null) {
          return const MessageAttachmentOut(
            status: AttachmentStatus.unavailable,
            image: null,
            observation: null,
          );
        }
        return MessageAttachmentOut(
          status: AttachmentStatus.ready,
          image: MessageImageOut(
            thumbUrl: url,
            displayUrl: url,
            width: 480,
            height: 600,
            expiresAt: backend.now.add(const Duration(minutes: 5)),
          ),
          observation: null,
        );
      case MessageKind.observationCard:
        final o = backend.observations[m.observationId];
        if (o == null || !backend.canView(o, userId)) {
          return const MessageAttachmentOut(
            status: AttachmentStatus.unavailable,
            image: null,
            observation: null,
          );
        }
        final sp = backend.species[o.speciesId ?? o.suggestedSpeciesId];
        final owner = backend.users[o.ownerId];
        final showObserver =
            owner != null &&
            owner.isActive &&
            (owner.id == userId ||
                owner.profileVisibility == ContentVisibility.public);
        return MessageAttachmentOut(
          status: AttachmentStatus.ready,
          image: null,
          observation: MessageObservationOut(
            id: o.id,
            species: sp?.toBrief(),
            categoryCode: o.categoryCode,
            observedAt: o.observedAt,
            verifiedAt: o.verifiedAt,
            media: ObservationMediaOut(
              thumbUrl: o.imageUrl,
              displayUrl: o.imageUrl,
            ),
            location: backend.locationOf(o),
            observer: showObserver ? owner.toPublic() : null,
          ),
        );
      case MessageKind.text || MessageKind.unknown:
        return null;
    }
  }

  /// `GET /messages/conversations/{conversation_id}`.
  ConversationOut getConversation(String userId, String conversationId) =>
      conversationFor(_requireMember(conversationId, userId), userId);

  /// `GET /messages/conversations/{conversation_id}/messages`.
  CursorPage<MessageOut> listMessages(
    String userId,
    String conversationId, {
    String? cursor,
    int limit = 30,
  }) {
    final c = _requireMember(conversationId, userId);
    final cleared = c.sideOf(userId).clearedThroughSeq;
    final newestFirst = c.messages
        .where((m) => m.seq > cleared)
        .toList()
        .reversed
        .toList();
    final page = fakePage(
      newestFirst,
      scope: 'messages|$conversationId|$userId|$cleared',
      cursor: cursor,
      limit: limit,
    );
    return CursorPage(
      items: [for (final m in page.items) messageFor(c, m, userId)],
      nextCursor: page.nextCursor,
    );
  }

  /// `GET .../messages/{message_id}`.
  MessageOut getMessage(
    String userId,
    String conversationId,
    String messageId,
  ) {
    final c = _requireMember(conversationId, userId);
    final m = _requireMessage(c, messageId, userId);
    return messageFor(c, m, userId);
  }

  FakeMessage _requireMessage(
    FakeConversation c,
    String messageId,
    String userId,
  ) {
    for (final m in c.messages) {
      if (m.id == messageId && m.seq > c.sideOf(userId).clearedThroughSeq) {
        return m;
      }
    }
    throw const ProblemException(status: 404, code: 'message_not_found');
  }

  /// `GET /messages/unread-count`: over conversations that are not muted.
  UnreadTotalsOut unreadTotals(String userId) {
    var conversationsWithUnread = 0;
    var messages = 0;
    for (final c in conversations.values) {
      if (!c.userIds.contains(userId) || c.sideOf(userId).muted) {
        continue;
      }
      final unread = conversationFor(c, userId).unreadCount;
      if (unread > 0) {
        conversationsWithUnread++;
        messages += unread;
      }
    }
    return UnreadTotalsOut(
      conversations: conversationsWithUnread,
      messages: messages,
    );
  }

  // ---------------------------------------------------------------- writes

  /// `POST /messages/conversations`: (existing, created).
  (ConversationOut, bool) open(String userId, String otherId) {
    if (otherId == userId) {
      throw const ProblemException(status: 422, code: 'cannot_message_self');
    }
    final other = backend.requireUserById(otherId);
    if (!other.isActive) {
      throw const ProblemException(status: 404, code: 'user_not_found');
    }
    for (final c in conversations.values) {
      if (c.userIds.contains(userId) && c.userIds.contains(otherId)) {
        return (conversationFor(c, userId), false);
      }
    }
    final c = _newConversation(userId, otherId, backend.now);
    return (conversationFor(c, userId), true);
  }

  /// `POST .../messages`: (message, created). A replay of the same
  /// `client_message_id` with the same content returns the stored message.
  (MessageOut, bool) send(
    FakeUser user,
    String conversationId,
    SendMessageRequest request,
  ) {
    final c = _requireMember(conversationId, user.id);
    final key = '$conversationId|${user.id}|${request.clientMessageId}';
    final previous = _sent[key];
    if (previous != null) {
      if (!previous.request.sameContentAs(request)) {
        throw const ProblemException(
          status: 409,
          code: 'client_message_id_conflict',
        );
      }
      final stored = c.messages.firstWhere((m) => m.id == previous.messageId);
      return (messageFor(c, stored, user.id), false);
    }
    final other = backend.users[c.otherOf(user.id)];
    if (other == null || !other.isActive) {
      throw const ProblemException(status: 403, code: 'messaging_not_allowed');
    }
    final body = request.body;
    if (body != null && body.length > SendMessageRequest.maxBodyLength) {
      throw const ProblemException(
        status: 422,
        code: 'request_validation_failed',
      );
    }
    String? imageUrl;
    switch (request.kind) {
      case MessageKind.text:
        if (body == null || body.trim().isEmpty) {
          throw const ProblemException(
            status: 422,
            code: 'request_validation_failed',
          );
        }
      case MessageKind.image:
        imageUrl = backend.consumeMedia(
          user,
          request.mediaId ?? '',
          UploadPurpose.message,
        );
      case MessageKind.observationCard:
        backend.requireVisibleObservation(request.observationId ?? '', user.id);
      case MessageKind.unknown:
        throw const ProblemException(
          status: 422,
          code: 'request_validation_failed',
        );
    }
    final message = _append(
      c,
      user.id,
      request.kind,
      at: backend.now,
      body: body,
      imageUrl: imageUrl,
      observationId: request.observationId,
      clientMessageId: request.clientMessageId,
    );
    _sent[key] = _SentRecord(request, message.id);
    if (backend.userIdsByKey.containsValue(other.id)) {
      _replies
        ..add(
          _ScheduledReply(
            due: backend.now.add(readDelay),
            conversationId: c.id,
            senderId: other.id,
            readUpTo: message.seq,
          ),
        )
        ..add(
          _ScheduledReply(
            due: backend.now.add(replyDelay),
            conversationId: c.id,
            senderId: other.id,
            text: _replyTexts[_replyCounter++ % _replyTexts.length],
          ),
        );
    }
    return (messageFor(c, message, user.id), true);
  }

  /// `DELETE .../messages/{message_id}` (own messages only).
  void deleteMessage(String userId, String conversationId, String messageId) {
    final c = _requireMember(conversationId, userId);
    final m = _requireMessage(c, messageId, userId);
    if (m.senderId != userId) {
      throw const ProblemException(status: 403, code: 'not_message_sender');
    }
    if (m.deleted) {
      return;
    }
    m.deleted = true;
    for (final id in c.userIds) {
      _record(_LogEntry(id, 'message', c.id, messageId: m.id));
    }
  }

  /// `POST .../read`.
  ReadStateOut markRead(String userId, String conversationId, int upToSeq) {
    if (upToSeq < 0) {
      throw const ProblemException(
        status: 422,
        code: 'request_validation_failed',
      );
    }
    final c = _requireMember(conversationId, userId);
    _markRead(c, userId, upToSeq);
    final side = c.sideOf(userId);
    return ReadStateOut(
      lastReadSeq: side.lastReadSeq,
      unreadCount: conversationFor(c, userId).unreadCount,
    );
  }

  void _markRead(FakeConversation c, String userId, int upToSeq) {
    final side = c.sideOf(userId);
    final target = upToSeq > c.lastSeq ? c.lastSeq : upToSeq;
    if (target <= side.lastReadSeq) {
      return;
    }
    side.lastReadSeq = target;
    for (final id in c.userIds) {
      _record(_LogEntry(id, 'read', c.id));
    }
  }

  /// `PATCH /messages/conversations/{conversation_id}`.
  ConversationOut update(
    String userId,
    String conversationId,
    UpdateConversationRequest update,
  ) {
    final c = _requireMember(conversationId, userId);
    if (update.isMuted == null && update.isArchived == null) {
      throw const ProblemException(status: 422, code: 'empty_update');
    }
    final side = c.sideOf(userId);
    side
      ..muted = update.isMuted ?? side.muted
      ..archived = update.isArchived ?? side.archived;
    _record(_LogEntry(userId, 'conversation', c.id));
    return conversationFor(c, userId);
  }

  /// `DELETE /messages/conversations/{conversation_id}`.
  void clear(String userId, String conversationId) {
    final c = _requireMember(conversationId, userId);
    final side = c.sideOf(userId)..clearedThroughSeq = c.lastSeq;
    if (side.lastReadSeq < c.lastSeq) {
      side.lastReadSeq = c.lastSeq;
    }
    _record(_LogEntry(userId, 'conversation', c.id));
  }

  // ---------------------------------------------------------------- sync

  /// Calls [listener] after every new sync log entry and after a reseed
  /// (the fake WebSocket delivers from there).
  void addLogListener(void Function() listener) => _logListeners.add(listener);

  /// Removes a listener added with [addLogListener].
  void removeLogListener(void Function() listener) =>
      _logListeners.remove(listener);

  void _record(_LogEntry entry) {
    _log.add(entry);
    _notifyLog();
  }

  void _notifyLog() {
    for (final listener in List.of(_logListeners)) {
      listener();
    }
  }

  String _syncScope(String userId) => 'messages-sync|$userId';

  /// `GET /messages/sync`.
  SyncPage sync(String userId, {String? cursor, int limit = 100}) {
    if (limit < 1 || limit > 100) {
      throw const ProblemException(
        status: 422,
        code: 'request_validation_failed',
      );
    }
    final scope = _syncScope(userId);
    if (cursor == null) {
      return SyncPage(
        items: const [],
        cursor: encodeFakeCursor(scope, _log.length),
        hasMore: false,
      );
    }
    var index = decodeFakeCursor(cursor, scope);
    if (index > _log.length) {
      throw const ProblemException(status: 410, code: 'sync_cursor_expired');
    }
    final items = <SyncItem>[];
    while (index < _log.length && items.length < limit) {
      final entry = _log[index++];
      if (entry.userId == userId) {
        items.add(_render(entry, userId));
      }
    }
    final hasMore = _log.skip(index).any((e) => e.userId == userId);
    return SyncPage(
      items: items,
      cursor: encodeFakeCursor(scope, index),
      hasMore: hasMore,
    );
  }

  SyncItem _render(_LogEntry entry, String userId) {
    final c = conversations[entry.conversationId];
    if (c == null) {
      return SyncConversationItem(entry.conversationId, null);
    }
    switch (entry.type) {
      case 'message':
        final m = c.messages.firstWhere((m) => m.id == entry.messageId);
        return SyncMessageItem(c.id, messageFor(c, m, userId));
      case 'read':
        final view = conversationFor(c, userId);
        return SyncReadItem(
          c.id,
          lastReadSeq: view.lastReadSeq,
          unreadCount: view.unreadCount,
          counterpartLastReadSeq: view.counterpartLastReadSeq,
        );
      default:
        return SyncConversationItem(c.id, conversationFor(c, userId));
    }
  }
}

/// A fake conversation between two users.
final class FakeConversation {
  /// Creates a conversation.
  FakeConversation({
    required this.id,
    required this.createdBy,
    required this.userIds,
    required this.createdAt,
  });

  /// `id`.
  final String id;

  /// The user who opened it.
  final String createdBy;

  /// Both participants.
  final List<String> userIds;

  /// `created_at`.
  final DateTime createdAt;

  /// Messages in `seq` order.
  final List<FakeMessage> messages = [];

  final Map<String, FakeConversationSide> _sides = {};

  /// The highest `seq`.
  int get lastSeq => messages.isEmpty ? 0 : messages.last.seq;

  /// Per-user state of [userId].
  FakeConversationSide sideOf(String userId) =>
      _sides.putIfAbsent(userId, FakeConversationSide.new);

  /// The other participant.
  String otherOf(String userId) =>
      userIds.first == userId ? userIds.last : userIds.first;
}

/// One participant's view of a conversation.
final class FakeConversationSide {
  /// Read marker.
  int lastReadSeq = 0;

  /// Mute flag.
  bool muted = false;

  /// Archive flag.
  bool archived = false;

  /// History cleared up to this `seq`.
  int clearedThroughSeq = 0;
}

/// A fake message.
final class FakeMessage {
  /// Creates a message.
  FakeMessage({
    required this.id,
    required this.seq,
    required this.senderId,
    required this.kind,
    required this.createdAt,
    this.body,
    this.imageUrl,
    this.observationId,
    this.clientMessageId,
  });

  /// `id`.
  final String id;

  /// `seq`.
  final int seq;

  /// Sender user id.
  final String senderId;

  /// `kind`.
  final MessageKind kind;

  /// `created_at`.
  final DateTime createdAt;

  /// Text, caption or comment.
  final String? body;

  /// Published photo (fixture asset URL).
  final String? imageUrl;

  /// Shared observation.
  final String? observationId;

  /// `client_message_id` of the sender.
  final String? clientMessageId;

  /// Deleted by its sender.
  bool deleted = false;
}

final class _LogEntry {
  _LogEntry(this.userId, this.type, this.conversationId, {this.messageId});

  final String userId;
  final String type;
  final String conversationId;
  final String? messageId;
}

final class _SentRecord {
  _SentRecord(this.request, this.messageId);

  final SendMessageRequest request;
  final String messageId;
}

final class _ScheduledReply {
  _ScheduledReply({
    required this.due,
    required this.conversationId,
    required this.senderId,
    this.text,
    this.readUpTo = 0,
  });

  final DateTime due;
  final String conversationId;
  final String senderId;
  final String? text;
  final int readUpTo;
}
