/// Fake follow graph, blocks, reports, journal and badges on [FakeBackend].
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_records.dart';
import 'package:circuif/fake_api/graph/fake_reports.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/moderation/domain/moderation_models.dart';
import 'package:circuif/features/profile/domain/profile_models.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';

/// One follow edge.
final class FakeFollow {
  /// Creates an edge.
  FakeFollow({required this.status, required this.since});

  /// `accepted` or `pending`.
  FollowStatus status;

  /// When the edge was created (or accepted).
  DateTime since;
}

/// The graph state of one [FakeBackend] (created on first use, cleared by
/// `reseed`).
///
/// Server rules it follows: following a private or followers-only profile
/// creates a `pending` request; a block removes the follow edges in both
/// directions and hides each side from the other (404 `user_not_found`);
/// the journal of another user is visible only when the profile content
/// is (public profile, or an accepted follow) and lists their verified
/// public observations; badges are earned from the journal totals.
final class FakeGraphWorld {
  FakeGraphWorld._(this.backend) {
    _seed();
    backend.addResetListener(_reset);
  }

  /// The world of [backend].
  static FakeGraphWorld of(FakeBackend backend) =>
      _worlds[backend] ??= FakeGraphWorld._(backend);

  static final Expando<FakeGraphWorld> _worlds = Expando();

  /// The core fake world.
  final FakeBackend backend;

  /// Follow edges keyed by `'<follower>|<followee>'`.
  final Map<String, FakeFollow> follows = {};

  /// Block edges keyed by `'<blocker>|<blocked>'`.
  final Map<String, DateTime> blocks = {};

  /// Reports, oldest first: the world's single report store, shared with
  /// the moderator queue.
  List<FakeReport> get reports => FakeReportStore.of(backend).all;

  static String _key(String a, String b) => '$a|$b';

  void _reset() {
    follows.clear();
    blocks.clear();
    _seed();
  }

  void _seed() {
    final ids = backend.userIdsByKey;
    final demo = ids['demo'];
    final expert = ids['expert'];
    final elif = ids['elif'];
    final can = ids['can'];
    if (demo == null || expert == null || elif == null || can == null) {
      return;
    }
    final now = backend.now;
    void edge(String a, String b, int daysAgo, [FollowStatus? status]) {
      follows[_key(a, b)] = FakeFollow(
        status: status ?? FollowStatus.accepted,
        since: now.subtract(Duration(days: daysAgo)),
      );
    }

    edge(demo, expert, 40);
    edge(demo, elif, 30);
    edge(expert, demo, 38);
    edge(elif, demo, 29);
    edge(elif, expert, 20);
    edge(can, demo, 1, FollowStatus.pending);
  }

  // ------------------------------------------------------------ relations

  /// Whether [a] and [b] are in a block relation (either direction).
  bool blocked(String a, String b) =>
      blocks.containsKey(_key(a, b)) || blocks.containsKey(_key(b, a));

  /// The follow edge from [follower] to [followee].
  FakeFollow? edge(String follower, String followee) =>
      follows[_key(follower, followee)];

  /// The active user [userId] as [viewerId] may see it, else 404.
  FakeUser requireVisibleUser(String userId, String viewerId) {
    final user = backend.users[userId];
    if (user == null || !user.isActive || blocked(userId, viewerId)) {
      throw const ProblemException(status: 404, code: 'user_not_found');
    }
    return user;
  }

  /// Whether [viewerId] may see the content of [user].
  bool contentVisible(FakeUser user, String viewerId) =>
      user.id == viewerId ||
      user.profileVisibility == ContentVisibility.public ||
      edge(viewerId, user.id)?.status == FollowStatus.accepted;

  /// The profile of [userId] for [viewerId].
  ProfileOut profile(String userId, String viewerId) {
    final user = requireVisibleUser(userId, viewerId);
    bool countable(String other) =>
        (backend.users[other]?.isActive ?? false) && !blocked(other, viewerId);
    var followers = 0;
    var following = 0;
    for (final entry in follows.entries) {
      if (entry.value.status != FollowStatus.accepted) {
        continue;
      }
      final [from, to] = entry.key.split('|');
      if (to == userId && countable(from)) {
        followers++;
      }
      if (from == userId && countable(to)) {
        following++;
      }
    }
    final posts = FakeSocialStore.of(backend).postsOf(userId, userId);
    return ProfileOut(
      id: user.id,
      username: user.username,
      displayName: user.displayName,
      avatarUrl: user.avatarUrl,
      bio: user.bio,
      locationLabel: user.locationLabel,
      profileVisibility: user.profileVisibility,
      followerCount: followers,
      followingCount: following,
      postCount: posts.length,
      contentVisible: contentVisible(user, viewerId),
      isSelf: userId == viewerId,
      viewerFollowStatus: edge(viewerId, userId)?.status,
      followsViewer: edge(userId, viewerId)?.status == FollowStatus.accepted,
    );
  }

