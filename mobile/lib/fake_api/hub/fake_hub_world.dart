/// Fake contests, announcements and community events.
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fixture_images.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';

/// A participant's standing in a fake contest.
final class FakeStanding {
  /// Creates a standing.
  FakeStanding(this.userId, {this.score = 0, this.entryCount = 0});

  /// Participant user id.
  final String userId;

  /// Score.
  double score;

  /// Number of entries.
  int entryCount;
}

/// One entry of a participant.
final class FakeEntry {
  /// Creates an entry.
  FakeEntry(this.observationId, this.status, this.points, this.createdAt);

  /// Observation id.
  final String observationId;

  /// Entry status.
  final EntryStatus status;

  /// Points.
  final double points;

  /// Created time.
  final DateTime createdAt;
}

/// A fake contest; its status follows the fake clock.
final class FakeContest {
  /// Creates a contest.
  FakeContest({
    required this.id,
    required this.slug,
    required this.title,
    required this.startsAt,
    required this.endsAt,
    required this.scoring,
    required this.categories,
    required this.description,
    required this.rulesText,
    this.regionName,
    this.endemicOnly = false,
    this.coverUrl,
    this.prize,
    this.maxEntries,
    this.finalizedAt,
    this.archived = false,
  });

  /// `id`.
  final String id;

  /// `slug`.
  final String slug;

  /// `title`.
  final String title;

  /// `starts_at`.
  final DateTime startsAt;

  /// `ends_at`.
  final DateTime endsAt;

  /// `scoring_rule`.
  final ContestScoring scoring;

  /// `categories`.
  final List<String> categories;

  /// `description`.
  final String description;

  /// `rules_text`.
  final String rulesText;

  /// `region_name`.
  final String? regionName;

  /// `endemic_only`.
  final bool endemicOnly;

  /// `cover_url`.
  final String? coverUrl;

  /// `prize_badge`.
  final PrizeBadgeOut? prize;

  /// `max_entries_per_user`.
  final int? maxEntries;

  /// `finalized_at`.
  final DateTime? finalizedAt;

  /// Archived by a moderator.
  final bool archived;

  /// Standings in insertion order.
  final List<FakeStanding> standings = [];

  /// Entries by user id.
  final Map<String, List<FakeEntry>> entries = {};

  /// Status at [now] (the server moves it about once a minute).
  ContestStatus statusAt(DateTime now) {
    if (archived) {
      return ContestStatus.archived;
    }
    if (now.isBefore(startsAt)) {
      return ContestStatus.scheduled;
    }
    if (now.isBefore(endsAt)) {
      return ContestStatus.active;
    }
    return ContestStatus.finished;
  }
}

/// A fake community event.
final class FakeEvent {
  /// Creates an event.
  FakeEvent({
    required this.id,
    required this.slug,
    required this.title,
    required this.kind,
    required this.startsAt,
    required this.endsAt,
    required this.description,
    this.locationName,
    this.meetingPoint,
    this.coverUrl,
    this.contestSlug,
    this.completed = false,
    this.cancelled = false,
    this.galleryObservationIds = const [],
  });

  /// `id`.
  final String id;

  /// `slug`.
  final String slug;

  /// `title`.
  final String title;

  /// `kind`.
  final EventKind kind;

  /// `starts_at`.
  final DateTime startsAt;

  /// `ends_at`.
  final DateTime endsAt;

  /// `description`.
  final String description;

  /// `location_name`.
  final String? locationName;

  /// The organisers' public meeting point.
  final MeetingPointOut? meetingPoint;

  /// `cover_url`.
  final String? coverUrl;

  /// Linked contest slug.
  final String? contestSlug;

  /// Marked completed by a moderator.
  final bool completed;

  /// Cancelled by a moderator.
  final bool cancelled;

  /// Observations whose photos form the archive gallery, in position
  /// order.
  final List<String> galleryObservationIds;
}

/// Contests, announcements and events of one [FakeBackend]; rebuilt on
/// `reseed`.
final class FakeHubWorld {
  FakeHubWorld._(this.backend) {
    backend.addResetListener(_seed);
    _seed();
  }

  /// The world of [backend] (one per backend).
  static FakeHubWorld of(FakeBackend backend) =>
      _worlds[backend] ??= FakeHubWorld._(backend);

  static final Expando<FakeHubWorld> _worlds = Expando();

  /// The core fake backend.
  final FakeBackend backend;

  /// Contests by slug.
  final Map<String, FakeContest> contests = {};

  /// Published announcements, pinned first then newest.
  final List<AnnouncementOut> announcements = [];

