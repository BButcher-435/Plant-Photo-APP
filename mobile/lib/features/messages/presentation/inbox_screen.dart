import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/messages/application/inbox_state.dart';
import 'package:circuif/features/messages/application/messages_sync.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:circuif/features/messages/presentation/messages_errors.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Tab root "Mesajlar": the inbox and the archive, kept current by
/// polling `GET /messages/sync`; fills the tab's unread badge.
class InboxScreen extends ConsumerStatefulWidget {
  /// Creates the tab root.
  const InboxScreen({super.key});

  @override
  ConsumerState<InboxScreen> createState() => _InboxScreenState();
}

class _InboxScreenState extends ConsumerState<InboxScreen> {
  bool _archived = false;
  StreamSubscription<MessagesSyncEvent>? _subscription;
  MessagesSyncController? _sync;
  final Object _owner = Object();

  @override
  void initState() {
    super.initState();
    _attach(ref.read(messagesSyncProvider));
  }

  void _attach(MessagesSyncController sync) {
    _sync?.release(_owner);
    unawaited(_subscription?.cancel());
    _sync = sync..hold(_owner, fast: false);
    _subscription = sync.events.listen(_onSync);
  }

  @override
  void dispose() {
    _sync?.release(_owner);
    unawaited(_subscription?.cancel());
    super.dispose();
  }

  NotifierProvider<CursorPager<ConversationOut>, PagedState<ConversationOut>>
  get _provider => _archived ? archivePagerProvider : inboxPagerProvider;

  void _onSync(MessagesSyncEvent event) {
    if (!mounted) {
      return;
    }
    switch (event) {
      case MessagesSyncReset():
        unawaited(ref.read(_provider.notifier).refresh());
      case MessagesSyncItems(:final items):
        final pager = ref.read(_provider.notifier);
        for (final item in items) {
          applyInboxChange(
            pager,
            inboxChangeFor(
              ref.read(_provider).items,
              item,
              archived: _archived,
            ),
          );
        }
    }
  }

  Future<void> _newMessage() async {
    final l10n = AppLocalizations.of(context);
    final username = await showDialog<String>(
      context: context,
      builder: (context) => const _NewMessageDialog(),
    );
    if (username == null || username.trim().isEmpty || !mounted) {
      return;
    }
    try {
      final id = await ref
          .read(messagesRepositoryProvider)
          .lookupUserId(username.trim().replaceFirst('@', ''));
      if (!mounted) {
        return;
      }
      if (id == ref.read(currentUserProvider)?.id) {
        showAppSnackBar(context, l10n.messagesCannotMessageSelf, isError: true);
        return;
      }
      await context.push(AppRoutes.conversationWithUser(id));
    } on ApiException catch (e) {
      if (mounted) {
        showAppSnackBar(context, messagesErrorMessage(l10n, e), isError: true);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    ref.listen(messagesSyncProvider, (previous, next) => _attach(next));
    final provider = _provider;
    return Scaffold(
      key: const ValueKey('inbox.screen'),
      appBar: AppBar(
        title: Text(l10n.commonMessagesTitle),
        actions: [
          IconButton(
            key: const ValueKey('inbox.new'),
            tooltip: l10n.messagesNewMessage,
            icon: const Icon(Icons.edit_square),
            onPressed: () => unawaited(_newMessage()),
          ),
        ],
      ),
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(
              CircuifSpacing.lg,
              CircuifSpacing.sm,
              CircuifSpacing.lg,
              0,
            ),
            child: SegmentedButton<bool>(
              key: const ValueKey('inbox.segments'),
              showSelectedIcon: false,
              segments: [
                ButtonSegment(
                  value: false,
                  label: Text(
                    l10n.messagesTabInbox,
                    key: const ValueKey('inbox.segment.inbox'),
                  ),
                ),
                ButtonSegment(
                  value: true,
                  label: Text(
                    l10n.messagesTabArchive,
                    key: const ValueKey('inbox.segment.archive'),
                  ),
                ),
              ],
              selected: {_archived},
              onSelectionChanged: (value) =>
                  setState(() => _archived = value.first),
            ),
          ),
          Expanded(
            child: PagedListView<ConversationOut>(
              key: ValueKey('inbox.list.$_archived'),
              provider: provider,
              keyPrefix: 'inbox',
              separator: const Divider(height: 1),
              padding: EdgeInsets.zero,
              errorMessage: (context, error) =>
                  messagesErrorMessage(AppLocalizations.of(context), error),
              empty: EmptyView(
                key: const ValueKey('inbox.empty'),
                icon: _archived
                    ? Icons.archive_outlined
                    : Icons.chat_bubble_outline_rounded,
                title: _archived
                    ? l10n.messagesArchiveEmptyTitle
                    : l10n.messagesInboxEmptyTitle,
                message: _archived
                    ? l10n.messagesArchiveEmptyMessage
                    : l10n.messagesInboxEmptyMessage,
              ),
              itemBuilder: (context, conversation) =>
                  _ConversationRow(conversation: conversation),
            ),
          ),
        ],
      ),
    );
  }
}