  /// Follows [userId]; private and followers-only profiles get a request.
  FollowStatus follow(String viewerId, String userId) {
    if (viewerId == userId) {
      throw const ProblemException(status: 422, code: 'cannot_follow_self');
    }
    final user = requireVisibleUser(userId, viewerId);
    final existing = edge(viewerId, userId);
    if (existing != null) {
      return existing.status;
    }
    final status = user.profileVisibility == ContentVisibility.public
        ? FollowStatus.accepted
        : FollowStatus.pending;
    follows[_key(viewerId, userId)] = FakeFollow(
      status: status,
      since: backend.now,
    );
    return status;
  }

  /// Removes the follow edge or request from [viewerId] to [userId].
  void unfollow(String viewerId, String userId) =>
      follows.remove(_key(viewerId, userId));

  /// Followers (`incoming == true`) or followed accounts of [userId].
  List<FollowUserOut> followList(
    String userId,
    String viewerId, {
    required bool incoming,
  }) {
    final user = requireVisibleUser(userId, viewerId);
    if (!contentVisible(user, viewerId)) {
      throw const ProblemException(status: 404, code: 'user_not_found');
    }
    final rows = <FollowUserOut>[];
    for (final entry in follows.entries) {
      if (entry.value.status != FollowStatus.accepted) {
        continue;
      }
      final [from, to] = entry.key.split('|');
      final other = incoming ? from : to;
      if ((incoming ? to : from) != userId || blocked(other, viewerId)) {
        continue;
      }
      final public = backend.publicUser(other);
      if (public == null) {
        continue;
      }
      rows.add(
        FollowUserOut(
          user: public,
          since: entry.value.since,
          viewerFollowStatus: other == viewerId
              ? null
              : edge(viewerId, other)?.status,
        ),
      );
    }
    rows.sort((a, b) => b.since.compareTo(a.since));
    return rows;
  }

  /// Pending requests to [viewerId], newest first.
  List<FollowRequestOut> requests(String viewerId) {
    final rows = <FollowRequestOut>[];
    for (final entry in follows.entries) {
      final [from, to] = entry.key.split('|');
      final public = backend.publicUser(from);
      if (to == viewerId &&
          entry.value.status == FollowStatus.pending &&
          public != null) {
        rows.add(
          FollowRequestOut(user: public, requestedAt: entry.value.since),
        );
      }
    }
    rows.sort((a, b) => b.requestedAt.compareTo(a.requestedAt));
    return rows;
  }

  /// Accepts or declines the request of [userId] to [viewerId].
  void answerRequest(String viewerId, String userId, {required bool accept}) {
    final request = edge(userId, viewerId);
    if (request == null || request.status != FollowStatus.pending) {
      throw const ProblemException(
        status: 404,
        code: 'follow_request_not_found',
      );
    }
    if (accept) {
      request
        ..status = FollowStatus.accepted
        ..since = backend.now;
    } else {
      follows.remove(_key(userId, viewerId));
    }
  }

  /// Removes [userId] from the followers of [viewerId].
  void removeFollower(String viewerId, String userId) =>
      follows.remove(_key(userId, viewerId));

  /// Blocks [userId]: both follow edges disappear.
  void block(String viewerId, String userId) {
    if (viewerId == userId) {
      throw const ProblemException(status: 422, code: 'cannot_block_self');
    }
    if (backend.users[userId] == null) {
      throw const ProblemException(status: 404, code: 'user_not_found');
    }
    follows
      ..remove(_key(viewerId, userId))
      ..remove(_key(userId, viewerId));
    blocks.putIfAbsent(_key(viewerId, userId), () => backend.now);
  }

  /// Removes the block of [userId].
  void unblock(String viewerId, String userId) =>
      blocks.remove(_key(viewerId, userId));

  /// Accounts [viewerId] blocked, newest first.
  List<BlockedUserOut> blockList(String viewerId) {
    final rows = <BlockedUserOut>[];
    for (final entry in blocks.entries) {
      final [from, to] = entry.key.split('|');
      if (from == viewerId) {
        rows.add(
          BlockedUserOut(
            userId: to,
            user: backend.publicUser(to),
            blockedAt: entry.value,
          ),
        );
      }
    }
    rows.sort((a, b) => b.blockedAt.compareTo(a.blockedAt));
    return rows;
  }