  /// Published events by slug.
  final Map<String, FakeEvent> events = {};

  void _seed() {
    contests.clear();
    announcements.clear();
    events.clear();
    final now = backend.now;
    final ids = backend.userIdsByKey;
    final demo = ids['demo']!;
    final expert = ids['expert']!;
    final elif = ids['elif']!;
    final can = ids['can']!;

    final active = FakeContest(
      id: backend.nextId(),
      slug: 'bahar-cicekleri-avi',
      title: 'Bahar Çiçekleri Avı',
      startsAt: now.subtract(const Duration(days: 4)),
      endsAt: now.add(const Duration(days: 3, hours: 5)),
      scoring: ContestScoring.uniqueSpecies,
      categories: const ['flower', 'plant'],
      regionName: 'Ege',
      coverUrl: FixtureImages.url('event_1'),
      description:
          'Baharın ilk çiçeklerini fotoğrafla; en çok farklı türü kaydeden '
          'kazanır.',
      rulesText:
          'Çiçek ve bitki kategorilerindeki her farklı tür bir puandır. '
          'Yalnızca doğrulanmış ve herkese açık gözlemler sayılır.',
      maxEntries: 20,
      prize: PrizeBadgeOut(
        id: backend.nextId(),
        code: 'bahar_cicekleri_2026',
        nameTr: 'Bahar Çiçekleri Ödülü',
        nameEn: 'Spring Flowers Prize',
        tier: BadgeTier.gold,
        iconUrl: null,
        isActive: true,
      ),
    );
    active.standings.addAll([
      FakeStanding(expert, score: 6, entryCount: 7),
      FakeStanding(elif, score: 4, entryCount: 4),
      FakeStanding(can, score: 2, entryCount: 3),
    ]);

    final scheduled = FakeContest(
      id: backend.nextId(),
      slug: 'kus-gocu-haftasi',
      title: 'Kuş Göçü Haftası',
      startsAt: now.add(const Duration(days: 5, hours: 2)),
      endsAt: now.add(const Duration(days: 12)),
      scoring: ContestScoring.verifiedCount,
      categories: const ['animal'],
      coverUrl: FixtureImages.url('event_2'),
      description: 'Göç yollarındaki kuşları ve diğer hayvanları gözlemle.',
      rulesText: 'Hayvan kategorisindeki her doğrulanmış gözlem bir puandır.',
    );
    scheduled.standings.add(FakeStanding(elif));

    final finished = FakeContest(
      id: backend.nextId(),
      slug: 'endemik-flora-haftasi',
      title: 'Endemik Flora Haftası',
      startsAt: now.subtract(const Duration(days: 20)),
      endsAt: now.subtract(const Duration(days: 13)),
      scoring: ContestScoring.endemicCount,
      categories: const ['flower', 'plant'],
      regionName: 'Manisa',
      endemicOnly: true,
      coverUrl: FixtureImages.url('event_3'),
      description:
          'Spil Dağı ve çevresinin endemik çiçeklerini ve bitkilerini belgele.',
      rulesText:
          'Yalnızca bölgede çekilmiş, doğrulanmış ve herkese açık endemik '
          'gözlemler sayılır.',
      maxEntries: 2,
      finalizedAt: now.subtract(const Duration(days: 11)),
      prize: PrizeBadgeOut(
        id: backend.nextId(),
        code: 'endemik_flora_2026',
        nameTr: 'Endemik Flora Ödülü',
        nameEn: 'Endemic Flora Prize',
        tier: BadgeTier.special,
        iconUrl: null,
        isActive: false,
      ),
    );
    finished.standings.addAll([
      FakeStanding(demo, score: 2, entryCount: 3),
      FakeStanding(expert, score: 1, entryCount: 1),
      FakeStanding(can, score: 1, entryCount: 1),
    ]);
    final demoObservations = backend
        .observationsOf(demo)
        .where(
          (o) =>
              o.status == ObservationStatus.verified &&
              o.visibility == ContentVisibility.public,
        )
        .take(3)
        .toList();
    finished.entries[demo] = [
      for (var i = 0; i < demoObservations.length; i++)
        FakeEntry(
          demoObservations[i].id,
          i < 2 ? EntryStatus.counted : EntryStatus.disqualified,
          i < 2 ? 1 : 0,
          finished.startsAt.add(Duration(days: i + 1)),
        ),
    ];

    final archived = FakeContest(
      id: backend.nextId(),
      slug: 'bahar-biyoblitz-2025',
      title: 'Bahar BiyoBlitz 2025',
      startsAt: now.subtract(const Duration(days: 300)),
      endsAt: now.subtract(const Duration(days: 293)),
      scoring: ContestScoring.rarityWeighted,
      categories: const [],
      coverUrl: FixtureImages.url('event_4'),
      description: 'Bir haftada olabildiğince çok canlıyı kaydettik.',
      rulesText: 'Her yeni tür nadirliğine göre puan alır.',
      finalizedAt: now.subtract(const Duration(days: 290)),
      archived: true,
    );
    archived.standings.addAll([
      FakeStanding(elif, score: 5.4, entryCount: 6),
      FakeStanding(demo, score: 3.2, entryCount: 4),
    ]);

    for (final c in [active, scheduled, finished, archived]) {
      contests[c.slug] = c;
    }

    final ceremony = FakeEvent(
      id: backend.nextId(),
      slug: 'endemik-flora-odul-toreni',
      title: 'Endemik Flora Haftası Ödül Töreni',
      kind: EventKind.ceremony,
      startsAt: now.subtract(const Duration(days: 9, hours: 2)),
      endsAt: now.subtract(const Duration(days: 9)),
      description: 'Endemik Flora Haftası kazananları ödüllerini aldı.',
      locationName: 'Manisa Kültür ve Sanat Merkezi',
      coverUrl: FixtureImages.url('event_5'),
      contestSlug: finished.slug,
      completed: true,
      galleryObservationIds: [for (final o in demoObservations) o.id],
    );
    final walk = FakeEvent(
      id: backend.nextId(),
      slug: 'spil-dagi-bahar-yuruyusu',
      title: 'Spil Dağı Bahar Yürüyüşü',
      kind: EventKind.fieldTrip,
      startsAt: now.add(const Duration(days: 6)),
      endsAt: now.add(const Duration(days: 6, hours: 6)),
      description:
          "Rehber eşliğinde Spil Dağı'nın endemik çiçeklerini tanıma "
          'yürüyüşü.',
      locationName: 'Spil Dağı Milli Parkı girişi',
      meetingPoint: const MeetingPointOut(
        latitude: 38.5833,
        longitude: 27.3611,
      ),
      coverUrl: FixtureImages.url('event_6'),
    );
    final workshop = FakeEvent(
      id: backend.nextId(),
      slug: 'fotograf-atolyesi',
      title: 'Doğa Fotoğrafçılığı Atölyesi',
      kind: EventKind.online,
      startsAt: now.add(const Duration(days: 2)),
      endsAt: now.add(const Duration(days: 2, hours: 2)),
      description: 'Telefonla iyi bir gözlem fotoğrafı çekmenin püf noktaları.',
      cancelled: true,
    );
    for (final e in [walk, workshop, ceremony]) {
      events[e.slug] = e;
    }

    announcements.addAll([
      AnnouncementOut(
        id: backend.nextId(),
        title: "Circuif'e hoş geldin!",
        body:
            'Doğada gördüklerini fotoğrafla, doğrulanmış gözlemlerle keşif '
            'ajandanı doldur.\nKurallar için: https://example.org/kurallar',
        kind: AnnouncementKind.system,
        isPinned: true,
        publishedAt: now.subtract(const Duration(days: 30)),
        expiresAt: null,
        contest: null,
        event: null,
      ),
      AnnouncementOut(
        id: backend.nextId(),
        title: 'Bahar Çiçekleri Avı başladı',
        body: 'Baharın ilk çiçeklerini fotoğrafla, farklı türlerle puan topla.',
        kind: AnnouncementKind.contest,
        isPinned: false,
        publishedAt: now.subtract(const Duration(days: 4)),
        expiresAt: active.endsAt,
        contest: _brief(active),
        event: null,
      ),
      AnnouncementOut(
        id: backend.nextId(),
        title: "Spil Dağı Bahar Yürüyüşü'ne katıl",
        body: 'Rehberli yürüyüş için buluşma yeri milli park girişi.',
        kind: AnnouncementKind.event,
        isPinned: false,
        publishedAt: now.subtract(const Duration(days: 2)),
        expiresAt: null,
        contest: null,
        event: EventBriefOut(id: walk.id, slug: walk.slug, title: walk.title),
      ),
      AnnouncementOut(
        id: backend.nextId(),
        title: 'Planlı bakım',
        body: 'Pazar gecesi kısa bir bakım çalışması yapılacak.',
        kind: AnnouncementKind.maintenance,
        isPinned: false,
        publishedAt: now.subtract(const Duration(days: 1)),
        expiresAt: now.add(const Duration(days: 5)),
        contest: null,
        event: null,
      ),
    ]);
    announcements.sort((a, b) {
      if (a.isPinned != b.isPinned) {
        return a.isPinned ? -1 : 1;
      }
      return b.publishedAt.compareTo(a.publishedAt);
    });
  }

