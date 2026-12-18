/// Small widgets of the observation screens: status chip and species name.
library;

import 'package:circuif/core/l10n/enum_labels.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Observation status label with its colour (SCREENS.md 0.6).
class ObservationStatusChip extends StatelessWidget {
  /// Creates the chip.
  const ObservationStatusChip({super.key, required this.status});

  /// The status.
  final ObservationStatus status;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final colors = CircuifColors.of(context);
    final color = switch (status) {
      ObservationStatus.pending ||
      ObservationStatus.unknown => colors.statusPending,
      ObservationStatus.processing => colors.statusProcessing,
      ObservationStatus.expertReview => colors.statusExpertReview,
      ObservationStatus.verified => colors.statusVerified,
      ObservationStatus.rejected => colors.statusRejected,
    };
    return InfoChip(
      label: observationStatusLabel(l10n, status),
      foreground: color,
      background: color.withValues(alpha: 0.12),
    );
  }
}

/// The species line of an own observation: the confirmed species, else the
/// owner's suggestion with "(önerin)" ([showSuggestion]), else
/// "Tür belirlenmedi".
String observationSpeciesTitle(
  AppLocalizations l10n,
  ObservationOut o, {
  bool showSuggestion = true,
}) {
  final confirmed = o.species;
  if (confirmed != null) {
    return confirmed.displayName;
  }
  final suggested = o.suggestedSpecies;
  if (suggested != null && showSuggestion) {
    return l10n.captureSuggestedName(suggested.displayName);
  }
  return l10n.captureSpeciesUnknown;
}

/// Whether the species of [o] needs the cells-only privacy rule (endemic,
/// protected, location sensitive, or not known yet).
bool observationIsSensitive(ObservationOut o) {
  final species = o.species ?? o.suggestedSpecies;
  return o.species == null || species == null || species.cellsOnly;
}