  /// Files a report of [viewerId]; a repeated report of the same target
  /// returns the open one (the server's one-open-report rule).
  FakeReport report(String viewerId, ReportCreate body) {
    if (body.details != null &&
        body.details!.length > ReportCreate.maxDetails) {
      throw const ProblemException(
        status: 422,
        code: 'request_validation_failed',
      );
    }
    if (body.targetType == ReportTargetType.user &&
        backend.users[body.targetId] == null) {
      throw const ProblemException(status: 404, code: 'user_not_found');
    }
    final store = FakeReportStore.of(backend);
    final open = store.openUserReport(viewerId, body.targetType, body.targetId);
    if (open != null) {
      return open;
    }
    return store.add(
      FakeReport(
        id: backend.nextId(),
        targetType: body.targetType,
        targetId: body.targetId,
        ownerId: store.ownerOf(body.targetType, body.targetId),
        reason: body.reason,
        details: body.details,
        reporterId: viewerId,
        createdAt: backend.now,
      ),
    );
  }

  /// User reports of [viewerId], newest first (`created_at`, then the
  /// later filed), with the status and `handled_at` moderators set.
  List<MyReportOut> myReports(String viewerId) {
    final all = reports;
    final mine =
        [
          for (var i = 0; i < all.length; i++)
            if (all[i].reporterId == viewerId &&
                all[i].source == ReportSource.user)
              (i, all[i]),
        ]..sort((a, b) {
          final byTime = b.$2.createdAt.compareTo(a.$2.createdAt);
          return byTime != 0 ? byTime : b.$1.compareTo(a.$1);
        });
    return [
      for (final (_, r) in mine)
        MyReportOut(
          id: r.id,
          targetType: r.targetType,
          targetId: r.targetId,
          reason: r.reason,
          status: r.status,
          createdAt: r.createdAt,
          handledAt: r.handledAt,
        ),
    ];
  }

  // --------------------------------------------------------------- journal

  /// The journal of [userId] as [viewerId] sees it, newest first.
  List<JournalEntryOut> journal(String userId, String viewerId) {
    final user = requireVisibleUser(userId, viewerId);
    if (!contentVisible(user, viewerId)) {
      throw const ProblemException(status: 404, code: 'user_not_found');
    }
    final own = userId == viewerId;
    final verified =
        backend
            .observationsOf(userId)
            .where(
              (o) =>
                  o.status == ObservationStatus.verified &&
                  o.speciesId != null &&
                  backend.species[o.speciesId] != null &&
                  (own || o.visibility == ContentVisibility.public),
            )
            .toList()
          ..sort((a, b) => a.observedAt.compareTo(b.observedAt));
    final seen = <String>{};
    final entries = <JournalEntryOut>[];
    for (final o in verified) {
      final species = backend.species[o.speciesId]!;
      entries.add(
        JournalEntryOut(
          observationId: o.id,
          species: species.toBrief(),
          categoryCode: o.categoryCode ?? species.toBrief().categoryCode,
          observedAt: o.observedAt,
          isFirstOfSpecies: seen.add(species.toBrief().id),
          media: ObservationMediaOut(
            thumbUrl: o.imageUrl,
            displayUrl: o.imageUrl,
          ),
          location: backend.locationOf(o),
        ),
      );
    }
    return entries.reversed.toList();
  }

  /// The journal summary of [userId] for [viewerId]: categories in display
  /// order (active ones in catalogue order, others by code), species
  /// earliest first, over the entries [viewerId] may see.
  JournalSummaryOut summary(String userId, String viewerId) {
    final entries = journal(userId, viewerId).reversed.toList();
    final byCategory = <String, List<JournalEntryOut>>{};
    for (final e in entries) {
      byCategory.putIfAbsent(e.categoryCode, () => []).add(e);
    }
    final active = [
      for (final c in backend.categories)
        if (byCategory.containsKey(c.code)) c.code,
    ];
    final order = [
      ...active,
      ...(byCategory.keys.where((code) => !active.contains(code)).toList()
        ..sort()),
    ];
    final categories = <JournalCategoryOut>[];
    for (final code in order) {
      final list = byCategory[code]!;
      final tallies = <String, JournalSpeciesTallyOut>{};
      for (final e in list) {
        final previous = tallies[e.species.id];
        tallies[e.species.id] = JournalSpeciesTallyOut(
          species: e.species,
          observations: (previous?.observations ?? 0) + 1,
          firstObservedAt: previous?.firstObservedAt ?? e.observedAt,
        );
      }
      String? nameTr;
      String? nameEn;
      for (final c in backend.categories) {
        if (c.code == code) {
          nameTr = c.nameTr;
          nameEn = c.nameEn;
        }
      }
      categories.add(
        JournalCategoryOut(
          categoryCode: code,
          nameTr: nameTr,
          nameEn: nameEn,
          observations: list.length,
          uniqueSpecies: tallies.length,
          species: tallies.values.toList(),
        ),
      );
    }
    final unique = {for (final e in entries) e.species.id: e.species};
    return JournalSummaryOut(
      totals: JournalTotalsOut(
        observations: entries.length,
        uniqueSpecies: unique.length,
        firstSightings: entries.where((e) => e.isFirstOfSpecies).length,
        endemicSpecies: unique.values.where((s) => s.isEndemic).length,
      ),
      categories: categories,
    );
  }