  ContestBriefOut _brief(FakeContest c) => ContestBriefOut(
    id: c.id,
    slug: c.slug,
    title: c.title,
    status: c.statusAt(backend.now),
  );

  /// The contest [slug]; 404 `contest_not_found` otherwise.
  FakeContest requireContest(String slug) {
    final contest = contests[slug];
    if (contest == null) {
      throw const ProblemException(status: 404, code: 'contest_not_found');
    }
    return contest;
  }

  /// Contests of [tab] in server order.
  List<FakeContest> contestList(ContestListTab tab) {
    final now = backend.now;
    final list = contests.values.where((c) {
      final status = c.statusAt(now);
      return switch (tab) {
        ContestListTab.active => status == ContestStatus.active,
        ContestListTab.upcoming => status == ContestStatus.scheduled,
        ContestListTab.past =>
          status == ContestStatus.finished || status == ContestStatus.archived,
      };
    }).toList();
    if (tab == ContestListTab.past) {
      list.sort((a, b) => b.endsAt.compareTo(a.endsAt));
    } else {
      list.sort((a, b) => a.startsAt.compareTo(b.startsAt));
    }
    return list;
  }

  /// The `ContestOut` card of [c].
  ContestOut card(FakeContest c) => ContestOut(
    id: c.id,
    slug: c.slug,
    title: c.title,
    status: c.statusAt(backend.now),
    startsAt: c.startsAt,
    endsAt: c.endsAt,
    scoringRule: c.scoring,
    categories: c.categories,
    regionName: c.regionName,
    endemicOnly: c.endemicOnly,
    coverUrl: c.coverUrl,
    prizeBadge: c.prize,
    participantCount: c.standings.length,
  );

