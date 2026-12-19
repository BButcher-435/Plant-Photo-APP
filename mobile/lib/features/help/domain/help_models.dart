/// Help DTOs (`HelpGuideOut`, `VerificationRulesOut` and their parts).
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/json_read.dart';

/// `HelpSectionOut`: one guide section (plain text with simple Markdown).
final class HelpSectionOut {
  /// Creates a section.
  const HelpSectionOut({
    required this.id,
    required this.title,
    required this.body,
  });

  /// Parses a `HelpSectionOut` document.
  factory HelpSectionOut.fromJson(Map<String, Object?> json) => HelpSectionOut(
    id: json.str('id'),
    title: json.str('title'),
    body: json.str('body'),
  );

  /// `id`.
  final String id;

  /// `title`.
  final String title;

  /// `body`.
  final String body;

  /// The JSON document.
  Map<String, Object?> toJson() => {'id': id, 'title': title, 'body': body};
}

/// `HelpGuideOut`: the usage guide in one language.
final class HelpGuideOut {
  /// Creates a guide.
  const HelpGuideOut({
    required this.lang,
    required this.version,
    required this.sections,
  });

  /// Parses a `HelpGuideOut` document.
  factory HelpGuideOut.fromJson(Map<String, Object?> json) => HelpGuideOut(
    lang: json.str('lang'),
    version: json.str('version'),
    sections: json.list('sections', HelpSectionOut.fromJson),
  );

  /// `lang`.
  final String lang;

  /// `version`.
  final String version;

  /// `sections` in display order.
  final List<HelpSectionOut> sections;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'lang': lang,
    'version': version,
    'sections': [for (final s in sections) s.toJson()],
  };
}

/// `VerificationRuleOut`: one built-in verification rule.
final class VerificationRuleOut {
  /// Creates a rule.
  const VerificationRuleOut({
    required this.name,
    required this.version,
    required this.step,
    required this.onError,
    required this.weight,
    required this.title,
    required this.description,
  });

  /// Parses a `VerificationRuleOut` document.
  factory VerificationRuleOut.fromJson(Map<String, Object?> json) =>
      VerificationRuleOut(
        name: json.str('name'),
        version: json.str('version'),
        step: json.str('step'),
        onError: json.str('on_error'),
        weight: json.dblOrNull('weight'),
        title: json.str('title'),
        description: json.str('description'),
      );

  /// `name`.
  final String name;

  /// `version`.
  final String version;

  /// `step` (`VerificationStep` value).
  final String step;

  /// `on_error` (`retry` or `skip`).
  final String onError;

  /// `weight`; `null` for a gate without a score.
  final double? weight;

  /// `title`.
  final String title;

  /// `description`.
  final String description;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'name': name,
    'version': version,
    'step': step,
    'on_error': onError,
    'weight': weight,
    'title': title,
    'description': description,
  };
}

/// `VerificationThresholdsOut`.
final class VerificationThresholdsOut {
  /// Creates thresholds.
  const VerificationThresholdsOut({
    required this.autoVerifyThreshold,
    required this.minPredictionConfidence,
    required this.habitatMaxDistanceKm,
  });

  /// Parses a `VerificationThresholdsOut` document.
  factory VerificationThresholdsOut.fromJson(Map<String, Object?> json) =>
      VerificationThresholdsOut(
        autoVerifyThreshold: json.dbl('auto_verify_threshold'),
        minPredictionConfidence: json.dbl('min_prediction_confidence'),
        habitatMaxDistanceKm: json.dbl('habitat_max_distance_km'),
      );

  /// `auto_verify_threshold` (0-1).
  final double autoVerifyThreshold;

  /// `min_prediction_confidence` (0-1).
  final double minPredictionConfidence;

  /// `habitat_max_distance_km`.
  final double habitatMaxDistanceKm;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'auto_verify_threshold': autoVerifyThreshold,
    'min_prediction_confidence': minPredictionConfidence,
    'habitat_max_distance_km': habitatMaxDistanceKm,
  };
}

/// `VerificationOutcomeOut`: what a status means.
final class VerificationOutcomeOut {
  /// Creates an outcome.
  const VerificationOutcomeOut({
    required this.status,
    required this.title,
    required this.description,
  });

  /// Parses a `VerificationOutcomeOut` document.
  factory VerificationOutcomeOut.fromJson(Map<String, Object?> json) =>
      VerificationOutcomeOut(
        status: ObservationStatus.fromWire(json.strOrNull('status')),
        title: json.str('title'),
        description: json.str('description'),
      );

