/// DTOs of contests, announcements and community events (S15-S20), field
/// names as in `openapi_phase4.json`.
library;

import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/user.dart';

/// `ContestStatus`.
enum ContestStatus {
  draft('draft'),
  scheduled('scheduled'),
  active('active'),
  finished('finished'),
  archived('archived'),
  unknown('');

  const ContestStatus(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static ContestStatus fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);

  /// Whether `POST /contests/{slug}/join` is accepted.
  bool get canJoin => this == scheduled || this == active;
}

/// The `status` filter of `GET /contests` (a list tab, not a status).
enum ContestListTab {
  /// Active contests.
  active('active'),

  /// Scheduled contests.
  upcoming('upcoming'),

  /// Finished and archived contests.
  past('past');

  const ContestListTab(this.wire);

  /// Query value.
  final String wire;
}

/// `ContestScoring`.
enum ContestScoring {
  uniqueSpecies('unique_species'),
  verifiedCount('verified_count'),
  rarityWeighted('rarity_weighted'),
  endemicCount('endemic_count'),
  unknown('');

  const ContestScoring(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static ContestScoring fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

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

/// `EntryStatus`.
enum EntryStatus {
  counted('counted'),
  pending('pending'),
  disqualified('disqualified'),
  unknown('');

  const EntryStatus(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static EntryStatus fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `AnnouncementKind`.
enum AnnouncementKind {
  system('system'),
  contest('contest'),
  event('event'),
  maintenance('maintenance'),
  unknown('');

  const AnnouncementKind(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static AnnouncementKind fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `EventKind`.
enum EventKind {
  fieldTrip('field_trip'),
  workshop('workshop'),
  bioblitz('bioblitz'),
  ceremony('ceremony'),
  online('online'),
  other('other'),
  unknown('');

  const EventKind(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static EventKind fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `EventStatus`.
enum EventStatus {
  draft('draft'),
  published('published'),
  cancelled('cancelled'),
  completed('completed'),
  unknown('');

  const EventStatus(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static EventStatus fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// The `when` filter of `GET /events`.
enum EventListTab {
  /// Published events that have not ended.
  upcoming('upcoming'),

  /// Completed or ended events.
  past('past');

  const EventListTab(this.wire);

  /// Query value.
  final String wire;
}

/// `PrizeBadgeOut`.
final class PrizeBadgeOut {
  /// Creates a prize badge.
  const PrizeBadgeOut({
    required this.id,
    required this.code,
    required this.nameTr,
    required this.nameEn,
    required this.tier,
    required this.iconUrl,
    required this.isActive,
  });

  /// Parses a `PrizeBadgeOut` document.
  factory PrizeBadgeOut.fromJson(Map<String, Object?> json) => PrizeBadgeOut(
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

/// `ContestBriefOut`: a contest linked from an announcement or event.
final class ContestBriefOut {
  /// Creates a brief.
  const ContestBriefOut({
    required this.id,
    required this.slug,
    required this.title,
    required this.status,
  });

  /// Parses a `ContestBriefOut` document.
  factory ContestBriefOut.fromJson(Map<String, Object?> json) =>
      ContestBriefOut(
        id: json.str('id'),
        slug: json.str('slug'),
        title: json.str('title'),
        status: ContestStatus.fromWire(json.strOrNull('status')),
      );

  /// `id`.
  final String id;

  /// `slug`.
  final String slug;

  /// `title`.
  final String title;

  /// `status`.
  final ContestStatus status;
}

/// `EventBriefOut`: an event linked from an announcement.
final class EventBriefOut {
  /// Creates a brief.
  const EventBriefOut({
    required this.id,
    required this.slug,
    required this.title,
  });

  /// Parses an `EventBriefOut` document.
  factory EventBriefOut.fromJson(Map<String, Object?> json) => EventBriefOut(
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

/// `ContestOut`: a contest card of `GET /contests`.
final class ContestOut {
  /// Creates a contest card.
  const ContestOut({
    required this.id,
    required this.slug,
    required this.title,
    required this.status,
    required this.startsAt,
    required this.endsAt,
    required this.scoringRule,
    required this.categories,
    required this.regionName,
    required this.endemicOnly,
    required this.coverUrl,
    required this.prizeBadge,
    required this.participantCount,
  });

  /// Parses a `ContestOut` document.
  factory ContestOut.fromJson(Map<String, Object?> json) => ContestOut(
    id: json.str('id'),
    slug: json.str('slug'),
    title: json.str('title'),
    status: ContestStatus.fromWire(json.strOrNull('status')),
    startsAt: json.time('starts_at'),
    endsAt: json.time('ends_at'),
    scoringRule: ContestScoring.fromWire(json.strOrNull('scoring_rule')),
    categories: json.strings('categories'),
    regionName: json.strOrNull('region_name'),
    endemicOnly: json.boolean('endemic_only'),
    coverUrl: json.strOrNull('cover_url'),
    prizeBadge: _prize(json),
    participantCount: json.integer('participant_count'),
  );

  /// `id`.
  final String id;

  /// `slug`.
  final String slug;

  /// `title`.
  final String title;

  /// `status`.
  final ContestStatus status;

  /// `starts_at`.
  final DateTime startsAt;

  /// `ends_at`.
  final DateTime endsAt;

  /// `scoring_rule`.
  final ContestScoring scoringRule;

  /// `categories` (category codes; empty means all).
  final List<String> categories;

  /// `region_name`.
  final String? regionName;

  /// `endemic_only`.
  final bool endemicOnly;

  /// `cover_url`.
  final String? coverUrl;

  /// `prize_badge`.
  final PrizeBadgeOut? prizeBadge;

  /// `participant_count`.
  final int participantCount;
}

PrizeBadgeOut? _prize(Map<String, Object?> json) {
  final prize = json.objOrNull('prize_badge');
  return prize == null ? null : PrizeBadgeOut.fromJson(prize);
}

/// `ContestPageOut`: a page of contests with the server time.
final class ContestPageOut {
  /// Creates a page.
  const ContestPageOut({
    required this.items,
    required this.nextCursor,
    required this.serverTime,
  });

  /// Parses a `ContestPageOut` document.
  factory ContestPageOut.fromJson(Map<String, Object?> json) => ContestPageOut(
    items: json.list('items', ContestOut.fromJson),
    nextCursor: json.strOrNull('next_cursor'),
    serverTime: json.time('server_time'),
  );

  /// `items`.
  final List<ContestOut> items;

  /// `next_cursor`.
  final String? nextCursor;

  /// `server_time`.
  final DateTime serverTime;
}

/// `ContestMeOut`: the caller's standing in a contest.
final class ContestMeOut {
  /// Creates a standing.
  const ContestMeOut({
    required this.joined,
    required this.score,
    required this.entryCount,
    required this.rank,
    required this.isWinner,
  });

  /// Parses a `ContestMeOut` document.
  factory ContestMeOut.fromJson(Map<String, Object?> json) => ContestMeOut(
    joined: json.boolean('joined'),
    score: json.dbl('score'),
    entryCount: json.integer('entry_count'),
    rank: json.integerOrNull('rank'),
    isWinner: json.boolean('is_winner'),
  );

  /// `joined`.
  final bool joined;

  /// `score`.
  final double score;

  /// `entry_count`.
  final int entryCount;

  /// `rank` (`null` when not joined).
  final int? rank;

  /// `is_winner` (only after finalisation).
  final bool isWinner;
}

ContestMeOut? _me(Map<String, Object?> json) {
  final me = json.objOrNull('me');
  return me == null ? null : ContestMeOut.fromJson(me);
}

/// `ContestDetailOut`: `GET /contests/{slug}`.
final class ContestDetailOut {
  /// Creates a contest detail.
  const ContestDetailOut({
    required this.contest,
    required this.description,
    required this.rulesText,
    required this.maxEntriesPerUser,
    required this.serverTime,
    required this.secondsRemaining,
    required this.finalizedAt,
    required this.me,
  });

  /// Parses a `ContestDetailOut` document.
  factory ContestDetailOut.fromJson(Map<String, Object?> json) =>
      ContestDetailOut(
        contest: ContestOut.fromJson(json),
        description: json.strOrNull('description'),
        rulesText: json.strOrNull('rules_text'),
        maxEntriesPerUser: json.integerOrNull('max_entries_per_user'),
        serverTime: json.time('server_time'),
        secondsRemaining: json.integerOrNull('seconds_remaining'),
        finalizedAt: json.timeOrNull('finalized_at'),
        me: _me(json),
      );

  /// The `ContestOut` fields.
  final ContestOut contest;

  /// `description`.
  final String? description;

  /// `rules_text`.
  final String? rulesText;

  /// `max_entries_per_user` (`null` = unlimited).
  final int? maxEntriesPerUser;

  /// `server_time`.
  final DateTime serverTime;

  /// `seconds_remaining` (to the start when scheduled, to the end when
  /// active, `null` otherwise).
  final int? secondsRemaining;

  /// `finalized_at`.
  final DateTime? finalizedAt;

  /// `me` (only with a token).
  final ContestMeOut? me;

  /// A copy with [me] replaced (after joining).
  ContestDetailOut withMe(ContestMeOut value) => ContestDetailOut(
    contest: contest,
    description: description,
    rulesText: rulesText,
    maxEntriesPerUser: maxEntriesPerUser,
    serverTime: serverTime,
    secondsRemaining: secondsRemaining,
    finalizedAt: finalizedAt,
    me: value,
  );
}

/// `LeaderboardItemOut`.
final class LeaderboardItemOut {
  /// Creates a row.
  const LeaderboardItemOut({
    required this.rank,
    required this.user,
    required this.score,
    required this.entryCount,
    required this.isWinner,
  });

  /// Parses a `LeaderboardItemOut` document.
  factory LeaderboardItemOut.fromJson(Map<String, Object?> json) =>
      LeaderboardItemOut(
        rank: json.integer('rank'),
        user: PublicUserOut.fromJsonOrNull(json['user']),
        score: json.dbl('score'),
        entryCount: json.integer('entry_count'),
        isWinner: json.boolean('is_winner'),
      );

  /// `rank`.
  final int rank;

  /// `user` (`null`: hidden participant).
  final PublicUserOut? user;

  /// `score`.
  final double score;

  /// `entry_count`.
  final int entryCount;

  /// `is_winner`.
  final bool isWinner;
}

/// `LeaderboardOut`: `GET /contests/{slug}/leaderboard`.
final class LeaderboardOut {
  /// Creates a leaderboard.
  const LeaderboardOut({
    required this.items,
    required this.me,
    required this.finalized,
  });

  /// Parses a `LeaderboardOut` document.
  factory LeaderboardOut.fromJson(Map<String, Object?> json) => LeaderboardOut(
    items: json.list('items', LeaderboardItemOut.fromJson),
    me: _me(json),
    finalized: json.boolean('finalized'),
  );

  /// `items` (at most 100).
  final List<LeaderboardItemOut> items;

  /// `me`.
  final ContestMeOut? me;

  /// `finalized`.
  final bool finalized;
}

/// `EntryObservationOut`: the observation behind a contest entry.
final class EntryObservationOut {
  /// Creates an entry observation.
  const EntryObservationOut({
    required this.id,
    required this.species,
    required this.categoryCode,
    required this.observedAt,
    required this.verifiedAt,
    required this.media,
    required this.location,
  });

  /// Parses an `EntryObservationOut` document.
  factory EntryObservationOut.fromJson(Map<String, Object?> json) {
    final species = json.objOrNull('species');
    return EntryObservationOut(
      id: json.str('id'),
      species: species == null ? null : ObservationSpeciesOut.fromJson(species),
      categoryCode: json.strOrNull('category_code'),
      observedAt: json.time('observed_at'),
      verifiedAt: json.timeOrNull('verified_at'),
      media: ObservationMediaOut.fromJson(json.obj('media')),
      location: ObservationLocationOut.fromJson(json.obj('location')),
    );
  }

  /// `id`.
  final String id;

  /// `species`.
  final ObservationSpeciesOut? species;

  /// `category_code`.
  final String? categoryCode;

  /// `observed_at`.
  final DateTime observedAt;

  /// `verified_at`.
  final DateTime? verifiedAt;

  /// `media`.
  final ObservationMediaOut media;

  /// `location` (never shown as numbers).
  final ObservationLocationOut location;
}

/// `ContestEntryOut`: one of the caller's entries.
final class ContestEntryOut {
  /// Creates an entry.
  const ContestEntryOut({
    required this.observationId,
    required this.status,
    required this.points,
    required this.createdAt,
    required this.observation,
  });

  /// Parses a `ContestEntryOut` document.
  factory ContestEntryOut.fromJson(Map<String, Object?> json) {
    final observation = json.objOrNull('observation');
    return ContestEntryOut(
      observationId: json.str('observation_id'),
      status: EntryStatus.fromWire(json.strOrNull('status')),
      points: json.dbl('points'),
      createdAt: json.time('created_at'),
      observation: observation == null
          ? null
          : EntryObservationOut.fromJson(observation),
    );
  }

  /// `observation_id`.
  final String observationId;

  /// `status`.
  final EntryStatus status;

  /// `points`.
  final double points;

  /// `created_at`.
  final DateTime createdAt;

  /// `observation` (`null` when it no longer exists).
  final EntryObservationOut? observation;
}

/// `AnnouncementOut`.
final class AnnouncementOut {
  /// Creates an announcement.
  const AnnouncementOut({
    required this.id,
    required this.title,
    required this.body,
    required this.kind,
    required this.isPinned,
    required this.publishedAt,
    required this.expiresAt,
    required this.contest,
    required this.event,
  });

  /// Parses an `AnnouncementOut` document.
  factory AnnouncementOut.fromJson(Map<String, Object?> json) {
    final contest = json.objOrNull('contest');
    final event = json.objOrNull('event');
    return AnnouncementOut(
      id: json.str('id'),
      title: json.str('title'),
      body: json.str('body'),
      kind: AnnouncementKind.fromWire(json.strOrNull('kind')),
      isPinned: json.boolean('is_pinned'),
      publishedAt: json.time('published_at'),
      expiresAt: json.timeOrNull('expires_at'),
      contest: contest == null ? null : ContestBriefOut.fromJson(contest),
      event: event == null ? null : EventBriefOut.fromJson(event),
    );
  }

  /// `id`.
  final String id;

  /// `title`.
  final String title;

  /// `body` (plain text; never rendered as markup).
  final String body;

  /// `kind`.
  final AnnouncementKind kind;

  /// `is_pinned`.
  final bool isPinned;

  /// `published_at`.
  final DateTime publishedAt;

  /// `expires_at`.
  final DateTime? expiresAt;

  /// `contest`.
  final ContestBriefOut? contest;

  /// `event`.
  final EventBriefOut? event;
}

/// `MeetingPointOut`: a public place chosen by the organisers (not an
/// observation). Drawn as a marker on a small map; never shown as numbers
/// (TASK.md P8).
final class MeetingPointOut {
  /// Creates a meeting point.
  const MeetingPointOut({required this.latitude, required this.longitude});

  /// Parses a `MeetingPointOut` document.
  factory MeetingPointOut.fromJson(Map<String, Object?> json) =>
      MeetingPointOut(
        latitude: json.dbl('latitude'),
        longitude: json.dbl('longitude'),
      );

  /// `latitude`.
  final double latitude;

  /// `longitude`.
  final double longitude;

  @override
  String toString() => 'MeetingPointOut(redacted)';
}

/// `EventOut`: an event card of `GET /events`.
final class EventOut {
  /// Creates an event card.
  const EventOut({
    required this.id,
    required this.slug,
    required this.title,
    required this.kind,
    required this.status,
    required this.startsAt,
    required this.endsAt,
    required this.locationName,
    required this.meetingPoint,
    required this.coverUrl,
    required this.contest,
  });

  /// Parses an `EventOut` document.
  factory EventOut.fromJson(Map<String, Object?> json) {
    final contest = json.objOrNull('contest');
    final meeting = json.objOrNull('meeting_point');
    return EventOut(
      id: json.str('id'),
      slug: json.str('slug'),
      title: json.str('title'),
      kind: EventKind.fromWire(json.strOrNull('kind')),
      status: EventStatus.fromWire(json.strOrNull('status')),
      startsAt: json.time('starts_at'),
      endsAt: json.time('ends_at'),
      locationName: json.strOrNull('location_name'),
      meetingPoint: meeting == null ? null : MeetingPointOut.fromJson(meeting),
      coverUrl: json.strOrNull('cover_url'),
      contest: contest == null ? null : ContestBriefOut.fromJson(contest),
    );
  }

  /// `id`.
  final String id;

  /// `slug`.
  final String slug;

  /// `title`.
  final String title;

  /// `kind`.
  final EventKind kind;

  /// `status`.
  final EventStatus status;

  /// `starts_at`.
  final DateTime startsAt;

  /// `ends_at`.
  final DateTime endsAt;

  /// `location_name` (the textual place).
  final String? locationName;

  /// `meeting_point`.
  final MeetingPointOut? meetingPoint;

  /// Whether `meeting_point` is set.
  bool get hasMeetingPoint => meetingPoint != null;

  /// `cover_url`.
  final String? coverUrl;

  /// `contest`.
  final ContestBriefOut? contest;
}

/// `GalleryItemOut`: an archive photo of an event.
final class GalleryItemOut {
  /// Creates a gallery photo.
  const GalleryItemOut({
    required this.media,
    required this.caption,
    required this.position,
    required this.observationId,
    required this.observer,
  });

  /// Parses a `GalleryItemOut` document.
  factory GalleryItemOut.fromJson(Map<String, Object?> json) => GalleryItemOut(
    media: ObservationMediaOut.fromJson(json.obj('media')),
    caption: json.strOrNull('caption'),
    position: json.integer('position'),
    observationId: json.strOrNull('observation_id'),
    observer: PublicUserOut.fromJsonOrNull(json['observer']),
  );

  /// `media`.
  final ObservationMediaOut media;

  /// `caption`.
  final String? caption;

  /// `position`.
  final int position;

  /// `observation_id`.
  final String? observationId;

  /// `observer`.
  final PublicUserOut? observer;
}

/// `EventWinnerOut`.
final class EventWinnerOut {
  /// Creates a winner row.
  const EventWinnerOut({
    required this.rank,
    required this.score,
    required this.user,
  });

  /// Parses an `EventWinnerOut` document.
  factory EventWinnerOut.fromJson(Map<String, Object?> json) => EventWinnerOut(
    rank: json.integer('rank'),
    score: json.dbl('score'),
    user: PublicUserOut.fromJsonOrNull(json['user']),
  );

  /// `rank`.
  final int rank;

  /// `score`.
  final double score;

  /// `user` (`null`: hidden participant).
  final PublicUserOut? user;
}

/// `EventWinnersOut`.
final class EventWinnersOut {
  /// Creates a winners summary.
  const EventWinnersOut({
    required this.contestId,
    required this.finalizedAt,
    required this.winners,
  });

  /// Parses an `EventWinnersOut` document.
  factory EventWinnersOut.fromJson(Map<String, Object?> json) =>
      EventWinnersOut(
        contestId: json.str('contest_id'),
        finalizedAt: json.time('finalized_at'),
        winners: json.list('winners', EventWinnerOut.fromJson),
      );

  /// `contest_id`.
  final String contestId;

  /// `finalized_at`.
  final DateTime finalizedAt;

  /// `winners`.
  final List<EventWinnerOut> winners;
}

/// `EventDetailOut`: `GET /events/{slug}`.
final class EventDetailOut {
  /// Creates an event detail.
  const EventDetailOut({
    required this.event,
    required this.description,
    required this.gallery,
    required this.winnersSummary,
  });

  /// Parses an `EventDetailOut` document; the gallery is sorted by
  /// `position`.
  factory EventDetailOut.fromJson(Map<String, Object?> json) {
    final winners = json.objOrNull('winners_summary');
    final gallery = [...json.list('gallery', GalleryItemOut.fromJson)]
      ..sort((a, b) => a.position.compareTo(b.position));
    return EventDetailOut(
      event: EventOut.fromJson(json),
      description: json.strOrNull('description'),
      gallery: List.unmodifiable(gallery),
      winnersSummary: winners == null
          ? null
          : EventWinnersOut.fromJson(winners),
    );
  }

  /// The `EventOut` fields.
  final EventOut event;

  /// `description`.
  final String? description;

  /// `gallery`, ordered by `position`.
  final List<GalleryItemOut> gallery;

  /// `winners_summary`.
  final EventWinnersOut? winnersSummary;
}
