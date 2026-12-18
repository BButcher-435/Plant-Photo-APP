/// The chat screen of one conversation.
library;

import 'dart:async';
import 'dart:io';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/messages/application/chat_controller.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/messages/presentation/messages_errors.dart';
import 'package:circuif/features/messages/presentation/widgets/message_bubble.dart';
import 'package:circuif/features/messages/presentation/widgets/observation_share_sheet.dart';
import 'package:circuif/features/social_graph/presentation/report_sheet.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

enum _ChatMenu { profile, mute, archive, clear }

/// Chat of [conversationId]: history newest at the bottom with paging,
/// optimistic sending, photos and observation cards, read receipts.
class ChatScreen extends ConsumerWidget {
  /// Creates the screen.
  const ChatScreen({super.key, required this.conversationId});

  /// The conversation.
  final String conversationId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final provider = chatControllerProvider(conversationId);
    final state = ref.watch(provider);
    final controller = ref.read(provider.notifier);
    final conversation = state.conversation;
    final counterpart = conversation?.counterpart;
    final name = counterpart?.visibleName ?? l10n.messagesUnknownUser;

    Future<void> run(Future<void> Function() action, String done) async {
      try {
        await action();
        if (context.mounted) {
          showAppSnackBar(context, done);
        }
      } on ApiException catch (e) {
        if (context.mounted) {
          showAppSnackBar(
            context,
            messagesErrorMessage(l10n, e),
            isError: true,
          );
        }
      }
    }

    Future<void> onMenu(_ChatMenu item) async {
      final c = state.conversation;
      if (c == null) {
        return;
      }
      switch (item) {
        case _ChatMenu.profile:
          final user = c.counterpart;
          if (user != null) {
            await context.push(AppRoutes.userProfile(user.id));
          }
        case _ChatMenu.mute:
          await run(
            () => controller.setMuted(!c.isMuted),
            c.isMuted ? l10n.messagesUnmutedDone : l10n.messagesMutedDone,
          );
        case _ChatMenu.archive:
          await run(
            () => controller.setArchived(!c.isArchived),
            c.isArchived
                ? l10n.messagesUnarchivedDone
                : l10n.messagesArchivedDone,
          );
        case _ChatMenu.clear:
          final ok = await showConfirmDialog(
            context,
            message: l10n.messagesClearConfirm,
            confirmLabel: l10n.messagesActionClear,
            destructive: true,
          );
          if (ok) {
            await run(controller.clear, l10n.messagesClearedDone);
          }
      }
    }

    return Scaffold(
      key: const ValueKey('chat.screen'),
      appBar: AppBar(
        titleSpacing: 0,
        title: Row(
          children: [
            UserAvatar(
              name: counterpart?.visibleName,
              imageUrl: counterpart?.avatarUrl,
              size: 32,
            ),
            const SizedBox(width: CircuifSpacing.sm),
            Expanded(
              child: Text(
                name,
                key: const ValueKey('chat.title'),
                overflow: TextOverflow.ellipsis,
              ),
            ),
            if (conversation?.isMuted ?? false)
              Icon(
                Icons.notifications_off_outlined,
                size: 18,
                semanticLabel: l10n.messagesMutedSemantics,
              ),
          ],
        ),
        actions: [
          if (conversation != null && !state.gone)
            PopupMenuButton<_ChatMenu>(
              key: const ValueKey('chat.menu'),
              tooltip: l10n.messagesMoreActions,
              onSelected: (item) => unawaited(onMenu(item)),
              itemBuilder: (context) => [
                if (counterpart != null)
                  PopupMenuItem(
                    key: const ValueKey('chat.menu.profile'),
                    value: _ChatMenu.profile,
                    child: Text(l10n.messagesActionOpenProfile),
                  ),
                PopupMenuItem(
                  key: const ValueKey('chat.menu.mute'),
                  value: _ChatMenu.mute,
                  child: Text(
                    conversation.isMuted
                        ? l10n.messagesActionUnmute
                        : l10n.messagesActionMute,
                  ),
                ),
                PopupMenuItem(
                  key: const ValueKey('chat.menu.archive'),
                  value: _ChatMenu.archive,
                  child: Text(
                    conversation.isArchived
                        ? l10n.messagesActionUnarchive
                        : l10n.messagesActionArchive,
                  ),
                ),
                PopupMenuItem(
                  key: const ValueKey('chat.menu.clear'),
                  value: _ChatMenu.clear,
                  child: Text(l10n.messagesActionClear),
                ),
              ],
            ),
        ],
      ),
      body: _ChatBody(conversationId: conversationId, state: state),
    );
  }
}

class _ChatBody extends ConsumerWidget {
  const _ChatBody({required this.conversationId, required this.state});