  // ---------------------------------------------------------------- badges

  /// The badge catalogue.
  List<BadgeOut> get catalogue => _catalogue;

  /// Awards of [userId] for [viewerId], newest first: every catalogue
  /// badge whose count rule the journal reaches.
  List<AwardOut> awards(String userId, String viewerId) {
    final entries = journal(userId, viewerId).reversed.toList();
    final awards = <AwardOut>[];
    for (final badge in _catalogue) {
      final threshold = badge.criterion.intParam('threshold');
      final category = badge.criterion.params['category_code'];
      if (threshold == null) {
        continue;
      }
      final species = <String>{};
      final endemic = <String>{};
      var count = 0;
      for (final e in entries) {
        if (category is String && e.categoryCode != category) {
          continue;
        }
        count++;
        species.add(e.species.id);
        if (e.species.isEndemic) {
          endemic.add(e.species.id);
        }
        final reached = switch (badge.criterion.ruleType) {
          'unique_species_count' => species.length >= threshold,
          'endemic_species_count' => endemic.length >= threshold,
          'verified_observation_count' => count >= threshold,
          _ => false,
        };
        if (reached) {
          awards.add(
            AwardOut(
              id: '${badge.id}-$userId',
              badge: BadgeBriefOut(
                id: badge.id,
                code: badge.code,
                nameTr: badge.nameTr,
                nameEn: badge.code,
                tier: badge.tier,
                iconUrl: badge.iconUrl,
                isActive: true,
              ),
              awardedAt: e.observedAt,
              contest: null,
            ),
          );
          break;
        }
      }
    }
    awards.sort((a, b) => b.awardedAt.compareTo(a.awardedAt));
    return awards;
  }

  static final List<BadgeOut> _catalogue = [
    _badge(
      1,
      'first_discovery',
      'İlk Keşif',
      BadgeTier.bronze,
      'İlk doğrulanmış türünü keşfettin.',
      'unique_species_count',
      {'threshold': 1},
    ),
    _badge(
      2,
      'observer',
      'Gözlemci',
      BadgeTier.bronze,
      '5 doğrulanmış gözlem yaptın.',
      'verified_observation_count',
      {'threshold': 5},
    ),
    _badge(
      3,
      'flower_friend',
      'Çiçek Dostu',
      BadgeTier.silver,
      null,
      'unique_species_count',
      {'threshold': 3, 'category_code': 'flower'},
    ),
    _badge(
      4,
      'curious_explorer',
      'Meraklı Kâşif',
      BadgeTier.silver,
      '10 farklı doğrulanmış tür keşfettin.',
      'unique_species_count',
      {'threshold': 10},
    ),
    _badge(
      5,
      'endemic_hunter',
      'Endemik Avcısı',
      BadgeTier.gold,
      null,
      'endemic_species_count',
      {'threshold': 3},
    ),
    _badge(
      6,
      'contest_podium',
      'Yarışma Kürsüsü',
      BadgeTier.gold,
      null,
      'contest_winner',
      {'max_rank': 3},
    ),
  ];

  static BadgeOut _badge(
    int n,
    String code,
    String name,
    BadgeTier tier,
    String? description,
    String rule,
    Map<String, Object?> params,
  ) => BadgeOut(
    id: 'badge-$n',
    code: code,
    nameTr: name,
    descriptionTr: description,
    tier: tier,
    iconUrl: null,
    isRepeatable: false,
    sortOrder: n * 10,
    criterion: BadgeCriterionOut(ruleType: rule, params: params),
  );
}