  /// `status`.
  final ObservationStatus status;

  /// `title`.
  final String title;

  /// `description`.
  final String description;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'status': status.wire,
    'title': title,
    'description': description,
  };
}

/// `RejectionReasonOut`: what a rejection reason means.
final class RejectionReasonOut {
  /// Creates a reason.
  const RejectionReasonOut({
    required this.code,
    required this.title,
    required this.description,
  });

  /// Parses a `RejectionReasonOut` document.
  factory RejectionReasonOut.fromJson(Map<String, Object?> json) =>
      RejectionReasonOut(
        code: RejectionReason.fromWire(json.strOrNull('code')),
        title: json.str('title'),
        description: json.str('description'),
      );

  /// `code`.
  final RejectionReason code;

  /// `title`.
  final String title;

  /// `description`.
  final String description;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'code': code.wire,
    'title': title,
    'description': description,
  };
}

/// `LocationPrivacyOut`: how generalised locations are formed.
final class LocationPrivacyOut {
  /// Creates the privacy note.
  const LocationPrivacyOut({
    required this.sensitiveCellResolution,
    required this.sensitiveCellEdgeKm,
    required this.generalizedCellResolution,
    required this.generalizedCellEdgeKm,
    required this.title,
    required this.description,
  });

  /// Parses a `LocationPrivacyOut` document.
  factory LocationPrivacyOut.fromJson(Map<String, Object?> json) =>
      LocationPrivacyOut(
        sensitiveCellResolution: json.integer('sensitive_cell_resolution'),
        sensitiveCellEdgeKm: json.dbl('sensitive_cell_edge_km'),
        generalizedCellResolution: json.integer('generalized_cell_resolution'),
        generalizedCellEdgeKm: json.dbl('generalized_cell_edge_km'),
        title: json.str('title'),
        description: json.str('description'),
      );

  /// `sensitive_cell_resolution`.
  final int sensitiveCellResolution;

  /// `sensitive_cell_edge_km`.
  final double sensitiveCellEdgeKm;

  /// `generalized_cell_resolution`.
  final int generalizedCellResolution;

  /// `generalized_cell_edge_km`.
  final double generalizedCellEdgeKm;

  /// `title`.
  final String title;

  /// `description`.
  final String description;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'sensitive_cell_resolution': sensitiveCellResolution,
    'sensitive_cell_edge_km': sensitiveCellEdgeKm,
    'generalized_cell_resolution': generalizedCellResolution,
    'generalized_cell_edge_km': generalizedCellEdgeKm,
    'title': title,
    'description': description,
  };
}

/// `VerificationRulesOut`: how observations are verified.
final class VerificationRulesOut {
  /// Creates the rules document.
  const VerificationRulesOut({
    required this.lang,
    required this.version,
    required this.rules,
    required this.thresholds,
    required this.outcomes,
    required this.rejectionReasons,
    required this.locationPrivacy,
  });

  /// Parses a `VerificationRulesOut` document.
  factory VerificationRulesOut.fromJson(Map<String, Object?> json) =>
      VerificationRulesOut(
        lang: json.str('lang'),
        version: json.str('version'),
        rules: json.list('rules', VerificationRuleOut.fromJson),
        thresholds: VerificationThresholdsOut.fromJson(json.obj('thresholds')),
        outcomes: json.list('outcomes', VerificationOutcomeOut.fromJson),
        rejectionReasons: json.list(
          'rejection_reasons',
          RejectionReasonOut.fromJson,
        ),
        locationPrivacy: LocationPrivacyOut.fromJson(
          json.obj('location_privacy'),
        ),
      );

  /// `lang`.
  final String lang;

  /// `version`.
  final String version;

  /// `rules`.
  final List<VerificationRuleOut> rules;

  /// `thresholds`.
  final VerificationThresholdsOut thresholds;

  /// `outcomes`.
  final List<VerificationOutcomeOut> outcomes;

  /// `rejection_reasons`.
  final List<RejectionReasonOut> rejectionReasons;

  /// `location_privacy`.
  final LocationPrivacyOut locationPrivacy;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'lang': lang,
    'version': version,
    'rules': [for (final r in rules) r.toJson()],
    'thresholds': thresholds.toJson(),
    'outcomes': [for (final o in outcomes) o.toJson()],
    'rejection_reasons': [for (final r in rejectionReasons) r.toJson()],
    'location_privacy': locationPrivacy.toJson(),
  };
}