  final String conversationId;
  final ChatState state;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final controller = ref.read(
      chatControllerProvider(conversationId).notifier,
    );
    if (state.gone) {
      return EmptyView(
        key: const ValueKey('chat.gone'),
        icon: Icons.forum_outlined,
        title: l10n.messagesConversationGone,
      );
    }
    if (!state.hasLoaded && state.firstError == null) {
      return const LoadingView(key: ValueKey('chat.loading'));
    }
    if (!state.hasLoaded) {
      return ErrorView(
        key: const ValueKey('chat.error'),
        retryKey: const ValueKey('chat.error.retry'),
        message: messagesErrorMessage(l10n, state.firstError!),
        onRetry: () => unawaited(controller.retry()),
      );
    }
    final conversation = state.conversation;
    final seenUpTo = conversation?.counterpartLastReadSeq ?? 0;
    final pending = state.pending;
    final messages = state.messages;
    final extra = state.isLoadingMore || state.moreError != null ? 1 : 0;
    final count = pending.length + messages.length + extra;

    Future<void> onMessageLongPress(MessageOut message) async {
      final ok = await showConfirmDialog(
        context,
        title: l10n.messagesDeleteMessage,
        message: l10n.messagesDeleteConfirm,
        confirmLabel: l10n.commonDelete,
        destructive: true,
      );
      if (!ok) {
        return;
      }
      try {
        await controller.deleteMessage(message.id);
      } on ApiException catch (e) {
        if (context.mounted) {
          showAppSnackBar(
            context,
            messagesErrorMessage(l10n, e),
            isError: true,
          );
        }
      }
    }

    Future<void> onOtherMessageLongPress(MessageOut message) async {
      final report = await showCircuifBottomSheet<bool>(
        context,
        builder: (sheetContext) => SafeArea(
          child: ListTile(
            key: ValueKey('chat.report.${message.id}'),
            leading: const Icon(Icons.flag_outlined),
            title: Text(l10n.messagesReportMessage),
            onTap: () => Navigator.of(sheetContext).pop(true),
          ),
        ),
      );
      if ((report ?? false) && context.mounted) {
        await showReportSheet(context, ReportTarget.message(message.id));
      }
    }

    final list = ListView.separated(
      key: const ValueKey('chat.list'),
      reverse: true,
      padding: const EdgeInsets.all(CircuifSpacing.md),
      itemCount: count,
      separatorBuilder: (context, index) =>
          const SizedBox(height: CircuifSpacing.sm),
      itemBuilder: (context, index) {
        if (index < pending.length) {
          final p = pending[index];
          return PendingBubble(
            pending: p,
            onRetry: () => unawaited(_retry(context, controller, p)),
            onDiscard: () => controller.discardPending(p.clientMessageId),
          );
        }
        final i = index - pending.length;
        if (i < messages.length) {
          if (i >= messages.length - 3 &&
              state.hasMore &&
              !state.isLoadingMore &&
              state.moreError == null) {
            SchedulerBinding.instance.addPostFrameCallback((_) {
              if (context.mounted) {
                unawaited(controller.loadMore());
              }
            });
          }
          final m = messages[i];
          return MessageBubble(
            message: m,
            seen: m.isMine && m.seq <= seenUpTo,
            onLongPress: m.isMine
                ? () => unawaited(onMessageLongPress(m))
                : () => unawaited(onOtherMessageLongPress(m)),
            onImageError: () => unawaited(controller.refreshMessage(m.id)),
          );
        }
        if (state.moreError != null) {
          return InlineErrorRow(
            retryKey: const ValueKey('chat.loadMore.retry'),
            message: l10n.commonErrorLoadMore,
            onRetry: () => unawaited(controller.loadMore()),
          );
        }
        return const Padding(
          padding: EdgeInsets.all(CircuifSpacing.md),
          child: Center(child: CircularProgressIndicator()),
        );
      },
    );

    return Column(
      children: [
        Expanded(
          child: messages.isEmpty && pending.isEmpty
              ? EmptyView(
                  key: const ValueKey('chat.empty'),
                  icon: Icons.chat_bubble_outline_rounded,
                  title: l10n.messagesPreviewEmpty,
                )
              : list,
        ),
        if (conversation != null && !conversation.canSend)
          Padding(
            key: const ValueKey('chat.cannotSend'),
            padding: const EdgeInsets.all(CircuifSpacing.lg),
            child: Text(
              l10n.messagesCannotSend,
              textAlign: TextAlign.center,
              style: Theme.of(context).textTheme.bodyMedium,
            ),
          )
        else
          _Composer(conversationId: conversationId),
      ],
    );
  }

  Future<void> _retry(
    BuildContext context,
    ChatController controller,
    PendingMessage pending,
  ) async {
    final l10n = AppLocalizations.of(context);
    try {
      await controller.retrySend(pending.clientMessageId);
    } on ApiException catch (e) {
      if (context.mounted) {
        showAppSnackBar(context, messagesErrorMessage(l10n, e), isError: true);
      }
    }
  }
}

