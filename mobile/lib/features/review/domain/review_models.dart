/// Expert review DTOs (`ReviewQueueItem`, `ReviewDetailOut`, decisions).
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/observation.dart';

ObservationSpeciesOut? _speciesOrNull(Map<String, Object?> json, String key) =>
    json[key] == null ? null : ObservationSpeciesOut.fromJson(json.obj(key));

/// `ReviewQueueItem`: one observation waiting for an expert decision.
final class ReviewQueueItem {
  /// Creates a queue item.
  const ReviewQueueItem({
    required this.observationId,
    required this.createdAt,
    required this.categoryCode,
    required this.thumbUrl,
    required this.predictedSpecies,
    required this.predictedConfidence,
    required this.suggestedSpecies,
    required this.confidenceScore,
    required this.reasons,
    required this.exifDistanceKm,
    required this.isLocationSensitive,
  });

  /// Parses a `ReviewQueueItem` document.
  factory ReviewQueueItem.fromJson(Map<String, Object?> json) =>
      ReviewQueueItem(
        observationId: json.str('observation_id'),
        createdAt: json.time('created_at'),
        categoryCode: json.strOrNull('category_code'),
        thumbUrl: json.strOrNull('thumb_url'),
        predictedSpecies: _speciesOrNull(json, 'predicted_species'),
        predictedConfidence: json.dblOrNull('predicted_confidence'),
        suggestedSpecies: _speciesOrNull(json, 'suggested_species'),
        confidenceScore: json.dblOrNull('confidence_score'),
        reasons: json['reasons'] == null ? const [] : json.strings('reasons'),
        exifDistanceKm: json.integerOrNull('exif_distance_km'),
        isLocationSensitive: json.boolean('is_location_sensitive'),
      );

  /// `observation_id`.
  final String observationId;

  /// `created_at`.
  final DateTime createdAt;

  /// `category_code`.
  final String? categoryCode;

  /// `thumb_url` (presigned).
  final String? thumbUrl;

  /// `predicted_species`.
  final ObservationSpeciesOut? predictedSpecies;

  /// `predicted_confidence` (0-1).
  final double? predictedConfidence;

  /// `suggested_species`.
  final ObservationSpeciesOut? suggestedSpecies;

  /// `confidence_score` (0-1).
  final double? confidenceScore;

  /// `reasons`: review reason codes.
  final List<String> reasons;

  /// `exif_distance_km`: rounded to 5 km.
  final int? exifDistanceKm;

  /// `is_location_sensitive`.
  final bool isLocationSensitive;

  /// The JSON document (fakes and tests).
  Map<String, Object?> toJson() => {
    'observation_id': observationId,
    'created_at': utcIso(createdAt),
    'category_code': categoryCode,
    'thumb_url': thumbUrl,
    'predicted_species': predictedSpecies?.toJson(),
    'predicted_confidence': predictedConfidence,
    'suggested_species': suggestedSpecies?.toJson(),
    'confidence_score': confidenceScore,
    'reasons': reasons,
    'exif_distance_km': exifDistanceKm,
    'is_location_sensitive': isLocationSensitive,
  };
}

/// `ReviewPredictionOut`: a classifier prediction, best first.
final class ReviewPredictionOut {
  /// Creates a prediction.
  const ReviewPredictionOut({
    required this.species,
    required this.scientificName,
    required this.confidence,
  });

  /// Parses a `ReviewPredictionOut` document.
  factory ReviewPredictionOut.fromJson(Map<String, Object?> json) =>
      ReviewPredictionOut(
        species: _speciesOrNull(json, 'species'),
        scientificName: json.strOrNull('scientific_name'),
        confidence: json.dbl('confidence'),
      );

  /// `species`.
  final ObservationSpeciesOut? species;

  /// `scientific_name` (used when [species] is `null`).
  final String? scientificName;

  /// `confidence` (0-1).
  final double confidence;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'species': species?.toJson(),
    'scientific_name': scientificName,
    'confidence': confidence,
  };
}

