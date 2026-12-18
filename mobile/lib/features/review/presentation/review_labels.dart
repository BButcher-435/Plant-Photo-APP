/// Turkish labels of the expert panel (SCREENS.md 0.6, S23, S24).
library;

import 'package:circuif/core/models/observation.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:intl/intl.dart';

/// Label of a review reason code; unknown codes are shown verbatim.
String reviewReasonLabel(AppLocalizations l10n, String code) => switch (code) {
  'retries_exhausted' => l10n.panelReasonRetriesExhausted,
  'media_unavailable' => l10n.panelReasonMediaUnavailable,
  'no_prediction' => l10n.panelReasonNoPrediction,
  'conflict' => l10n.panelReasonConflict,
  'low_confidence' => l10n.panelReasonLowConfidence,
  'duplicate_conflict' => l10n.panelReasonDuplicateConflict,
  'mock_classifier' => l10n.panelReasonMockClassifier,
  'exif_location_mismatch' => l10n.panelReasonExifMismatch,
  _ => code,
};

/// Label of a `StepOutcome` value.
String stepOutcomeLabel(AppLocalizations l10n, String outcome) =>
    switch (outcome) {
      'passed' => l10n.panelOutcomePassed,
      'failed' => l10n.panelOutcomeFailed,
      'inconclusive' => l10n.panelOutcomeInconclusive,
      'error' => l10n.panelOutcomeError,
      'skipped' => l10n.panelOutcomeSkipped,
      _ => outcome,
    };

/// Label of a `VerificationStep` value.
String verificationStepLabel(AppLocalizations l10n, String step) =>
    switch (step) {
      'duplicate_check' => l10n.panelStepDuplicate,
      'visual_recognition' => l10n.panelStepVisual,
      'habitat_match' => l10n.panelStepHabitat,
      'external_reference' => l10n.panelStepExternal,
      'content_moderation' => l10n.panelStepModeration,
      'aggregate' => l10n.panelStepAggregate,
      'expert_decision' => l10n.panelStepExpert,
      _ => step,
    };

/// A 0-1 value as a Turkish percentage ("%62").
String percentText(double value) =>
    NumberFormat.percentPattern('tr').format(value);

/// The species line: Turkish name, else the scientific name.
String speciesLabel(ObservationSpeciesOut species) => species.displayName;

/// "3 saattir bekliyor" from [createdAt] to [now].
String waitingText(AppLocalizations l10n, DateTime createdAt, DateTime now) {
  final waited = now.difference(createdAt);
  if (waited.inMinutes < 60) {
    return l10n.panelReviewWaitingMinutes(
      waited.inMinutes < 1 ? 1 : waited.inMinutes,
    );
  }
  if (waited.inHours < 24) {
    return l10n.panelReviewWaitingHours(waited.inHours);
  }
  return l10n.panelReviewWaitingDays(waited.inDays);
}

/// Average H3 cell area in km² for a resolution (S24 caption), or `null`.
String? regionAreaText(int resolution) {
  final area = switch (resolution) {
    6 => 36,
    5 => 253,
    4 => 1770,
    3 => 12393,
    _ => null,
  };
  return area == null ? null : NumberFormat.decimalPattern('tr').format(area);
}
