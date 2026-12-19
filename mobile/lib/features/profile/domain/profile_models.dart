/// DTOs of the discovery journal and badges (openapi_phase4.json
/// `JournalEntryOut`, `JournalSummaryOut`, `AwardOut`, `BadgeOut`).
library;

import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/observation.dart';

/// `BadgeTier`.
enum BadgeTier {
  bronze('bronze'),
  silver('silver'),
  gold('gold'),
  platinum('platinum'),
  special('special'),
  unknown('');

  const BadgeTier(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static BadgeTier fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `JournalEntryOut`: one verified observation of a journal.
final class JournalEntryOut {
  /// Creates an entry.
  const JournalEntryOut({
    required this.observationId,
    required this.species,
    required this.categoryCode,
    required this.observedAt,
    required this.isFirstOfSpecies,
    required this.media,
    required this.location,
  });

  /// Parses a `JournalEntryOut` document.
  factory JournalEntryOut.fromJson(Map<String, Object?> json) =>
      JournalEntryOut(
        observationId: json.str('observation_id'),
        species: ObservationSpeciesOut.fromJson(json.obj('species')),
        categoryCode: json.str('category_code'),
        observedAt: json.time('observed_at'),
        isFirstOfSpecies: json.boolean('is_first_of_species'),
        media: ObservationMediaOut.fromJson(json.obj('media')),
        location: ObservationLocationOut.fromJson(json.obj('location')),
      );

  /// `observation_id`.
  final String observationId;

  /// `species`.
  final ObservationSpeciesOut species;

  /// `category_code`.
  final String categoryCode;

  /// `observed_at`.
  final DateTime observedAt;

  /// `is_first_of_species`.
  final bool isFirstOfSpecies;

  /// `media`.
  final ObservationMediaOut media;

  /// `location` (never shown as numbers).
  final ObservationLocationOut location;
}

/// `JournalTotalsOut`.
final class JournalTotalsOut {
  /// Creates totals.
  const JournalTotalsOut({
    required this.observations,
    required this.uniqueSpecies,
    required this.firstSightings,
    required this.endemicSpecies,
  });

  /// Parses a `JournalTotalsOut` document.
  factory JournalTotalsOut.fromJson(Map<String, Object?> json) =>
      JournalTotalsOut(
        observations: json.integer('observations'),
        uniqueSpecies: json.integer('unique_species'),
        firstSightings: json.integer('first_sightings'),
        endemicSpecies: json.integer('endemic_species'),
      );

  /// `observations`.
  final int observations;

  /// `unique_species`.
  final int uniqueSpecies;

  /// `first_sightings`.
  final int firstSightings;

  /// `endemic_species`.
  final int endemicSpecies;
}

/// `JournalSpeciesTallyOut`.
final class JournalSpeciesTallyOut {
  /// Creates a tally.
  const JournalSpeciesTallyOut({
    required this.species,
    required this.observations,
    required this.firstObservedAt,
  });

  /// Parses a `JournalSpeciesTallyOut` document.
  factory JournalSpeciesTallyOut.fromJson(Map<String, Object?> json) =>
      JournalSpeciesTallyOut(
        species: ObservationSpeciesOut.fromJson(json.obj('species')),
        observations: json.integer('observations'),
        firstObservedAt: json.time('first_observed_at'),
      );

  /// `species`.
  final ObservationSpeciesOut species;

  /// `observations`.
  final int observations;

  /// `first_observed_at`.
  final DateTime firstObservedAt;
}

/// `JournalCategoryOut`.
final class JournalCategoryOut {
  /// Creates a category section.
  const JournalCategoryOut({
    required this.categoryCode,
    required this.nameTr,
    required this.nameEn,
    required this.observations,
    required this.uniqueSpecies,
    required this.species,
  });

  /// Parses a `JournalCategoryOut` document.
  factory JournalCategoryOut.fromJson(Map<String, Object?> json) =>
      JournalCategoryOut(
        categoryCode: json.str('category_code'),
        nameTr: json.strOrNull('name_tr'),
        nameEn: json.strOrNull('name_en'),
        observations: json.integer('observations'),
        uniqueSpecies: json.integer('unique_species'),
        species: json.list('species', JournalSpeciesTallyOut.fromJson),
      );

  /// `category_code`.
  final String categoryCode;

  /// `name_tr`.
  final String? nameTr;

  /// `name_en`.
  final String? nameEn;

  /// `observations`.
  final int observations;

  /// `unique_species`.
  final int uniqueSpecies;

  /// `species`.
  final List<JournalSpeciesTallyOut> species;
}

/// `JournalSummaryOut`.
final class JournalSummaryOut {
  /// Creates a summary.
  const JournalSummaryOut({required this.totals, required this.categories});

  /// Parses a `JournalSummaryOut` document.
  factory JournalSummaryOut.fromJson(Map<String, Object?> json) =>
      JournalSummaryOut(
        totals: JournalTotalsOut.fromJson(json.obj('totals')),
        categories: json.list('categories', JournalCategoryOut.fromJson),
      );

  /// `totals`.
  final JournalTotalsOut totals;

  /// `categories`.
  final List<JournalCategoryOut> categories;
}

/// `BadgeBriefOut`.
final class BadgeBriefOut {
  /// Creates a brief.
  const BadgeBriefOut({
    required this.id,
    required this.code,
    required this.nameTr,
    required this.nameEn,
    required this.tier,
    required this.iconUrl,
    required this.isActive,
  });

  /// Parses a `BadgeBriefOut` document.
  factory BadgeBriefOut.fromJson(Map<String, Object?> json) => BadgeBriefOut(
    id: json.str('id'),
    code: json.str('code'),
    nameTr: json.str('name_tr'),
    nameEn: json.str('name_en'),
    tier: BadgeTier.fromWire(json.strOrNull('tier')),
    iconUrl: json.strOrNull('icon_url'),
    isActive: json.boolean('is_active'),
  );

  /// `id`.
  final String id;

  /// `code`.
  final String code;

  /// `name_tr`.
  final String nameTr;

  /// `name_en`.
  final String nameEn;

  /// `tier`.
  final BadgeTier tier;

  /// `icon_url`.
  final String? iconUrl;

  /// `is_active`.
  final bool isActive;
}

/// `AwardContestOut`: the contest a badge was won in.
final class AwardContestOut {
  /// Creates a contest brief.
  const AwardContestOut({
    required this.id,
    required this.slug,
    required this.title,
  });

  /// Parses an `AwardContestOut` document (status fields are not shown).
  factory AwardContestOut.fromJson(Map<String, Object?> json) =>
      AwardContestOut(
        id: json.str('id'),
        slug: json.str('slug'),
        title: json.str('title'),
      );

  /// `id`.
  final String id;

  /// `slug`.
  final String slug;

  /// `title`.
  final String title;
}

/// `AwardOut`: one earned badge.
final class AwardOut {
  /// Creates an award.
  const AwardOut({
    required this.id,
    required this.badge,
    required this.awardedAt,
    required this.contest,
  });

  /// Parses an `AwardOut` document.
  factory AwardOut.fromJson(Map<String, Object?> json) => AwardOut(
    id: json.str('id'),
    badge: BadgeBriefOut.fromJson(json.obj('badge')),
    awardedAt: json.time('awarded_at'),
    contest: json.objOrNull('contest') == null
        ? null
        : AwardContestOut.fromJson(json.obj('contest')),
  );

  /// `id`.
  final String id;

  /// `badge`.
  final BadgeBriefOut badge;

  /// `awarded_at`.
  final DateTime awardedAt;

  /// `contest`.
  final AwardContestOut? contest;
}

/// `BadgeCriterionOut`.
final class BadgeCriterionOut {
  /// Creates a criterion.
  const BadgeCriterionOut({required this.ruleType, required this.params});

  /// Parses a `BadgeCriterionOut` document.
  factory BadgeCriterionOut.fromJson(Map<String, Object?> json) =>
      BadgeCriterionOut(
        ruleType: json.str('rule_type'),
        params: json.obj('params'),
      );

  /// `rule_type`.
  final String ruleType;

  /// `params`.
  final Map<String, Object?> params;

  /// An integer parameter, `null` when absent.
  int? intParam(String key) {
    final value = params[key];
    return value is num ? value.toInt() : null;
  }
}

/// `BadgeOut`: one catalogue badge.
final class BadgeOut {
  /// Creates a badge.
  const BadgeOut({
    required this.id,
    required this.code,
    required this.nameTr,
    required this.descriptionTr,
    required this.tier,
    required this.iconUrl,
    required this.isRepeatable,
    required this.sortOrder,
    required this.criterion,
  });

  /// Parses a `BadgeOut` document.
  factory BadgeOut.fromJson(Map<String, Object?> json) => BadgeOut(
    id: json.str('id'),
    code: json.str('code'),
    nameTr: json.str('name_tr'),
    descriptionTr: json.strOrNull('description_tr'),
    tier: BadgeTier.fromWire(json.strOrNull('tier')),
    iconUrl: json.strOrNull('icon_url'),
    isRepeatable: json.boolean('is_repeatable'),
    sortOrder: json.integer('sort_order'),
    criterion: BadgeCriterionOut.fromJson(json.obj('criterion')),
  );

  /// `id`.
  final String id;

  /// `code`.
  final String code;

  /// `name_tr`.
  final String nameTr;

  /// `description_tr`.
  final String? descriptionTr;

  /// `tier`.
  final BadgeTier tier;

  /// `icon_url`.
  final String? iconUrl;

  /// `is_repeatable`.
  final bool isRepeatable;

  /// `sort_order`.
  final int sortOrder;

  /// `criterion`.
  final BadgeCriterionOut criterion;
}