/// `ReviewHabitatOut`: the habitat match of the last run.
final class ReviewHabitatOut {
  /// Creates a habitat result.
  const ReviewHabitatOut({
    required this.outcome,
    required this.score,
    required this.explanation,
    required this.speciesId,
    required this.inside,
    required this.distanceKm,
    required this.inSeason,
  });

  /// Parses a `ReviewHabitatOut` document.
  factory ReviewHabitatOut.fromJson(Map<String, Object?> json) =>
      ReviewHabitatOut(
        outcome: json.str('outcome'),
        score: json.dblOrNull('score'),
        explanation: json.strOrNull('explanation'),
        speciesId: json.strOrNull('species_id'),
        inside: json.booleanOrNull('inside'),
        distanceKm: json.integerOrNull('distance_km'),
        inSeason: json.booleanOrNull('in_season'),
      );

  /// `outcome` (`StepOutcome` value).
  final String outcome;

  /// `score`.
  final double? score;

  /// `explanation`.
  final String? explanation;

  /// `species_id`.
  final String? speciesId;

  /// `inside`.
  final bool? inside;

  /// `distance_km`.
  final int? distanceKm;

  /// `in_season`.
  final bool? inSeason;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'outcome': outcome,
    'score': score,
    'explanation': explanation,
    'species_id': speciesId,
    'inside': inside,
    'distance_km': distanceKm,
    'in_season': inSeason,
  };
}

/// `ReviewExternalReferenceOut`: the external reference check.
final class ReviewExternalReferenceOut {
  /// Creates the reference result.
  const ReviewExternalReferenceOut({
    required this.outcome,
    required this.score,
    required this.explanation,
    required this.source,
    required this.matched,
  });

  /// Parses a `ReviewExternalReferenceOut` document.
  factory ReviewExternalReferenceOut.fromJson(Map<String, Object?> json) =>
      ReviewExternalReferenceOut(
        outcome: json.str('outcome'),
        score: json.dblOrNull('score'),
        explanation: json.strOrNull('explanation'),
        source: json.strOrNull('source'),
        matched: json.booleanOrNull('matched'),
      );

  /// `outcome`.
  final String outcome;

  /// `score`.
  final double? score;

  /// `explanation`.
  final String? explanation;

  /// `source`.
  final String? source;

  /// `matched`.
  final bool? matched;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'outcome': outcome,
    'score': score,
    'explanation': explanation,
    'source': source,
    'matched': matched,
  };
}

/// `ReviewRegionOut`: an H3 cell at resolution 6 or coarser and its centre.
/// The centre is for drawing only; never show it as numbers.
final class ReviewRegionOut {
  /// Creates a region.
  const ReviewRegionOut({
    required this.h3,
    required this.resolution,
    required this.centerLatitude,
    required this.centerLongitude,
  });

  /// Parses a `ReviewRegionOut` document.
  factory ReviewRegionOut.fromJson(Map<String, Object?> json) {
    final center = json.obj('center');
    return ReviewRegionOut(
      h3: json.str('h3'),
      resolution: json.integer('resolution'),
      centerLatitude: center.dbl('latitude'),
      centerLongitude: center.dbl('longitude'),
    );
  }

  /// `h3`.
  final String h3;

  /// `resolution`.
  final int resolution;

  /// `center.latitude`.
  final double centerLatitude;

  /// `center.longitude`.
  final double centerLongitude;

  /// The region as a generalized location (drawn as a cell, never a pin).
  ObservationLocationOut asLocation() => ObservationLocationOut(
    visibility: LocationVisibility.generalized,
    latitude: centerLatitude,
    longitude: centerLongitude,
    publicAltitudeM: null,
    cell: H3CellOut(h3: h3, resolution: resolution),
  );

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'h3': h3,
    'resolution': resolution,
    'center': {'latitude': centerLatitude, 'longitude': centerLongitude},
  };
}

/// `ReviewLocationOut`: exactly one of [region] and [public] is set.
final class ReviewLocationOut {
  /// Creates the location.
  const ReviewLocationOut({required this.region, required this.public});

