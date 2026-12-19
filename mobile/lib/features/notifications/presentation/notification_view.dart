/// Text, icon and tap target of a notification by `kind` (SCREENS.md S22,
/// API_NOTES_PHASE4.md 9).
library;

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/l10n/enum_labels.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/features/notifications/domain/notification_models.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:intl/intl.dart';
import 'package:material_ui/material_ui.dart';

/// Where tapping a notification leads.
final class NotificationTarget {
  /// Creates a target.
  const NotificationTarget(this.path, {this.isTab = false});

  /// Route path (from [AppRoutes]).
  final String path;

  /// Whether [path] is a shell tab (opened with `go`, not pushed).
  final bool isTab;
}

/// The Turkish text of [n]. Unknown kinds read "Yeni bildirim".
String notificationText(AppLocalizations l10n, NotificationOut n) {
  final name = n.actor?.visibleName;
  switch (n.kind) {
    case NotificationKind.observationVerified:
      final species = n.refs.species?.displayName;
      return species == null
          ? l10n.panelNotificationVerifiedPlain
          : l10n.panelNotificationVerified(species);
    case NotificationKind.observationRejected:
      if (n.payloadFlag('revoked')) {
        return l10n.panelNotificationRevoked;
      }
      final reason = RejectionReason.fromWire(
        n.payloadString('rejection_reason'),
      );
      return l10n.panelNotificationRejected(
        rejectionReasonLabel(
          l10n,
          reason == RejectionReason.unknown ? RejectionReason.other : reason,
        ),
      );
    case NotificationKind.observationInReview:
      return l10n.panelNotificationInReview;
    case NotificationKind.badgeAwarded:
      final badge = n.refs.badge?.nameTr ?? n.payloadString('badge_code');
      return badge == null
          ? l10n.panelNotificationBadgePlain
          : l10n.panelNotificationBadge(badge);
    case NotificationKind.contestResult:
      final rank = n.payloadInt('rank');
      if (rank == null) {
        return l10n.panelNotificationContestEnded;
      }
      if (n.payloadFlag('is_winner')) {
        return l10n.panelNotificationContestWinner(rank);
      }
      final score = n.payloadDouble('score') ?? 0;
      return l10n.panelNotificationContestResult(
        rank,
        NumberFormat.decimalPattern('tr').format(score),
      );
    case NotificationKind.announcement:
      final title = n.refs.announcement?.title;
      return title == null
          ? l10n.panelNotificationAnnouncementPlain
          : l10n.panelNotificationAnnouncement(title);
    case NotificationKind.newFollower:
      return name == null
          ? l10n.panelNotificationNewFollowerPlain
          : l10n.panelNotificationNewFollower(name);
    case NotificationKind.followRequest:
      return name == null
          ? l10n.panelNotificationFollowRequestPlain
          : l10n.panelNotificationFollowRequest(name);
    case NotificationKind.followAccepted:
      return name == null
          ? l10n.panelNotificationFollowAcceptedPlain
          : l10n.panelNotificationFollowAccepted(name);
    case NotificationKind.postLiked:
      return name == null
          ? l10n.panelNotificationPostLikedPlain
          : l10n.panelNotificationPostLiked(name);
    case NotificationKind.postCommented:
      return name == null
          ? l10n.panelNotificationPostCommentedPlain
          : l10n.panelNotificationPostCommented(name);
    case NotificationKind.commentReplied:
      return name == null
          ? l10n.panelNotificationCommentRepliedPlain
          : l10n.panelNotificationCommentReplied(name);
    case NotificationKind.messageReceived:
      return name == null
          ? l10n.panelNotificationMessagePlain
          : l10n.panelNotificationMessage(name);
    case NotificationKind.supportTicketAnswered:
      return l10n.panelNotificationTicketAnswered;
    case NotificationKind.unknown:
      return l10n.panelNotificationGeneric;
  }
}

/// A secondary line naming the contest of a contest result, if known.
String? notificationDetail(NotificationOut n) =>
    n.kind == NotificationKind.contestResult ? n.refs.contest?.title : null;

/// The icon of [kind] (rows without an actor avatar).
IconData notificationIcon(NotificationKind kind) => switch (kind) {
  NotificationKind.observationVerified => Icons.verified_rounded,
  NotificationKind.observationRejected => Icons.block_rounded,
  NotificationKind.observationInReview => Icons.manage_search_rounded,
  NotificationKind.badgeAwarded => Icons.military_tech_rounded,
  NotificationKind.contestResult => Icons.emoji_events_rounded,
  NotificationKind.announcement => Icons.campaign_rounded,
  NotificationKind.newFollower ||
  NotificationKind.followRequest ||
  NotificationKind.followAccepted => Icons.person_add_alt_rounded,
  NotificationKind.postLiked => Icons.favorite_rounded,
  NotificationKind.postCommented ||
  NotificationKind.commentReplied => Icons.mode_comment_rounded,
  NotificationKind.messageReceived => Icons.chat_bubble_rounded,
  NotificationKind.supportTicketAnswered => Icons.support_agent_rounded,
  NotificationKind.unknown => Icons.notifications_rounded,
};

/// The screen [n] opens, or `null` when it has no target.
NotificationTarget? notificationTarget(NotificationOut n) {
  NotificationTarget? push(String? id, String Function(String id) route) =>
      id == null ? null : NotificationTarget(route(id));
  switch (n.kind) {
    case NotificationKind.observationVerified:
    case NotificationKind.observationRejected:
    case NotificationKind.observationInReview:
      return push(
        n.payloadString('observation_id'),
        AppRoutes.observationDetail,
      );
    case NotificationKind.badgeAwarded:
      // The badge catalogue marks the badges the user has earned.
      return const NotificationTarget(AppRoutes.badges);
    case NotificationKind.contestResult:
      return push(
        n.payloadString('slug') ?? n.refs.contest?.slug,
        AppRoutes.contestDetail,
      );
    case NotificationKind.announcement:
      return const NotificationTarget(AppRoutes.hubAnnouncements);
    case NotificationKind.newFollower:
    case NotificationKind.followAccepted:
      return push(n.actor?.id, AppRoutes.userProfile);
    case NotificationKind.followRequest:
      return const NotificationTarget(AppRoutes.followRequests);
    case NotificationKind.postLiked:
    case NotificationKind.postCommented:
    case NotificationKind.commentReplied:
      return push(n.payloadString('post_id'), AppRoutes.postDetail);
    case NotificationKind.messageReceived:
      return push(n.payloadString('conversation_id'), AppRoutes.conversation);
    case NotificationKind.supportTicketAnswered:
      return push(n.payloadString('ticket_id'), AppRoutes.supportTicket);
    case NotificationKind.unknown:
      return null;
  }
}
