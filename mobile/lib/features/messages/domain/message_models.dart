/// Direct message DTOs (`openapi_phase4.json`, API_NOTES_PHASE4.md 6).
///
/// Message texts and images are never logged or cached on disk.
library;

import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/user.dart';

/// `MessageKind`.
enum MessageKind {
  /// A text message.
  text('text'),

  /// A photo (`media_id` of a `message` upload) with an optional caption.
  image('image'),

  /// A shared observation with an optional comment.
  observationCard('observation_card'),

  /// A value this app version does not know.
  unknown('unknown');

  const MessageKind(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a wire value.
  static MessageKind fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `MessageAttachmentOut.status`.
enum AttachmentStatus {
  /// The photo or observation can be shown.
  ready('ready'),

  /// The attachment is gone or no longer visible; show a neutral box.
  unavailable('unavailable'),

  /// A value this app version does not know.
  unknown('unknown');

  const AttachmentStatus(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a wire value.
  static AttachmentStatus fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `MessageImageOut`: presigned derivatives of a message photo.
final class MessageImageOut {
  /// Creates an image.
  const MessageImageOut({
    required this.thumbUrl,
    required this.displayUrl,
    required this.width,
    required this.height,
    required this.expiresAt,
  });

  /// Parses a `MessageImageOut` document.
  factory MessageImageOut.fromJson(Map<String, Object?> json) =>
      MessageImageOut(
        thumbUrl: json.strOrNull('thumb_url'),
        displayUrl: json.strOrNull('display_url'),
        width: json.integerOrNull('width'),
        height: json.integerOrNull('height'),
        expiresAt: json.timeOrNull('expires_at'),
      );

  /// `thumb_url`.
  final String? thumbUrl;

  /// `display_url`.
  final String? displayUrl;

  /// `width`.
  final int? width;

  /// `height`.
  final int? height;

  /// `expires_at` of the presigned URLs.
  final DateTime? expiresAt;

  /// The JSON document (fakes and tests).
  Map<String, Object?> toJson() => {
    'thumb_url': thumbUrl,
    'display_url': displayUrl,
    'width': width,
    'height': height,
    'expires_at': expiresAt == null ? null : utcIso(expiresAt!),
  };
}

/// `MessageObservationOut`: a shared observation as the viewer may see it.
///
/// [location] is never rendered by the messages feature (no map in a
/// bubble, never coordinates as text).
final class MessageObservationOut {
  /// Creates a shared observation.
  const MessageObservationOut({
    required this.id,
    required this.species,
    required this.categoryCode,
    required this.observedAt,
    required this.verifiedAt,
    required this.media,
    required this.location,
    required this.observer,
  });

  /// Parses a `MessageObservationOut` document.
  factory MessageObservationOut.fromJson(Map<String, Object?> json) =>
      MessageObservationOut(
        id: json.str('id'),
        species: json['species'] == null
            ? null
            : ObservationSpeciesOut.fromJson(json.obj('species')),
        categoryCode: json.strOrNull('category_code'),
        observedAt: json.time('observed_at'),
        verifiedAt: json.timeOrNull('verified_at'),
        media: ObservationMediaOut.fromJson(json.obj('media')),
        location: ObservationLocationOut.fromJson(json.obj('location')),
        observer: PublicUserOut.fromJsonOrNull(json['observer']),
      );

  /// `id`.
  final String id;

  /// `species`.
  final ObservationSpeciesOut? species;

  /// `category_code`.
  final String? categoryCode;

  /// `observed_at`.
  final DateTime observedAt;

  /// `verified_at`.
  final DateTime? verifiedAt;

  /// `media`.
  final ObservationMediaOut media;

  /// `location` (public representation; not shown in messages).
  final ObservationLocationOut location;

  /// `observer`.
  final PublicUserOut? observer;

  /// The JSON document (fakes and tests).
  Map<String, Object?> toJson() => {
    'id': id,
    'species': species?.toJson(),
    'category_code': categoryCode,
    'observed_at': utcIso(observedAt),
    'verified_at': verifiedAt == null ? null : utcIso(verifiedAt!),
    'media': media.toJson(),
    'location': location.toJson(),
    'observer': observer?.toJson(),
  };
}

/// `MessageAttachmentOut`.
final class MessageAttachmentOut {
  /// Creates an attachment.
  const MessageAttachmentOut({
    required this.status,
    required this.image,
    required this.observation,
  });

  /// Parses a `MessageAttachmentOut` document.
  factory MessageAttachmentOut.fromJson(Map<String, Object?> json) =>
      MessageAttachmentOut(
        status: AttachmentStatus.fromWire(json.strOrNull('status')),
        image: json['image'] == null
            ? null
            : MessageImageOut.fromJson(json.obj('image')),
        observation: json['observation'] == null
            ? null
            : MessageObservationOut.fromJson(json.obj('observation')),
      );

  /// `status`.
  final AttachmentStatus status;

  /// `image`.
  final MessageImageOut? image;

  /// `observation`.
  final MessageObservationOut? observation;

  /// Whether the attachment can be shown.
  bool get isReady => status == AttachmentStatus.ready;

  /// The JSON document (fakes and tests).
  Map<String, Object?> toJson() => {
    'status': status.wire,
    'image': image?.toJson(),
    'observation': observation?.toJson(),
  };
}

/// `MessageOut`: one message as the viewer sees it.
final class MessageOut {
  /// Creates a message.
  const MessageOut({
    required this.id,
    required this.conversationId,
    required this.seq,
    required this.kind,
    required this.isMine,
    required this.clientMessageId,
    required this.body,
    required this.attachment,
    required this.deleted,
    required this.createdAt,
  });

  /// Parses a `MessageOut` document.
  factory MessageOut.fromJson(Map<String, Object?> json) => MessageOut(
    id: json.str('id'),
    conversationId: json.str('conversation_id'),
    seq: json.integer('seq'),
    kind: MessageKind.fromWire(json.strOrNull('kind')),
    isMine: json.boolean('is_mine'),
    clientMessageId: json.strOrNull('client_message_id'),
    body: json.strOrNull('body'),
    attachment: json['attachment'] == null
        ? null
        : MessageAttachmentOut.fromJson(json.obj('attachment')),
    deleted: json.boolean('deleted'),
    createdAt: json.time('created_at'),
  );

  /// `id`.
  final String id;

  /// `conversation_id`.
  final String conversationId;

  /// `seq`: the position in the conversation (history is ordered by it).
  final int seq;

  /// `kind`.
  final MessageKind kind;

  /// `is_mine`.
  final bool isMine;

  /// `client_message_id` (only shown to the sender).
  final String? clientMessageId;

  /// `body`: text, caption or comment; `null` when deleted.
  final String? body;

  /// `attachment`.
  final MessageAttachmentOut? attachment;

  /// `deleted`: the message stays without content.
  final bool deleted;

  /// `created_at`.
  final DateTime createdAt;

  /// This message after a deletion (no body, no attachment).
  MessageOut asDeleted() => MessageOut(
    id: id,
    conversationId: conversationId,
    seq: seq,
    kind: kind,
    isMine: isMine,
    clientMessageId: clientMessageId,
    body: null,
    attachment: null,
    deleted: true,
    createdAt: createdAt,
  );

  /// The JSON document (fakes and tests).
  Map<String, Object?> toJson() => {
    'id': id,
    'conversation_id': conversationId,
    'seq': seq,
    'kind': kind.wire,
    'is_mine': isMine,
    'client_message_id': clientMessageId,
    'body': body,
    'attachment': attachment?.toJson(),
    'deleted': deleted,
    'created_at': utcIso(createdAt),
  };
}

/// `ConversationOut`: a conversation from the viewer's side.
final class ConversationOut {
  /// Creates a conversation.
  const ConversationOut({
    required this.id,
    required this.counterpart,
    required this.canSend,
    required this.isMuted,
    required this.isArchived,
    required this.unreadCount,
    required this.lastReadSeq,
    required this.counterpartLastReadSeq,
    required this.clearedThroughSeq,
    required this.lastSeq,
    required this.lastMessage,
    required this.lastMessageAt,
    required this.createdAt,
  });

  /// Parses a `ConversationOut` document.
  factory ConversationOut.fromJson(Map<String, Object?> json) =>
      ConversationOut(
        id: json.str('id'),
        counterpart: PublicUserOut.fromJsonOrNull(json['counterpart']),
        canSend: json.boolean('can_send'),
        isMuted: json.boolean('is_muted'),
        isArchived: json.boolean('is_archived'),
        unreadCount: json.integer('unread_count'),
        lastReadSeq: json.integer('last_read_seq'),
        counterpartLastReadSeq: json.integerOrNull('counterpart_last_read_seq'),
        clearedThroughSeq: json.integer('cleared_through_seq'),
        lastSeq: json.integer('last_seq'),
        lastMessage: json['last_message'] == null
            ? null
            : MessageOut.fromJson(json.obj('last_message')),
        lastMessageAt: json.timeOrNull('last_message_at'),
        createdAt: json.time('created_at'),
      );

  /// `id`.
  final String id;

  /// `counterpart` (`null` for deleted, frozen, banned or blocked users).
  final PublicUserOut? counterpart;

  /// `can_send`: when false hide the composer.
  final bool canSend;

  /// `is_muted`.
  final bool isMuted;

  /// `is_archived`.
  final bool isArchived;

  /// `unread_count`.
  final int unreadCount;

  /// `last_read_seq` (the viewer's read marker).
  final int lastReadSeq;

  /// `counterpart_last_read_seq` (read receipts of own messages).
  final int? counterpartLastReadSeq;

  /// `cleared_through_seq`.
  final int clearedThroughSeq;

  /// `last_seq`.
  final int lastSeq;

  /// `last_message`.
  final MessageOut? lastMessage;

  /// `last_message_at`.
  final DateTime? lastMessageAt;

  /// `created_at`.
  final DateTime createdAt;

  /// Copies the conversation with the given fields replaced.
  ConversationOut copyWith({
    bool? isMuted,
    bool? isArchived,
    int? unreadCount,
    int? lastReadSeq,
    int? counterpartLastReadSeq,
    int? lastSeq,
    MessageOut? lastMessage,
    DateTime? lastMessageAt,
  }) => ConversationOut(
    id: id,
    counterpart: counterpart,
    canSend: canSend,
    isMuted: isMuted ?? this.isMuted,
    isArchived: isArchived ?? this.isArchived,
    unreadCount: unreadCount ?? this.unreadCount,
    lastReadSeq: lastReadSeq ?? this.lastReadSeq,
    counterpartLastReadSeq:
        counterpartLastReadSeq ?? this.counterpartLastReadSeq,
    clearedThroughSeq: clearedThroughSeq,
    lastSeq: lastSeq ?? this.lastSeq,
    lastMessage: lastMessage ?? this.lastMessage,
    lastMessageAt: lastMessageAt ?? this.lastMessageAt,
    createdAt: createdAt,
  );

  /// The JSON document (fakes and tests).
  Map<String, Object?> toJson() => {
    'id': id,
    'counterpart': counterpart?.toJson(),
    'can_send': canSend,
    'is_muted': isMuted,
    'is_archived': isArchived,
    'unread_count': unreadCount,
    'last_read_seq': lastReadSeq,
    'counterpart_last_read_seq': counterpartLastReadSeq,
    'cleared_through_seq': clearedThroughSeq,
    'last_seq': lastSeq,
    'last_message': lastMessage?.toJson(),
    'last_message_at': lastMessageAt == null ? null : utcIso(lastMessageAt!),
    'created_at': utcIso(createdAt),
  };
}

/// `ConversationPage`: one inbox page plus a sync cursor taken before it.
final class ConversationPage {
  /// Creates a page.
  const ConversationPage({
    required this.items,
    required this.nextCursor,
    required this.syncCursor,
  });

  /// Parses a `ConversationPage` document.
  factory ConversationPage.fromJson(Map<String, Object?> json) =>
      ConversationPage(
        items: json.list('items', ConversationOut.fromJson),
        nextCursor: json.strOrNull('next_cursor'),
        syncCursor: json.str('sync_cursor'),
      );

  /// `items`, newest activity first.
  final List<ConversationOut> items;

  /// `next_cursor`.
  final String? nextCursor;

  /// `sync_cursor` (opaque; never persisted).
  final String syncCursor;
}

/// `ReadStateOut`.
final class ReadStateOut {
  /// Creates a read state.
  const ReadStateOut({required this.lastReadSeq, required this.unreadCount});

  /// Parses a `ReadStateOut` document.
  factory ReadStateOut.fromJson(Map<String, Object?> json) => ReadStateOut(
    lastReadSeq: json.integer('last_read_seq'),
    unreadCount: json.integer('unread_count'),
  );

  /// `last_read_seq`.
  final int lastReadSeq;

  /// `unread_count`.
  final int unreadCount;
}

/// `UnreadTotalsOut`: unread totals over conversations that are not muted.
final class UnreadTotalsOut {
  /// Creates totals.
  const UnreadTotalsOut({required this.conversations, required this.messages});

  /// Parses an `UnreadTotalsOut` document.
  factory UnreadTotalsOut.fromJson(Map<String, Object?> json) =>
      UnreadTotalsOut(
        conversations: json.integer('conversations'),
        messages: json.integer('messages'),
      );

  /// `conversations`.
  final int conversations;

  /// `messages`.
  final int messages;
}

/// One item of `SyncPage.items` (discriminated by `type`).
sealed class SyncItem {
  const SyncItem(this.conversationId);

  /// Parses an item; unknown types become [SyncUnknownItem].
  factory SyncItem.fromJson(Map<String, Object?> json) {
    final conversationId = json.str('conversation_id');
    switch (json.strOrNull('type')) {
      case 'message':
        return SyncMessageItem(
          conversationId,
          MessageOut.fromJson(json.obj('message')),
        );
      case 'read':
        return SyncReadItem(
          conversationId,
          lastReadSeq: json.integer('last_read_seq'),
          unreadCount: json.integer('unread_count'),
          counterpartLastReadSeq: json.integerOrNull(
            'counterpart_last_read_seq',
          ),
        );
      case 'conversation':
        return SyncConversationItem(
          conversationId,
          json['conversation'] == null
              ? null
              : ConversationOut.fromJson(json.obj('conversation')),
        );
      default:
        return SyncUnknownItem(conversationId);
    }
  }

  /// `conversation_id`.
  final String conversationId;
}

/// `SyncMessageItemOut`: a message was sent, deleted or removed.
final class SyncMessageItem extends SyncItem {
  /// Creates the item.
  const SyncMessageItem(super.conversationId, this.message);

  /// The current state of the message.
  final MessageOut message;
}

/// `SyncReadItemOut`: a read marker moved.
final class SyncReadItem extends SyncItem {
  /// Creates the item.
  const SyncReadItem(
    super.conversationId, {
    required this.lastReadSeq,
    required this.unreadCount,
    required this.counterpartLastReadSeq,
  });

  /// `last_read_seq`.
  final int lastReadSeq;

  /// `unread_count`.
  final int unreadCount;

  /// `counterpart_last_read_seq`.
  final int? counterpartLastReadSeq;
}

/// `SyncConversationItemOut`: the conversation changed; `null` when gone.
final class SyncConversationItem extends SyncItem {
  /// Creates the item.
  const SyncConversationItem(super.conversationId, this.conversation);

  /// The new state, or `null` when the conversation is gone.
  final ConversationOut? conversation;
}

/// An item type this app version does not know (ignored).
final class SyncUnknownItem extends SyncItem {
  /// Creates the item.
  const SyncUnknownItem(super.conversationId);
}

/// `SyncPage`: items after the request cursor and the cursor after them.
final class SyncPage {
  /// Creates a page.
  const SyncPage({
    required this.items,
    required this.cursor,
    required this.hasMore,
  });

  /// Parses a `SyncPage` document.
  factory SyncPage.fromJson(Map<String, Object?> json) => SyncPage(
    items: json.list('items', SyncItem.fromJson),
    cursor: json.str('cursor'),
    hasMore: json.boolean('has_more'),
  );

  /// `items` in order.
  final List<SyncItem> items;

  /// `cursor` to send next (opaque; never persisted).
  final String cursor;

  /// `has_more`: keep calling.
  final bool hasMore;
}

/// `SendMessageRequest`. Fields not used by [kind] are left out.
final class SendMessageRequest {
  /// A text message.
  const SendMessageRequest.text({
    required this.clientMessageId,
    required String this.body,
  }) : kind = MessageKind.text,
       mediaId = null,
       observationId = null;

  /// A photo with an optional caption.
  const SendMessageRequest.image({
    required this.clientMessageId,
    required String this.mediaId,
    this.body,
  }) : kind = MessageKind.image,
       observationId = null;

  /// A shared observation with an optional comment.
  const SendMessageRequest.observation({
    required this.clientMessageId,
    required String this.observationId,
    this.body,
  }) : kind = MessageKind.observationCard,
       mediaId = null;

  /// `client_message_id` (uuid v4; the same on every retry).
  final String clientMessageId;

  /// `kind`.
  final MessageKind kind;

  /// `body` (at most [maxBodyLength] characters).
  final String? body;

  /// `media_id`.
  final String? mediaId;

  /// `observation_id`.
  final String? observationId;

  /// Longest accepted body.
  static const int maxBodyLength = 4000;

  /// The request body.
  Map<String, Object?> toJson() => {
    'client_message_id': clientMessageId,
    'kind': kind.wire,
    if (body != null) 'body': body,
    if (mediaId != null) 'media_id': mediaId,
    if (observationId != null) 'observation_id': observationId,
  };

  /// Whether [other] carries the same content (an idempotent replay).
  bool sameContentAs(SendMessageRequest other) =>
      kind == other.kind &&
      body == other.body &&
      mediaId == other.mediaId &&
      observationId == other.observationId;
}

/// `UpdateConversationRequest`: at least one field.
final class UpdateConversationRequest {
  /// Creates the request.
  const UpdateConversationRequest({this.isMuted, this.isArchived})
    : assert(isMuted != null || isArchived != null, 'empty update');

  /// `is_muted`.
  final bool? isMuted;

  /// `is_archived`.
  final bool? isArchived;

  /// The request body.
  Map<String, Object?> toJson() => {
    if (isMuted != null) 'is_muted': isMuted,
    if (isArchived != null) 'is_archived': isArchived,
  };
}