  /// Parses a `ReviewLocationOut` document.
  factory ReviewLocationOut.fromJson(Map<String, Object?> json) =>
      ReviewLocationOut(
        region: json['region'] == null
            ? null
            : ReviewRegionOut.fromJson(json.obj('region')),
        public: json['public'] == null
            ? null
            : ObservationLocationOut.fromJson(json.obj('public')),
      );

  /// `region`.
  final ReviewRegionOut? region;

  /// `public`.
  final ObservationLocationOut? public;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'region': region?.toJson(),
    'public': public?.toJson(),
  };
}

/// `ReviewTrailEntryOut`: one verification log row.
final class ReviewTrailEntryOut {
  /// Creates a trail entry.
  const ReviewTrailEntryOut({
    required this.attempt,
    required this.seq,
    required this.step,
    required this.ruleName,
    required this.ruleVersion,
    required this.outcome,
    required this.score,
    required this.weight,
    required this.explanation,
    required this.details,
    required this.durationMs,
    required this.createdAt,
  });

  /// Parses a `ReviewTrailEntryOut` document.
  factory ReviewTrailEntryOut.fromJson(Map<String, Object?> json) =>
      ReviewTrailEntryOut(
        attempt: json.integer('attempt'),
        seq: json.integer('seq'),
        step: json.str('step'),
        ruleName: json.str('rule_name'),
        ruleVersion: json.str('rule_version'),
        outcome: json.str('outcome'),
        score: json.dblOrNull('score'),
        weight: json.dblOrNull('weight'),
        explanation: json.strOrNull('explanation'),
        details: json['details'] == null
            ? const {}
            : Map.unmodifiable(json.obj('details')),
        durationMs: json.integerOrNull('duration_ms'),
        createdAt: json.time('created_at'),
      );

  /// `attempt`.
  final int attempt;

  /// `seq`.
  final int seq;

  /// `step` (`VerificationStep` value).
  final String step;

  /// `rule_name`.
  final String ruleName;

  /// `rule_version`.
  final String ruleVersion;

  /// `outcome`.
  final String outcome;

  /// `score`.
  final double? score;

  /// `weight`.
  final double? weight;

  /// `explanation`.
  final String? explanation;

  /// `details` (sanitised by the server).
  final Map<String, Object?> details;

  /// `duration_ms`.
  final int? durationMs;

  /// `created_at`.
  final DateTime createdAt;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'attempt': attempt,
    'seq': seq,
    'step': step,
    'rule_name': ruleName,
    'rule_version': ruleVersion,
    'outcome': outcome,
    'score': score,
    'weight': weight,
    'explanation': explanation,
    'details': details,
    'duration_ms': durationMs,
    'created_at': utcIso(createdAt),
  };
}

/// `ReviewSimilarOut`: a visually similar image.
final class ReviewSimilarOut {
  /// Creates a similar-image row.
  const ReviewSimilarOut({
    required this.purpose,
    required this.similarity,
    required this.observationId,
    required this.observationStatus,
    required this.observationDeleted,
  });

  /// Parses a `ReviewSimilarOut` document.
  factory ReviewSimilarOut.fromJson(Map<String, Object?> json) =>
      ReviewSimilarOut(
        purpose: json.str('purpose'),
        similarity: json.dblOrNull('similarity'),
        observationId: json.strOrNull('observation_id'),
        observationStatus: json['observation_status'] == null
            ? null
            : ObservationStatus.fromWire(json.strOrNull('observation_status')),
        observationDeleted: json.booleanOrNull('observation_deleted'),
      );

  /// `purpose` (`MediaPurpose` value).
  final String purpose;

  /// `similarity` (0-1).
  final double? similarity;

  /// `observation_id`.
  final String? observationId;

  /// `observation_status`.
  final ObservationStatus? observationStatus;

  /// `observation_deleted`.
  final bool? observationDeleted;

  /// The JSON document (the hash distances are not used by the app).
  Map<String, Object?> toJson() => {
    'purpose': purpose,
    'similarity': similarity,
    'phash_distance': null,
    'dhash_distance': null,
    'observation_id': observationId,
    'observation_status': observationStatus?.wire,
    'observation_deleted': observationDeleted,
  };
}

