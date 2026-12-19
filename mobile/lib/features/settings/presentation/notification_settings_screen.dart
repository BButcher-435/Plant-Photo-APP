/// Notification preferences: one in-app switch per notification kind.
library;

import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/settings/domain/settings_models.dart';
import 'package:circuif/features/settings/presentation/settings_widgets.dart';
import 'package:circuif/features/settings/settings_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// Turkish label of a notification `kind`.
String notificationKindLabel(AppLocalizations l10n, String kind) =>
    switch (kind) {
      'observation_verified' => l10n.accountNotifObservationVerified,
      'observation_rejected' => l10n.accountNotifObservationRejected,
      'observation_in_review' => l10n.accountNotifObservationInReview,
      'new_follower' => l10n.accountNotifNewFollower,
      'follow_request' => l10n.accountNotifFollowRequest,
      'follow_accepted' => l10n.accountNotifFollowAccepted,
      'post_liked' => l10n.accountNotifPostLiked,
      'post_commented' => l10n.accountNotifPostCommented,
      'comment_replied' => l10n.accountNotifCommentReplied,
      'badge_awarded' => l10n.accountNotifBadgeAwarded,
      'contest_result' => l10n.accountNotifContestResult,
      'message_received' => l10n.accountNotifMessageReceived,
      'announcement' => l10n.accountNotifAnnouncement,
      'support_ticket_answered' => l10n.accountNotifSupportTicketAnswered,
      _ => l10n.accountNotifOther,
    };

/// Notification preferences (`AppRoutes.settingsNotifications`, key prefix
/// `notificationPrefs`). Only kinds the app knows are listed.
class NotificationSettingsScreen extends ConsumerStatefulWidget {
  /// Creates the screen.
  const NotificationSettingsScreen({super.key});

  @override
  ConsumerState<NotificationSettingsScreen> createState() =>
      _NotificationSettingsScreenState();
}

class _NotificationSettingsScreenState
    extends ConsumerState<NotificationSettingsScreen> {
  String? _savingKind;

  Future<void> _toggle(String kind, bool inApp) async {
    setState(() => _savingKind = kind);
    try {
      await ref
          .read(notificationPreferencesProvider.notifier)
          .setKind(kind, inApp: inApp);
    } on ApiException catch (e) {
      if (mounted) {
        showSaveFailed(context, e);
      }
    } finally {
      if (mounted) {
        setState(() => _savingKind = null);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final prefs = ref.watch(notificationPreferencesProvider);
    final value = prefs.value;
    return Scaffold(
      key: const ValueKey('notificationPrefs.screen'),
      appBar: AppBar(title: Text(l10n.accountNotificationsTitle)),
      body: value == null
          ? settingsLoadState(
              context: context,
              keyPrefix: 'notificationPrefs',
              error: prefs.error,
              onRetry: () => ref.invalidate(notificationPreferencesProvider),
            )
          : ListView(
              key: const ValueKey('notificationPrefs.list'),
              children: [
                SettingsHelpText(l10n.accountNotificationsIntro),
                const SizedBox(height: CircuifSpacing.sm),
                for (final item in value.items)
                  if (notificationKinds.contains(item.kind))
                    SwitchListTile(
                      key: ValueKey('notificationPrefs.${item.kind}'),
                      title: Text(notificationKindLabel(l10n, item.kind)),
                      value: item.inApp,
                      onChanged: _savingKind == null
                          ? (on) => unawaited(_toggle(item.kind, on))
                          : null,
                    ),
                const SizedBox(height: CircuifSpacing.xxl),
              ],
            ),
    );
  }
}
