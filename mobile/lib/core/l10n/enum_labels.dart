/// Turkish labels of shared enums (SCREENS.md 0.6, TASK.md Appendix E).
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';

/// Label of an [ObservationStatus].
String observationStatusLabel(AppLocalizations l10n, ObservationStatus s) =>
    switch (s) {
      ObservationStatus.pending => l10n.coreStatusPending,
      ObservationStatus.processing => l10n.coreStatusProcessing,
      ObservationStatus.expertReview => l10n.coreStatusExpertReview,
      ObservationStatus.verified => l10n.coreStatusVerified,
      ObservationStatus.rejected => l10n.coreStatusRejected,
      ObservationStatus.unknown => l10n.coreUnknownValue,
    };

/// Label of a [RejectionReason].
String rejectionReasonLabel(AppLocalizations l10n, RejectionReason r) =>
    switch (r) {
      RejectionReason.duplicate => l10n.coreRejectionDuplicate,
      RejectionReason.notNature => l10n.coreRejectionNotNature,
      RejectionReason.lowQuality => l10n.coreRejectionLowQuality,
      RejectionReason.misidentified => l10n.coreRejectionMisidentified,
      RejectionReason.outOfRange => l10n.coreRejectionOutOfRange,
      RejectionReason.inappropriate => l10n.coreRejectionInappropriate,
      RejectionReason.other => l10n.coreRejectionOther,
      RejectionReason.unknown => l10n.coreUnknownValue,
    };

/// Label of a [VerificationMethod].
String verificationMethodLabel(AppLocalizations l10n, VerificationMethod m) =>
    switch (m) {
      VerificationMethod.automatic => l10n.coreVerificationAutomatic,
      VerificationMethod.expert => l10n.coreVerificationExpert,
      VerificationMethod.community => l10n.coreVerificationCommunity,
      VerificationMethod.unknown => l10n.coreUnknownValue,
    };

/// Label of a [ContentVisibility].
String contentVisibilityLabel(AppLocalizations l10n, ContentVisibility v) =>
    switch (v) {
      ContentVisibility.public => l10n.coreVisibilityPublic,
      ContentVisibility.followers => l10n.coreVisibilityFollowers,
      ContentVisibility.private => l10n.coreVisibilityPrivate,
      ContentVisibility.unknown => l10n.coreUnknownValue,
    };

/// Label of a [LocationVisibility] as a choice ("Konumu gizle" for hidden).
String locationVisibilityLabel(AppLocalizations l10n, LocationVisibility v) =>
    switch (v) {
      LocationVisibility.exact => l10n.coreLocationExact,
      LocationVisibility.generalized => l10n.coreLocationGeneralized,
      LocationVisibility.hidden => l10n.coreLocationHide,
      LocationVisibility.unknown => l10n.coreUnknownValue,
    };

/// Label of a [LocationSource].
String locationSourceLabel(AppLocalizations l10n, LocationSource s) =>
    switch (s) {
      LocationSource.exif => l10n.coreLocationSourceExif,
      LocationSource.deviceGps => l10n.coreLocationSourceDevice,
      LocationSource.manual => l10n.coreLocationSourceManual,
    };