/// `ReviewDetailOut`: everything an expert needs to decide.
final class ReviewDetailOut {
  /// Creates a detail.
  const ReviewDetailOut({
    required this.item,
    required this.status,
    required this.observedAt,
    required this.versionId,
    required this.displayUrl,
    required this.predictions,
    required this.habitat,
    required this.externalReference,
    required this.location,
    required this.trail,
    required this.similar,
  });

  /// Parses a `ReviewDetailOut` document.
  factory ReviewDetailOut.fromJson(Map<String, Object?> json) =>
      ReviewDetailOut(
        item: ReviewQueueItem.fromJson(json),
        status: ObservationStatus.fromWire(json.strOrNull('status')),
        observedAt: json.time('observed_at'),
        versionId: json.integer('version_id'),
        displayUrl: json.strOrNull('display_url'),
        predictions: json['predictions'] == null
            ? const []
            : json.list('predictions', ReviewPredictionOut.fromJson),
        habitat: json['habitat'] == null
            ? null
            : ReviewHabitatOut.fromJson(json.obj('habitat')),
        externalReference: json['external_reference'] == null
            ? null
            : ReviewExternalReferenceOut.fromJson(
                json.obj('external_reference'),
              ),
        location: ReviewLocationOut.fromJson(json.obj('location')),
        trail: json['trail'] == null
            ? const []
            : json.list('trail', ReviewTrailEntryOut.fromJson),
        similar: json['similar'] == null
            ? const []
            : json.list('similar', ReviewSimilarOut.fromJson),
      );

  /// The queue fields (`observation_id`, species, scores, reasons...).
  final ReviewQueueItem item;

  /// `status`.
  final ObservationStatus status;

  /// `observed_at`.
  final DateTime observedAt;

  /// `version_id`: send it back with the decision.
  final int versionId;

  /// `display_url` (presigned, about 5 minutes).
  final String? displayUrl;

  /// `predictions`, best first.
  final List<ReviewPredictionOut> predictions;

  /// `habitat`.
  final ReviewHabitatOut? habitat;

  /// `external_reference`.
  final ReviewExternalReferenceOut? externalReference;

  /// `location`.
  final ReviewLocationOut location;

  /// `trail`.
  final List<ReviewTrailEntryOut> trail;

  /// `similar`.
  final List<ReviewSimilarOut> similar;

  /// Whether "Onayla" can decide (a predicted or suggested species exists).
  bool get canApprove =>
      item.predictedSpecies != null || item.suggestedSpecies != null;

  /// The JSON document (fakes and tests).
  Map<String, Object?> toJson() => {
    ...item.toJson(),
    'status': status.wire,
    'observed_at': utcIso(observedAt),
    'version_id': versionId,
    'display_url': displayUrl,
    'predictions': [for (final p in predictions) p.toJson()],
    'habitat': habitat?.toJson(),
    'external_reference': externalReference?.toJson(),
    'location': location.toJson(),
    'trail': [for (final t in trail) t.toJson()],
    'similar': [for (final s in similar) s.toJson()],
  };
}

/// The body of `POST /review/observations/{observation_id}/decision`,
/// discriminated by `action`. Only the keys of the chosen action are sent.
sealed class ReviewDecision {
  const ReviewDecision({required this.versionId, this.comment});

  /// `version_id` from the detail.
  final int versionId;

  /// Optional note (at most [commentMax] characters); sent only when not
  /// blank.
  final String? comment;

  /// Longest comment.
  static const int commentMax = 1000;

  /// The `action` value.
  String get action;

  Map<String, Object?> _extra();

  /// The request body.
  Map<String, Object?> toJson() {
    final note = comment?.trim();
    return {
      'action': action,
      ..._extra(),
      'version_id': versionId,
      if (note != null && note.isNotEmpty) 'comment': note,
    };
  }
}

/// `ApproveDecision`.
final class ApproveDecision extends ReviewDecision {
  /// Creates the decision.
  const ApproveDecision({required super.versionId, super.comment});

  @override
  String get action => 'approve';

