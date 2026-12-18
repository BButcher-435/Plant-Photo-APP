/// Turkish labels of the social graph enums.
library;

import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';

/// Label of a report reason.
String reportReasonLabel(AppLocalizations l10n, ReportReason reason) =>
    switch (reason) {
      ReportReason.spam => l10n.socialReasonSpam,
      ReportReason.harassment => l10n.socialReasonHarassment,
      ReportReason.inappropriate => l10n.socialReasonInappropriate,
      ReportReason.misinformation => l10n.socialReasonMisinformation,
      ReportReason.sensitiveLocation => l10n.socialReasonSensitiveLocation,
      ReportReason.copyright => l10n.socialReasonCopyright,
      ReportReason.other || ReportReason.unknown => l10n.socialReasonOther,
    };

/// Label of a report target type.
String reportTargetLabel(AppLocalizations l10n, ReportTargetType type) =>
    switch (type) {
      ReportTargetType.user => l10n.socialTargetUser,
      ReportTargetType.post => l10n.socialTargetPost,
      ReportTargetType.comment => l10n.socialTargetComment,
      ReportTargetType.observation => l10n.socialTargetObservation,
      ReportTargetType.message => l10n.socialTargetMessage,
      ReportTargetType.unknown => l10n.coreUnknownValue,
    };

/// Label of a report status.
String reportStatusLabel(AppLocalizations l10n, ReportStatus status) =>
    switch (status) {
      ReportStatus.open => l10n.socialReportStatusOpen,
      ReportStatus.reviewing => l10n.socialReportStatusReviewing,
      ReportStatus.actioned => l10n.socialReportStatusActioned,
      ReportStatus.dismissed => l10n.socialReportStatusDismissed,
      ReportStatus.unknown => l10n.coreUnknownValue,
    };