  /// Ranked standings: score descending, ties by join order (the first
  /// to score stays ahead); ranks are positions in this list.
  List<FakeStanding> ranked(FakeContest c) {
    final order = {
      for (var i = 0; i < c.standings.length; i++) c.standings[i]: i,
    };
    return [...c.standings]..sort((a, b) {
      final byScore = b.score.compareTo(a.score);
      return byScore != 0 ? byScore : order[a]!.compareTo(order[b]!);
    });
  }

  /// The `me` block of [userId].
  ContestMeOut me(FakeContest c, String userId) {
    final ranked = this.ranked(c);
    final index = ranked.indexWhere((s) => s.userId == userId);
    if (index < 0) {
      return const ContestMeOut(
        joined: false,
        score: 0,
        entryCount: 0,
        rank: null,
        isWinner: false,
      );
    }
    final standing = ranked[index];
    return ContestMeOut(
      joined: true,
      score: standing.score,
      entryCount: standing.entryCount,
      rank: index + 1,
      isWinner: c.finalizedAt != null && index < 3,
    );
  }

  /// The detail of [c] for [userId].
  ContestDetailOut detail(FakeContest c, String userId) {
    final now = backend.now;
    final status = c.statusAt(now);
    final target = switch (status) {
      ContestStatus.scheduled => c.startsAt,
      ContestStatus.active => c.endsAt,
      _ => null,
    };
    final seconds = target?.difference(now).inSeconds;
    return ContestDetailOut(
      contest: card(c),
      description: c.description,
      rulesText: c.rulesText,
      maxEntriesPerUser: c.maxEntries,
      serverTime: now,
      secondsRemaining: seconds == null ? null : (seconds < 0 ? 0 : seconds),
      finalizedAt: c.finalizedAt,
      me: me(c, userId),
    );
  }

  /// `POST /contests/{slug}/join` (idempotent).
  ContestMeOut join(FakeContest c, String userId) {
    if (!c.statusAt(backend.now).canJoin) {
      throw const ProblemException(status: 409, code: 'contest_closed');
    }
    if (!c.standings.any((s) => s.userId == userId)) {
      c.standings.add(FakeStanding(userId));
    }
    return me(c, userId);
  }

  /// The leaderboard of [c] for [userId].
  LeaderboardOut leaderboard(FakeContest c, String userId, int limit) {
    final ranked = this.ranked(c);
    final items = <LeaderboardItemOut>[];
    for (var i = 0; i < ranked.length && i < limit && i < 100; i++) {
      final s = ranked[i];
      items.add(
        LeaderboardItemOut(
          rank: i + 1,
          user: _leaderboardUser(s.userId),
          score: s.score,
          entryCount: s.entryCount,
          isWinner: c.finalizedAt != null && i < 3,
        ),
      );
    }
    return LeaderboardOut(
      items: items,
      me: me(c, userId),
      finalized: c.finalizedAt != null,
    );
  }