class _ConversationRow extends ConsumerWidget {
  const _ConversationRow({required this.conversation});

  final ConversationOut conversation;

  String _preview(AppLocalizations l10n) {
    final last = conversation.lastMessage;
    if (last == null) {
      return l10n.messagesPreviewEmpty;
    }
    final String text;
    if (last.deleted) {
      text = l10n.messagesPreviewDeleted;
    } else {
      text = switch (last.kind) {
        MessageKind.image =>
          (last.body?.isNotEmpty ?? false)
              ? '${l10n.messagesPreviewPhoto}: ${last.body}'
              : l10n.messagesPreviewPhoto,
        MessageKind.observationCard => l10n.messagesPreviewObservation,
        MessageKind.text || MessageKind.unknown => last.body ?? '',
      };
    }
    return last.isMine ? l10n.messagesPreviewYou(text) : text;
  }

  Future<void> _actions(BuildContext context, WidgetRef ref) async {
    final l10n = AppLocalizations.of(context);
    final c = conversation;
    final choice = await showCircuifBottomSheet<String>(
      context,
      builder: (context) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            ListTile(
              key: const ValueKey('inbox.action.mute'),
              leading: Icon(
                c.isMuted
                    ? Icons.notifications_active_outlined
                    : Icons.notifications_off_outlined,
              ),
              title: Text(
                c.isMuted ? l10n.messagesActionUnmute : l10n.messagesActionMute,
              ),
              onTap: () => Navigator.of(context).pop('mute'),
            ),
            ListTile(
              key: const ValueKey('inbox.action.archive'),
              leading: Icon(
                c.isArchived
                    ? Icons.unarchive_outlined
                    : Icons.archive_outlined,
              ),
              title: Text(
                c.isArchived
                    ? l10n.messagesActionUnarchive
                    : l10n.messagesActionArchive,
              ),
              onTap: () => Navigator.of(context).pop('archive'),
            ),
          ],
        ),
      ),
    );
    if (choice == null || !context.mounted) {
      return;
    }
    final repo = ref.read(messagesRepositoryProvider);
    try {
      final updated = await repo.updateConversation(
        c.id,
        choice == 'mute'
            ? UpdateConversationRequest(isMuted: !c.isMuted)
            : UpdateConversationRequest(isArchived: !c.isArchived),
      );
      final list = ref.read(
        (c.isArchived ? archivePagerProvider : inboxPagerProvider).notifier,
      );
      if (updated.isArchived != c.isArchived) {
        list.removeWhere((it) => it.id == c.id);
      } else {
        list.updateItem(updated);
      }
      unawaited(ref.read(messagesSyncProvider).refreshUnread());
      if (context.mounted) {
        showAppSnackBar(
          context,
          choice == 'mute'
              ? (updated.isMuted
                    ? l10n.messagesMutedDone
                    : l10n.messagesUnmutedDone)
              : (updated.isArchived
                    ? l10n.messagesArchivedDone
                    : l10n.messagesUnarchivedDone),
        );
      }
    } on ApiException catch (e) {
      if (context.mounted) {
        showAppSnackBar(context, messagesErrorMessage(l10n, e), isError: true);
      }
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final text = Theme.of(context).textTheme;
    final scheme = Theme.of(context).colorScheme;
    final user = conversation.counterpart;
    final unread = conversation.unreadCount;
    final at = conversation.lastMessageAt;
    return ListTile(
      key: ValueKey('inbox.item.${conversation.id}'),
      leading: UserAvatar(name: user?.visibleName, imageUrl: user?.avatarUrl),
      title: Row(
        children: [
          Expanded(
            child: Text(
              user?.visibleName ?? l10n.messagesUnknownUser,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: unread > 0
                  ? text.titleSmall?.copyWith(fontWeight: FontWeight.w700)
                  : text.titleSmall,
            ),
          ),
          if (conversation.isMuted)
            Padding(
              padding: const EdgeInsets.only(left: CircuifSpacing.xs),
              child: Icon(
                Icons.notifications_off_outlined,
                size: 16,
                color: scheme.onSurfaceVariant,
                semanticLabel: l10n.messagesMutedSemantics,
              ),
            ),
          if (at != null)
            Padding(
              padding: const EdgeInsets.only(left: CircuifSpacing.sm),
              child: Text(
                formatRelativeTime(l10n, at, DateTime.now().toUtc()),
                style: text.labelSmall?.copyWith(
                  color: scheme.onSurfaceVariant,
                ),
              ),
            ),
        ],
      ),
      subtitle: Row(
        children: [
          Expanded(
            child: Text(
              _preview(l10n),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
            ),
          ),
          if (unread > 0)
            Semantics(
              label: l10n.messagesUnreadCount(unread),
              child: Container(
                key: ValueKey('inbox.item.${conversation.id}.unread'),
                margin: const EdgeInsets.only(left: CircuifSpacing.sm),
                padding: const EdgeInsets.symmetric(
                  horizontal: CircuifSpacing.sm,
                  vertical: CircuifSpacing.xxs,
                ),
                decoration: BoxDecoration(
                  color: conversation.isMuted ? scheme.outline : scheme.primary,
                  borderRadius: BorderRadius.circular(CircuifRadii.pill),
                ),
                child: ExcludeSemantics(
                  child: Text(
                    unread > 99 ? '99+' : '$unread',
                    style: text.labelSmall?.copyWith(color: scheme.onPrimary),
                  ),
                ),
              ),
            ),
        ],
      ),
      onTap: () =>
          unawaited(context.push(AppRoutes.conversation(conversation.id))),
      onLongPress: () => unawaited(_actions(context, ref)),
    );
  }
}

class _NewMessageDialog extends StatefulWidget {
  const _NewMessageDialog();

  @override
  State<_NewMessageDialog> createState() => _NewMessageDialogState();
}

class _NewMessageDialogState extends State<_NewMessageDialog> {
  final TextEditingController _username = TextEditingController();

  @override
  void dispose() {
    _username.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return AlertDialog(
      title: Text(l10n.messagesNewMessageTitle),
      content: TextField(
        key: const ValueKey('inbox.new.username'),
        controller: _username,
        autofocus: true,
        decoration: InputDecoration(labelText: l10n.messagesUsernameLabel),
        onSubmitted: (value) => Navigator.of(context).pop(value),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(l10n.commonCancel),
        ),
        FilledButton(
          key: const ValueKey('inbox.new.submit'),
          onPressed: () => Navigator.of(context).pop(_username.text),
          child: Text(l10n.messagesStartChat),
        ),
      ],
    );
  }
}
