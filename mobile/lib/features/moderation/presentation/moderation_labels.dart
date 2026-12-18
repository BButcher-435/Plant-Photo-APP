/// Turkish labels of the moderator panel.
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/moderation/domain/moderation_models.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';

/// Label of a queue status chip (`null`: the open queue).
String moderationStatusChipLabel(AppLocalizations l10n, ReportStatus? status) =>
    switch (status) {
      ReportStatus.actioned => l10n.moderationStatusActioned,
      ReportStatus.dismissed => l10n.moderationStatusDismissed,
      _ => l10n.moderationStatusOpen,
    };

/// Label of a [ReportSource].
String reportSourceLabel(AppLocalizations l10n, ReportSource source) =>
    switch (source) {
      ReportSource.user => l10n.moderationSourceUser,
      ReportSource.system => l10n.moderationSourceSystem,
      ReportSource.unknown => l10n.coreUnknownValue,
    };

/// Label of the action a handled report was closed with.
String moderationActionLabel(AppLocalizations l10n, ModerationAction action) =>
    switch (action) {
      ModerationAction.dismiss => l10n.moderationActionDismissed,
      ModerationAction.removeContent => l10n.moderationActionRemoved,
      ModerationAction.banUser => l10n.moderationActionBanned,
      ModerationAction.unknown => l10n.coreUnknownValue,
    };

/// Label of a [PostKind] in a preview.
String moderationPostKindLabel(AppLocalizations l10n, PostKind kind) =>
    switch (kind) {
      PostKind.observation => l10n.moderationPostKindObservation,
      PostKind.photo => l10n.moderationPostKindPhoto,
      PostKind.note => l10n.moderationPostKindNote,
      PostKind.unknown => l10n.coreUnknownValue,
    };

/// Label of a [ContentStatus] in a preview.
String moderationContentStatusLabel(
  AppLocalizations l10n,
  ContentStatus status,
) => switch (status) {
  ContentStatus.published => l10n.moderationContentPublished,
  ContentStatus.held => l10n.moderationContentHeld,
  ContentStatus.removed => l10n.moderationContentRemoved,
  ContentStatus.unknown => l10n.coreUnknownValue,
};

/// Label of a [UserStatus] in a preview.
String moderationUserStatusLabel(AppLocalizations l10n, UserStatus status) =>
    switch (status) {
      UserStatus.active => l10n.moderationUserActive,
      UserStatus.frozen => l10n.moderationUserFrozen,
      UserStatus.banned => l10n.moderationUserBanned,
      UserStatus.deleted => l10n.moderationUserDeleted,
      UserStatus.unknown => l10n.coreUnknownValue,
    };

/// Label of a [UserRole] in a preview.
String moderationRoleLabel(AppLocalizations l10n, UserRole role) =>
    switch (role) {
      UserRole.user => l10n.moderationRoleUser,
      UserRole.expert => l10n.coreRoleExpert,
      UserRole.moderator => l10n.coreRoleModerator,
      UserRole.unknown => l10n.coreUnknownValue,
    };

/// Label of a [MessageKind] in a preview.
String moderationMessageKindLabel(AppLocalizations l10n, MessageKind kind) =>
    switch (kind) {
      MessageKind.image => l10n.moderationMessageImage,
      MessageKind.observationCard => l10n.moderationMessageCard,
      MessageKind.text || MessageKind.unknown => l10n.moderationMessageText,
    };
