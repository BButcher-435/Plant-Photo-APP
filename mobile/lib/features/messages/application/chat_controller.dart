/// State and actions of one open conversation.
library;

import 'dart:async';
import 'dart:io';
import 'dart:math';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/media/temporary_files.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/features/messages/application/messages_sync.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/messages/domain/messages_repository.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// A fresh uuid v4 for `client_message_id`.
String newClientMessageId([Random? random]) {
  final rng = random ?? Random.secure();
  final bytes = List<int>.generate(16, (_) => rng.nextInt(256));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  final hex = bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();
  return '${hex.substring(0, 8)}-${hex.substring(8, 12)}-'
      '${hex.substring(12, 16)}-${hex.substring(16, 20)}-${hex.substring(20)}';
}

/// Delivery state of an outgoing message that has no server answer yet.
enum PendingStatus {
  /// The request is running ("gönderiliyor").
  sending,

  /// The request failed; retry sends the same `client_message_id`.
  failed,
}

/// An outgoing message shown before the server's `MessageOut` arrives.
@immutable
final class PendingMessage {
  /// Creates a pending message.
  const PendingMessage({
    required this.clientMessageId,
    required this.kind,
    required this.status,
    this.body,
    this.localImage,
    this.mediaId,
    this.observation,
    this.error,
  });

  /// The id the server deduplicates on (kept for every retry).
  final String clientMessageId;

  /// `kind`.
  final MessageKind kind;

  /// Sending or failed.
  final PendingStatus status;

  /// Text, caption or comment.
  final String? body;

  /// The picked photo (memory preview only; never cached elsewhere).
  final File? localImage;

  /// The uploaded media id once the upload finished (reused on retry).
  final String? mediaId;

  /// The shared observation.
  final ObservationOut? observation;

  /// The last failure.
  final Object? error;

  /// Copies the message.
  PendingMessage copyWith({
    PendingStatus? status,
    String? mediaId,
    bool clearMediaId = false,
    Object? error,
  }) => PendingMessage(
    clientMessageId: clientMessageId,
    kind: kind,
    status: status ?? this.status,
    body: body,
    localImage: localImage,
    mediaId: clearMediaId ? null : (mediaId ?? this.mediaId),
    observation: observation,
    error: error,
  );
}

/// The state of an open chat.
@immutable
final class ChatState {
  /// Creates a state.
  const ChatState({
    this.conversation,
    this.messages = const [],
    this.pending = const [],
    this.nextCursor,
    this.hasLoaded = false,
    this.isLoadingMore = false,
    this.gone = false,
    this.firstError,
    this.moreError,
  });

  /// The conversation (`null` before the first load).
  final ConversationOut? conversation;

  /// Server messages, newest first (by `seq`).
  final List<MessageOut> messages;

  /// Outgoing messages without a server answer, newest first.
  final List<PendingMessage> pending;

  /// Cursor of older history.
  final String? nextCursor;

  /// Whether the first load finished.
  final bool hasLoaded;

  /// Older history is loading.
  final bool isLoadingMore;

  /// The conversation no longer exists for the viewer.
  final bool gone;

  /// The first load failed.
  final Object? firstError;

  /// Loading older history failed.
  final Object? moreError;

  /// Whether older history exists.
  bool get hasMore => hasLoaded && nextCursor != null;

  /// Copies the state.
  ChatState copyWith({
    ConversationOut? conversation,
    List<MessageOut>? messages,
    List<PendingMessage>? pending,
    String? nextCursor,
    bool clearCursor = false,
    bool? hasLoaded,
    bool? isLoadingMore,
    bool? gone,
    Object? firstError,
    bool clearFirstError = false,
    Object? moreError,
    bool clearMoreError = false,
  }) => ChatState(
    conversation: conversation ?? this.conversation,
    messages: messages ?? this.messages,
    pending: pending ?? this.pending,
    nextCursor: clearCursor ? null : (nextCursor ?? this.nextCursor),
    hasLoaded: hasLoaded ?? this.hasLoaded,
    isLoadingMore: isLoadingMore ?? this.isLoadingMore,
    gone: gone ?? this.gone,
    firstError: clearFirstError ? null : (firstError ?? this.firstError),
    moreError: clearMoreError ? null : (moreError ?? this.moreError),
  );
}

/// Inserts or replaces [message] in [messages] (newest first by `seq`).
List<MessageOut> upsertMessage(List<MessageOut> messages, MessageOut message) {
  final result = [
    for (final m in messages)
      if (m.id != message.id) m,
    message,
  ]..sort((a, b) => b.seq.compareTo(a.seq));
  return result;
}