  /// Private profiles hide from leaderboards in the fake world.
  PublicUserOut? _leaderboardUser(String userId) {
    final user = backend.users[userId];
    if (user == null ||
        !user.isActive ||
        user.profileVisibility != ContentVisibility.public) {
      return null;
    }
    return user.toPublic();
  }

  /// The entries of [userId] in [c].
  List<ContestEntryOut> entriesOf(FakeContest c, String userId) => [
    for (final e in c.entries[userId] ?? const <FakeEntry>[])
      ContestEntryOut(
        observationId: e.observationId,
        status: e.status,
        points: e.points,
        createdAt: e.createdAt,
        observation: _entryObservation(e.observationId),
      ),
  ];

  EntryObservationOut? _entryObservation(String id) {
    final o = backend.observations[id];
    if (o == null || o.deleted) {
      return null;
    }
    final species = backend.species[o.speciesId ?? o.suggestedSpeciesId];
    return EntryObservationOut(
      id: o.id,
      species: species?.toBrief(),
      categoryCode: o.categoryCode,
      observedAt: o.observedAt,
      verifiedAt: o.verifiedAt,
      media: ObservationMediaOut(thumbUrl: o.imageUrl, displayUrl: o.imageUrl),
      location: backend.locationOf(o),
    );
  }

  /// Whether [e] is listed under "upcoming" at the current time.
  bool isUpcoming(FakeEvent e) =>
      !e.completed && !e.endsAt.isBefore(backend.now);

  /// Events of [tab] in server order.
  List<FakeEvent> eventList(EventListTab tab) {
    final list = events.values
        .where(
          (e) => tab == EventListTab.upcoming ? isUpcoming(e) : !isUpcoming(e),
        )
        .toList();
    if (tab == EventListTab.upcoming) {
      list.sort((a, b) => a.startsAt.compareTo(b.startsAt));
    } else {
      list.sort((a, b) => b.endsAt.compareTo(a.endsAt));
    }
    return list;
  }

  /// The event [slug]; 404 `event_not_found` otherwise.
  FakeEvent requireEvent(String slug) {
    final event = events[slug];
    if (event == null) {
      throw const ProblemException(status: 404, code: 'event_not_found');
    }
    return event;
  }

  /// The `EventOut` card of [e].
  EventOut eventCard(FakeEvent e) {
    final contest = e.contestSlug == null ? null : contests[e.contestSlug];
    return EventOut(
      id: e.id,
      slug: e.slug,
      title: e.title,
      kind: e.kind,
      status: e.cancelled
          ? EventStatus.cancelled
          : (e.completed ? EventStatus.completed : EventStatus.published),
      startsAt: e.startsAt,
      endsAt: e.endsAt,
      locationName: e.locationName,
      meetingPoint: e.meetingPoint,
      coverUrl: e.coverUrl,
      contest: contest == null ? null : _brief(contest),
    );
  }

  /// The detail of [e].
  EventDetailOut eventDetail(FakeEvent e) {
    final contest = e.contestSlug == null ? null : contests[e.contestSlug];
    final gallery = <GalleryItemOut>[];
    for (final id in e.galleryObservationIds) {
      final o = backend.observations[id];
      if (o == null || o.deleted) {
        continue;
      }
      gallery.add(
        GalleryItemOut(
          media: ObservationMediaOut(
            thumbUrl: o.imageUrl,
            displayUrl: o.imageUrl,
          ),
          caption: null,
          position: gallery.length,
          observationId: o.id,
          observer: backend.publicUser(o.ownerId),
        ),
      );
    }
    EventWinnersOut? winners;
    if (contest != null && contest.finalizedAt != null) {
      final ranked = this.ranked(contest);
      winners = EventWinnersOut(
        contestId: contest.id,
        finalizedAt: contest.finalizedAt!,
        winners: [
          for (var i = 0; i < ranked.length && i < 3; i++)
            EventWinnerOut(
              rank: i + 1,
              score: ranked[i].score,
              user: _leaderboardUser(ranked[i].userId),
            ),
        ],
      );
    }
    return EventDetailOut(
      event: eventCard(e),
      description: e.description,
      gallery: gallery,
      winnersSummary: winners,
    );
  }

  /// The announcement [id]; 404 `announcement_not_found` otherwise.
  AnnouncementOut requireAnnouncement(String id) {
    for (final a in announcements) {
      if (a.id == id) {
        return a;
      }
    }
    throw const ProblemException(status: 404, code: 'announcement_not_found');
  }
}
