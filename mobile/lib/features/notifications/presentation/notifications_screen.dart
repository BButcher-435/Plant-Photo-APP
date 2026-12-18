/// S22 notifications.
library;

import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/notifications/application/notifications_badge.dart';
import 'package:circuif/features/notifications/domain/notification_models.dart';
import 'package:circuif/features/notifications/notifications_providers.dart';
import 'package:circuif/features/notifications/presentation/notification_view.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// The notification list; the argument is `unread_only`.
final notificationsListProvider = NotifierProvider.autoDispose
    .family<CursorPager<NotificationOut>, PagedState<NotificationOut>, bool>(
      (unreadOnly) => CursorPager<NotificationOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(notificationsRepositoryProvider);
          return (cursor) => repo.list(unreadOnly: unreadOnly, cursor: cursor);
        },
        idOf: (n) => n.id,
      ),
    );

/// S22: newest first, "Yalnızca okunmamışlar" toggle, mark read on tap
/// (optimistic) and "Tümünü okundu işaretle".
class NotificationsScreen extends ConsumerStatefulWidget {
  /// Creates the screen.
  const NotificationsScreen({super.key});

  @override
  ConsumerState<NotificationsScreen> createState() =>
      _NotificationsScreenState();
}

class _NotificationsScreenState extends ConsumerState<NotificationsScreen> {
  bool _unreadOnly = false;
  bool _readingAll = false;

  CursorPager<NotificationOut> get _pager =>
      ref.read(notificationsListProvider(_unreadOnly).notifier);

  Future<void> _open(NotificationOut n) async {
    if (n.isUnread) {
      unawaited(_markRead(n));
    }
    final target = notificationTarget(n);
    if (target == null || !mounted) {
      return;
    }
    final router = GoRouter.of(context);
    if (router.configuration.findMatch(Uri.parse(target.path)).isError) {
      return;
    }
    if (target.isTab) {
      router.go(target.path);
    } else {
      unawaited(router.push<void>(target.path));
    }
  }

  Future<void> _markRead(NotificationOut n) async {
    final pager = _pager;
    final badge = ref.read(notificationsShellSyncProvider);
    final now = ref.read(clockProvider).now();
    pager.updateItem(n.withReadAt(now));
    try {
      await ref.read(notificationsRepositoryProvider).markRead(n.id);
      unawaited(badge.refresh());
    } on ProblemException catch (e) {
      if (e.status == 404) {
        pager.removeWhere((it) => it.id == n.id);
        unawaited(badge.refresh());
        return;
      }
      pager.updateItem(n);
    } on ApiException {
      pager.updateItem(n);
    }
  }

  Future<void> _readAll() async {
    if (_readingAll) {
      return;
    }
    final l10n = AppLocalizations.of(context);
    final pager = _pager;
    final badge = ref.read(notificationsShellSyncProvider);
    setState(() => _readingAll = true);
    try {
      await ref.read(notificationsRepositoryProvider).readAll();
      final now = ref.read(clockProvider).now();
      for (final n in ref.read(notificationsListProvider(_unreadOnly)).items) {
        if (n.isUnread) {
          pager.updateItem(n.withReadAt(now));
        }
      }
      unawaited(badge.refresh());
    } on ApiException catch (e) {
      if (mounted) {
        showAppSnackBar(context, problemMessage(l10n, e), isError: true);
      }
    } finally {
      if (mounted) {
        setState(() => _readingAll = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Scaffold(
      appBar: AppBar(
        title: Text(l10n.panelNotificationsTitle),
        actions: [
          IconButton(
            key: const ValueKey('notifications.readAll'),
            tooltip: l10n.panelNotificationsReadAll,
            onPressed: _readingAll ? null : _readAll,
            icon: const Icon(Icons.done_all_rounded),
          ),
        ],
      ),
      body: PagedListView<NotificationOut>(
        key: ValueKey('notifications.list.$_unreadOnly'),
        provider: notificationsListProvider(_unreadOnly),
        keyPrefix: 'notifications',
        separator: const Divider(height: 1),
        padding: EdgeInsets.zero,
        header: SwitchListTile(
          key: const ValueKey('notifications.unreadOnly'),
          title: Text(l10n.panelNotificationsUnreadOnly),
          value: _unreadOnly,
          onChanged: (value) => setState(() => _unreadOnly = value),
        ),
        empty: EmptyView(
          key: const ValueKey('notifications.empty'),
          icon: Icons.notifications_none_rounded,
          title: l10n.panelNotificationsEmpty,
        ),
        itemBuilder: (context, n) =>
            _NotificationRow(notification: n, onTap: () => _open(n)),
      ),
    );
  }
}

class _NotificationRow extends ConsumerWidget {
  const _NotificationRow({required this.notification, required this.onTap});

  final NotificationOut notification;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final n = notification;
    final now = ref.watch(clockProvider).now();
    final detail = notificationDetail(n);
    final actor = n.actor;
    return Material(
      color: n.isUnread
          ? scheme.primaryContainer.withValues(alpha: 0.35)
          : Colors.transparent,
      child: ListTile(
        key: ValueKey('notifications.item.${n.id}'),
        onTap: onTap,
        leading: actor != null
            ? UserAvatar(name: actor.visibleName, imageUrl: actor.avatarUrl)
            : CircleAvatar(
                backgroundColor: scheme.secondaryContainer,
                foregroundColor: scheme.onSecondaryContainer,
                child: Icon(notificationIcon(n.kind)),
              ),
        title: Text(
          notificationText(l10n, n),
          style: n.isUnread
              ? const TextStyle(fontWeight: FontWeight.w600)
              : null,
        ),
        subtitle: Text(
          detail == null
              ? formatRelativeTime(l10n, n.createdAt, now)
              : '$detail · ${formatRelativeTime(l10n, n.createdAt, now)}',
        ),
        trailing: n.isUnread
            ? Container(
                key: ValueKey('notifications.unread.${n.id}'),
                width: 10,
                height: 10,
                decoration: BoxDecoration(
                  color: scheme.primary,
                  shape: BoxShape.circle,
                ),
              )
            : null,
      ),
    );
  }
}