/// Whether a send failure should keep the bubble for a retry with the same
/// `client_message_id` (transient) rather than drop it.
bool isTransientSendError(Object error) =>
    error is NetworkException ||
    error is ApiTimeoutException ||
    (error is ProblemException && (error.status >= 500 || error.status == 429));

/// The open chat of one conversation: history paging, optimistic sends,
/// read markers, sync updates, mute, archive, clear and delete.
class ChatController extends Notifier<ChatState> {
  /// Creates the controller for [conversationId].
  ChatController(this.conversationId);

  /// The conversation.
  final String conversationId;

  MessagesRepository get _repo => ref.read(messagesRepositoryProvider);
  late MessagesSyncController _sync;
  StreamSubscription<MessagesSyncEvent>? _subscription;
  int _generation = 0;
  bool _marking = false;
  final Set<String> _refreshed = {};

  /// Picked photos of image messages not sent yet (temporary copies).
  final Map<String, File> _localImages = {};
  late TemporaryFiles _temporaryFiles;

  @override
  ChatState build() {
    _sync = ref.watch(messagesSyncProvider);
    _temporaryFiles = ref.read(temporaryFilesProvider);
    final owner = Object();
    _sync.hold(owner, fast: true);
    _subscription = _sync.events.listen(_onSync);
    ref.onDispose(() {
      _sync.release(owner);
      unawaited(_subscription?.cancel());
      _subscription = null;
      // Unsent photos go with the chat (their pending bubbles are gone).
      final images = [..._localImages.values];
      _localImages.clear();
      unawaited(_temporaryFiles.delete(images));
    });
    final generation = ++_generation;
    unawaited(_load(generation));
    return const ChatState();
  }

  Future<void> _load(int generation) async {
    try {
      try {
        await _sync.ensureCursor();
      } on ApiException catch (e) {
        _sync.lastError = e;
      }
      final conversation = await _repo.getConversation(conversationId);
      final page = await _repo.listMessages(conversationId);
      if (!ref.mounted || generation != _generation) {
        return;
      }
      state = state.copyWith(
        conversation: conversation,
        messages: [...page.items]..sort((a, b) => b.seq.compareTo(a.seq)),
        nextCursor: page.nextCursor,
        clearCursor: page.nextCursor == null,
        hasLoaded: true,
        clearFirstError: true,
      );
      await markRead();
    } on ProblemException catch (e) {
      if (!ref.mounted || generation != _generation) {
        return;
      }
      if (e.status == 404) {
        state = state.copyWith(gone: true, hasLoaded: true);
      } else {
        state = state.copyWith(firstError: e);
      }
    } on ApiException catch (e) {
      if (!ref.mounted || generation != _generation) {
        return;
      }
      state = state.copyWith(firstError: e);
    }
  }

  /// Repeats the first load.
  Future<void> retry() async {
    final generation = ++_generation;
    state = const ChatState();
    await _load(generation);
  }

  /// Loads older history.
  Future<void> loadMore() async {
    final current = state;
    if (!current.hasMore || current.isLoadingMore) {
      return;
    }
    final generation = _generation;
    state = current.copyWith(isLoadingMore: true, clearMoreError: true);
    try {
      final page = await _repo.listMessages(
        conversationId,
        cursor: current.nextCursor,
      );
      if (!ref.mounted || generation != _generation) {
        return;
      }
      var messages = state.messages;
      for (final m in page.items) {
        messages = upsertMessage(messages, m);
      }
      state = state.copyWith(
        messages: messages,
        nextCursor: page.nextCursor,
        clearCursor: page.nextCursor == null,
        isLoadingMore: false,
      );
    } on ApiException catch (e) {
      if (!ref.mounted || generation != _generation) {
        return;
      }
      state = state.copyWith(isLoadingMore: false, moreError: e);
    }
  }

  /// Marks everything loaded as read (`POST .../read`) when needed.
  Future<void> markRead() async {
    final conversation = state.conversation;
    if (conversation == null || _marking) {
      return;
    }
    var newest = 0;
    for (final m in state.messages) {
      if (m.seq > newest) {
        newest = m.seq;
      }
    }
    if (newest <= conversation.lastReadSeq) {
      return;
    }
    _marking = true;
    try {
      final read = await _repo.markRead(conversationId, newest);
      if (!ref.mounted) {
        return;
      }
      final latest = state.conversation ?? conversation;
      state = state.copyWith(
        conversation: latest.copyWith(
          lastReadSeq: read.lastReadSeq,
          unreadCount: read.unreadCount,
        ),
      );
      await _sync.refreshUnread();
    } on ApiException catch (e) {
      _sync.lastError = e;
    } finally {
      _marking = false;
    }
  }