  @override
  Map<String, Object?> _extra() => const {};
}

/// `CorrectAndApproveDecision`.
final class CorrectAndApproveDecision extends ReviewDecision {
  /// Creates the decision.
  const CorrectAndApproveDecision({
    required this.speciesId,
    required super.versionId,
    super.comment,
  });

  /// `species_id`.
  final String speciesId;

  @override
  String get action => 'correct_and_approve';

  @override
  Map<String, Object?> _extra() => {'species_id': speciesId};
}

/// `RejectDecision`.
final class RejectDecision extends ReviewDecision {
  /// Creates the decision.
  const RejectDecision({
    required this.reason,
    required super.versionId,
    super.comment,
  });

  /// `rejection_reason`.
  final RejectionReason reason;

  @override
  String get action => 'reject';

  @override
  Map<String, Object?> _extra() => {'rejection_reason': reason.wire};
}

/// `ReviewDuplicateCopyOut`.
final class ReviewDuplicateCopyOut {
  /// Creates a copy row.
  const ReviewDuplicateCopyOut({
    required this.observationId,
    required this.action,
  });

  /// Parses a `ReviewDuplicateCopyOut` document.
  factory ReviewDuplicateCopyOut.fromJson(Map<String, Object?> json) =>
      ReviewDuplicateCopyOut(
        observationId: json.str('observation_id'),
        action: json.str('action'),
      );

  /// `observation_id`.
  final String observationId;

  /// `action` (`revoked` or `rejected`).
  final String action;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'observation_id': observationId,
    'action': action,
  };
}

/// `ReviewDecisionOut`: the observation after the decision.
final class ReviewDecisionOut {
  /// Creates the result.
  const ReviewDecisionOut({
    required this.observationId,
    required this.status,
    required this.species,
    required this.rejectionReason,
    required this.verificationMethod,
    required this.verifiedAt,
    required this.isLocationSensitive,
    required this.versionId,
    required this.duplicateCopies,
  });

  /// Parses a `ReviewDecisionOut` document.
  factory ReviewDecisionOut.fromJson(Map<String, Object?> json) =>
      ReviewDecisionOut(
        observationId: json.str('observation_id'),
        status: ObservationStatus.fromWire(json.strOrNull('status')),
        species: _speciesOrNull(json, 'species'),
        rejectionReason: json['rejection_reason'] == null
            ? null
            : RejectionReason.fromWire(json.strOrNull('rejection_reason')),
        verificationMethod: json['verification_method'] == null
            ? null
            : VerificationMethod.fromWire(
                json.strOrNull('verification_method'),
              ),
        verifiedAt: json.timeOrNull('verified_at'),
        isLocationSensitive: json.boolean('is_location_sensitive'),
        versionId: json.integer('version_id'),
        duplicateCopies: json['duplicate_copies'] == null
            ? const []
            : json.list('duplicate_copies', ReviewDuplicateCopyOut.fromJson),
      );

  /// `observation_id`.
  final String observationId;

  /// `status`.
  final ObservationStatus status;

  /// `species`.
  final ObservationSpeciesOut? species;

  /// `rejection_reason`.
  final RejectionReason? rejectionReason;

  /// `verification_method`.
  final VerificationMethod? verificationMethod;

  /// `verified_at`.
  final DateTime? verifiedAt;

  /// `is_location_sensitive`.
  final bool isLocationSensitive;

  /// `version_id` (the new version).
  final int versionId;

  /// `duplicate_copies`.
  final List<ReviewDuplicateCopyOut> duplicateCopies;

  /// The JSON document (fakes and tests).
  Map<String, Object?> toJson() => {
    'observation_id': observationId,
    'status': status.wire,
    'species': species?.toJson(),
    'rejection_reason': rejectionReason?.wire,
    'verification_method': verificationMethod?.wire,
    'verified_at': verifiedAt == null ? null : utcIso(verifiedAt!),
    'is_location_sensitive': isLocationSensitive,
    'version_id': versionId,
    'duplicate_copies': [for (final c in duplicateCopies) c.toJson()],
  };
}