class _Composer extends ConsumerStatefulWidget {
  const _Composer({required this.conversationId});

  final String conversationId;

  @override
  ConsumerState<_Composer> createState() => _ComposerState();
}

class _ComposerState extends ConsumerState<_Composer> {
  final TextEditingController _text = TextEditingController();

  @override
  void initState() {
    super.initState();
    _text.addListener(_onChanged);
  }

  void _onChanged() => setState(() {});

  @override
  void dispose() {
    _text
      ..removeListener(_onChanged)
      ..dispose();
    super.dispose();
  }

  ChatController get _controller =>
      ref.read(chatControllerProvider(widget.conversationId).notifier);

  Future<void> _guard(Future<void> Function() send, {String? restore}) async {
    final l10n = AppLocalizations.of(context);
    try {
      await send();
    } on ApiException catch (e) {
      if (!mounted) {
        return;
      }
      if (restore != null &&
          e is ProblemException &&
          e.code == 'content_rejected' &&
          _text.text.isEmpty) {
        _text.text = restore;
      }
      showAppSnackBar(context, messagesErrorMessage(l10n, e), isError: true);
    }
  }

  Future<void> _sendText() async {
    final body = _text.text.trim();
    if (body.isEmpty || body.length > SendMessageRequest.maxBodyLength) {
      return;
    }
    _text.clear();
    await _guard(() => _controller.sendText(body), restore: body);
  }

  Future<void> _attach() async {
    final l10n = AppLocalizations.of(context);
    final choice = await showCircuifBottomSheet<String>(
      context,
      builder: (context) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            ListTile(
              key: const ValueKey('chat.attach.photo'),
              leading: const Icon(Icons.photo_outlined),
              title: Text(l10n.messagesAttachPhoto),
              onTap: () => Navigator.of(context).pop('photo'),
            ),
            ListTile(
              key: const ValueKey('chat.attach.observation'),
              leading: const Icon(Icons.eco_outlined),
              title: Text(l10n.messagesAttachObservation),
              onTap: () => Navigator.of(context).pop('observation'),
            ),
          ],
        ),
      ),
    );
    if (!mounted || choice == null) {
      return;
    }
    if (choice == 'photo') {
      final temporaryFiles = ref.read(temporaryFilesProvider);
      final File? file;
      try {
        file = await ref.read(galleryPickerProvider).pick();
      } on Exception catch (e) {
        if (mounted) {
          showAppSnackBar(
            context,
            problemMessage(AppLocalizations.of(context), e),
            isError: true,
          );
        }
        return;
      }
      if (file == null) {
        return;
      }
      if (!mounted) {
        unawaited(temporaryFiles.delete([file]));
        return;
      }
      final photo = file;
      await _guard(() => _controller.sendImage(photo));
    } else {
      final observation = await showObservationShareSheet(context);
      if (observation == null || !mounted) {
        return;
      }
      await _guard(() => _controller.sendObservation(observation));
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tooLong = _text.text.length > SendMessageRequest.maxBodyLength;
    final canSend = _text.text.trim().isNotEmpty && !tooLong;
    return SafeArea(
      top: false,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(
          CircuifSpacing.sm,
          CircuifSpacing.xs,
          CircuifSpacing.sm,
          CircuifSpacing.sm,
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.end,
          children: [
            IconButton(
              key: const ValueKey('chat.attach'),
              tooltip: l10n.messagesAttach,
              icon: const Icon(Icons.add_photo_alternate_outlined),
              onPressed: () => unawaited(_attach()),
            ),
            Expanded(
              child: TextField(
                key: const ValueKey('chat.input'),
                controller: _text,
                minLines: 1,
                maxLines: 5,
                textCapitalization: TextCapitalization.sentences,
                inputFormatters: [
                  LengthLimitingTextInputFormatter(
                    SendMessageRequest.maxBodyLength + 1,
                  ),
                ],
                decoration: InputDecoration(
                  hintText: l10n.messagesComposerHint,
                  errorText: tooLong ? l10n.messagesTooLong : null,
                ),
              ),
            ),
            IconButton(
              key: const ValueKey('chat.send'),
              tooltip: l10n.commonSend,
              icon: const Icon(Icons.send_rounded),
              onPressed: canSend ? () => unawaited(_sendText()) : null,
            ),
          ],
        ),
      ),
    );
  }
}