  // ---------------------------------------------------------------- sending

  /// Sends a text message optimistically.
  Future<void> sendText(String text) => _start(
    PendingMessage(
      clientMessageId: newClientMessageId(),
      kind: MessageKind.text,
      status: PendingStatus.sending,
      body: text,
    ),
  );

  /// Uploads [file] (purpose `message`) and sends it as a photo message.
  /// [file] is a temporary copy: it is deleted once the message is sent or
  /// discarded, or when the chat closes.
  Future<void> sendImage(File file, {String? caption}) {
    final clientMessageId = newClientMessageId();
    _localImages[clientMessageId] = file;
    return _start(
      PendingMessage(
        clientMessageId: clientMessageId,
        kind: MessageKind.image,
        status: PendingStatus.sending,
        body: caption,
        localImage: file,
      ),
    );
  }

  void _releaseLocalImage(String clientMessageId) {
    final file = _localImages.remove(clientMessageId);
    if (file != null) {
      unawaited(_temporaryFiles.delete([file]));
    }
  }

  /// Shares an own [observation] as an observation card.
  Future<void> sendObservation(ObservationOut observation, {String? comment}) =>
      _start(
        PendingMessage(
          clientMessageId: newClientMessageId(),
          kind: MessageKind.observationCard,
          status: PendingStatus.sending,
          body: comment,
          observation: observation,
        ),
      );

  /// Sends a failed message again with the same `client_message_id`.
  Future<void> retrySend(String clientMessageId) async {
    final existing = _pendingById(clientMessageId);
    if (existing == null || existing.status == PendingStatus.sending) {
      return;
    }
    final sending = existing.copyWith(status: PendingStatus.sending);
    _replacePending(sending);
    await _deliver(sending);
  }

  /// Drops a failed message.
  void discardPending(String clientMessageId) {
    _releaseLocalImage(clientMessageId);
    state = state.copyWith(
      pending: [
        for (final p in state.pending)
          if (p.clientMessageId != clientMessageId) p,
      ],
    );
  }

  Future<void> _start(PendingMessage message) async {
    state = state.copyWith(pending: [message, ...state.pending]);
    await _deliver(message);
  }

  PendingMessage? _pendingById(String clientMessageId) {
    for (final p in state.pending) {
      if (p.clientMessageId == clientMessageId) {
        return p;
      }
    }
    return null;
  }

  void _replacePending(PendingMessage message) {
    state = state.copyWith(
      pending: [
        for (final p in state.pending)
          p.clientMessageId == message.clientMessageId ? message : p,
      ],
    );
  }

  Future<void> _deliver(PendingMessage message) async {
    var current = message;
    try {
      final SendMessageRequest request;
      switch (current.kind) {
        case MessageKind.image:
          var mediaId = current.mediaId;
          if (mediaId == null) {
            final photo = current.localImage!;
            final file = await ref.read(imageReencoderProvider).prepare(photo);
            try {
              mediaId = await ref
                  .read(mediaUploaderProvider)
                  .upload(file, UploadPurpose.message);
            } finally {
              if (file.file.path != photo.path) {
                unawaited(_temporaryFiles.delete([file.file]));
              }
            }
            current = current.copyWith(mediaId: mediaId);
            if (ref.mounted) {
              _replacePending(current);
            }
          }
          request = SendMessageRequest.image(
            clientMessageId: current.clientMessageId,
            mediaId: mediaId,
            body: current.body,
          );
        case MessageKind.observationCard:
          request = SendMessageRequest.observation(
            clientMessageId: current.clientMessageId,
            observationId: current.observation!.id,
            body: current.body,
          );
        case MessageKind.text || MessageKind.unknown:
          request = SendMessageRequest.text(
            clientMessageId: current.clientMessageId,
            body: current.body ?? '',
          );
      }
      final sent = await _repo.sendMessage(conversationId, request);
      _releaseLocalImage(current.clientMessageId);
      if (!ref.mounted) {
        return;
      }
      _acceptServerMessage(sent);
    } on ProblemException catch (e) {
      if (!ref.mounted) {
        return;
      }
      if (e.code == 'content_rejected') {
        discardPending(current.clientMessageId);
        rethrow;
      }
      final mediaGone = e.code == 'media_already_used';
      _replacePending(
        current.copyWith(
          status: PendingStatus.failed,
          error: e,
          clearMediaId: mediaGone,
        ),
      );
      if (!isTransientSendError(e)) {
        rethrow;
      }
    } on ApiException catch (e) {
      if (!ref.mounted) {
        return;
      }
      _replacePending(current.copyWith(status: PendingStatus.failed, error: e));
    } on FileSystemException catch (e) {
      if (!ref.mounted) {
        return;
      }
      _replacePending(current.copyWith(status: PendingStatus.failed, error: e));
    } on FormatException catch (e) {
      if (!ref.mounted) {
        return;
      }
      _replacePending(current.copyWith(status: PendingStatus.failed, error: e));
    }
  }

  void _acceptServerMessage(MessageOut message) {
    final conversation = state.conversation;
    state = state.copyWith(
      messages: upsertMessage(state.messages, message),
      pending: [
        for (final p in state.pending)
          if (p.clientMessageId != message.clientMessageId) p,
      ],
      conversation: conversation == null || message.seq <= conversation.lastSeq
          ? conversation
          : conversation.copyWith(
              lastSeq: message.seq,
              lastMessage: message,
              lastMessageAt: message.createdAt,
              lastReadSeq: message.isMine ? message.seq : null,
            ),
    );
  }

  // ---------------------------------------------------------------- actions

  /// Deletes an own message; it stays as "Bu mesaj silindi".
  Future<void> deleteMessage(String messageId) async {
    await _repo.deleteMessage(conversationId, messageId);
    if (!ref.mounted) {
      return;
    }
    state = state.copyWith(
      messages: [
        for (final m in state.messages) m.id == messageId ? m.asDeleted() : m,
      ],
    );
  }

  /// Fetches [messageId] again (fresh presigned image URLs), at most once
  /// per message so a broken image cannot cause a request loop.
  Future<void> refreshMessage(String messageId) async {
    if (!_refreshed.add(messageId)) {
      return;
    }
    try {
      final message = await _repo.getMessage(conversationId, messageId);
      if (ref.mounted) {
        state = state.copyWith(
          messages: upsertMessage(state.messages, message),
        );
      }
    } on ApiException catch (e) {
      _sync.lastError = e;
    }
  }

  /// Mutes or unmutes the conversation.
  Future<void> setMuted(bool muted) =>
      _update(UpdateConversationRequest(isMuted: muted));

  /// Archives the conversation or brings it back to the inbox.
  Future<void> setArchived(bool archived) =>
      _update(UpdateConversationRequest(isArchived: archived));

  Future<void> _update(UpdateConversationRequest update) async {
    final updated = await _repo.updateConversation(conversationId, update);
    if (ref.mounted) {
      state = state.copyWith(conversation: updated);
    }
  }

  /// Clears the history for the viewer.
  Future<void> clear() async {
    await _repo.clearConversation(conversationId);
    final conversation = await _repo.getConversation(conversationId);
    if (!ref.mounted) {
      return;
    }
    state = state.copyWith(
      conversation: conversation,
      messages: const [],
      clearCursor: true,
    );
  }

  // ---------------------------------------------------------------- sync

  void _onSync(MessagesSyncEvent event) {
    if (!ref.mounted) {
      return;
    }
    switch (event) {
      case MessagesSyncReset():
        unawaited(retry());
      case MessagesSyncItems(:final items):
        var sawIncoming = false;
        for (final item in items) {
          if (item.conversationId != conversationId) {
            continue;
          }
          switch (item) {
            case SyncMessageItem(:final message):
              if (state.hasLoaded) {
                _acceptServerMessage(message);
                sawIncoming = sawIncoming || !message.isMine;
              }
            case SyncReadItem(
              :final lastReadSeq,
              :final unreadCount,
              :final counterpartLastReadSeq,
            ):
              final conversation = state.conversation;
              if (conversation != null) {
                state = state.copyWith(
                  conversation: conversation.copyWith(
                    lastReadSeq: lastReadSeq,
                    unreadCount: unreadCount,
                    counterpartLastReadSeq: counterpartLastReadSeq,
                  ),
                );
              }
            case SyncConversationItem(:final conversation):
              if (conversation == null) {
                state = state.copyWith(gone: true);
              } else {
                final cleared =
                    conversation.clearedThroughSeq >
                    (state.conversation?.clearedThroughSeq ?? 0);
                state = state.copyWith(
                  conversation: conversation,
                  messages: cleared
                      ? [
                          for (final m in state.messages)
                            if (m.seq > conversation.clearedThroughSeq) m,
                        ]
                      : null,
                );
              }
            case SyncUnknownItem():
              break;
          }
        }
        if (sawIncoming) {
          unawaited(markRead());
        }
    }
  }
}

/// The open chat of a conversation id.
final chatControllerProvider = NotifierProvider.autoDispose
    .family<ChatController, ChatState, String>(ChatController.new);
