/// Fake [SocialGraphRepository] and [ProfileRepository] on
/// [FakeGraphWorld].
library;

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_paging.dart';
import 'package:circuif/fake_api/graph/fake_graph_world.dart';
import 'package:circuif/features/profile/data/profile_operations.dart';
import 'package:circuif/features/profile/domain/profile_models.dart';
import 'package:circuif/features/profile/domain/profile_repository.dart';
import 'package:circuif/features/social_graph/data/social_graph_operations.dart';
import 'package:circuif/features/social_graph/domain/social_graph_repository.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';

/// [SocialGraphRepository] answering from the fake world.
final class FakeSocialGraphRepository implements SocialGraphRepository {
  /// Creates the repository.
  FakeSocialGraphRepository(this._world, this._gate);

  final FakeGraphWorld _world;
  final AccessTokenGate _gate;

  FakeBackend get _backend => _world.backend;

  Future<T> _run<T>(String opId, T Function(String viewerId) body) =>
      _gate.authorized((token) async {
        await _backend.call(opId);
        return body(_backend.userForToken(token).id);
      });

  @override
  Future<ProfileOut> profile(String userId) => _run(
    SocialGraphOperations.profile.id,
    (viewer) => _world.profile(userId, viewer),
  );

  @override
  Future<FollowStatus> follow(String userId) => _run(
    SocialGraphOperations.follow.id,
    (viewer) => _world.follow(viewer, userId),
  );

  @override
  Future<void> unfollow(String userId) => _run(
    SocialGraphOperations.unfollow.id,
    (viewer) => _world.unfollow(viewer, userId),
  );

  @override
  Future<CursorPage<FollowUserOut>> followers(
    String userId, {
    String? cursor,
    int limit = 20,
  }) => _run(
    SocialGraphOperations.followers.id,
    (viewer) => fakePage(
      _world.followList(userId, viewer, incoming: true),
      scope: 'followers|$userId|$viewer',
      cursor: cursor,
      limit: limit,
    ),
  );

  @override
  Future<CursorPage<FollowUserOut>> following(
    String userId, {
    String? cursor,
    int limit = 20,
  }) => _run(
    SocialGraphOperations.following.id,
    (viewer) => fakePage(
      _world.followList(userId, viewer, incoming: false),
      scope: 'following|$userId|$viewer',
      cursor: cursor,
      limit: limit,
    ),
  );

  @override
  Future<CursorPage<FollowRequestOut>> followRequests({
    String? cursor,
    int limit = 20,
  }) => _run(
    SocialGraphOperations.followRequests.id,
    (viewer) => fakePage(
      _world.requests(viewer),
      scope: 'requests|$viewer',
      cursor: cursor,
      limit: limit,
    ),
  );

  @override
  Future<void> acceptRequest(String userId) => _run(
    SocialGraphOperations.acceptRequest.id,
    (viewer) => _world.answerRequest(viewer, userId, accept: true),
  );

  @override
  Future<void> declineRequest(String userId) => _run(
    SocialGraphOperations.declineRequest.id,
    (viewer) => _world.answerRequest(viewer, userId, accept: false),
  );

  @override
  Future<void> removeFollower(String userId) => _run(
    SocialGraphOperations.removeFollower.id,
    (viewer) => _world.removeFollower(viewer, userId),
  );

  @override
  Future<void> block(String userId) => _run(
    SocialGraphOperations.block.id,
    (viewer) => _world.block(viewer, userId),
  );

  @override
  Future<void> unblock(String userId) => _run(
    SocialGraphOperations.unblock.id,
    (viewer) => _world.unblock(viewer, userId),
  );

  @override
  Future<CursorPage<BlockedUserOut>> blocks({String? cursor, int limit = 20}) =>
      _run(
        SocialGraphOperations.blocks.id,
        (viewer) => fakePage(
          _world.blockList(viewer),
          scope: 'blocks|$viewer',
          cursor: cursor,
          limit: limit,
        ),
      );

  @override
  Future<ReportReceiptOut> report(ReportCreate body) =>
      _run(SocialGraphOperations.report.id, (viewer) {
        final report = _world.report(viewer, body);
        return ReportReceiptOut(
          id: report.id,
          status: report.status,
          createdAt: report.createdAt,
        );
      });

  @override
  Future<CursorPage<MyReportOut>> myReports({String? cursor, int limit = 20}) =>
      _run(
        SocialGraphOperations.myReports.id,
        (viewer) => fakePage(
          _world.myReports(viewer),
          scope: 'reports|$viewer',
          cursor: cursor,
          limit: limit,
        ),
      );
}

/// [ProfileRepository] answering from the fake world.
final class FakeProfileRepository implements ProfileRepository {
  /// Creates the repository.
  FakeProfileRepository(this._world, this._gate);

  final FakeGraphWorld _world;
  final AccessTokenGate _gate;

  FakeBackend get _backend => _world.backend;

  @override
  Future<CursorPage<JournalEntryOut>> journal(
    String? userId, {
    String? category,
    String? cursor,
    int limit = 20,
  }) => _gate.authorized((token) async {
    await _backend.call(
      userId == null
          ? ProfileOperations.myJournal.id
          : ProfileOperations.userJournal.id,
    );
    final viewer = _backend.userForToken(token).id;
    final owner = userId ?? viewer;
    return fakePage(
      _world
          .journal(owner, viewer)
          .where((e) => category == null || e.categoryCode == category)
          .toList(),
      scope: 'journal|$owner|$viewer|$category',
      cursor: cursor,
      limit: limit,
    );
  });

  @override
  Future<JournalSummaryOut> summary(String? userId) =>
      _gate.authorized((token) async {
        await _backend.call(
          userId == null
              ? ProfileOperations.mySummary.id
              : ProfileOperations.userSummary.id,
        );
        final viewer = _backend.userForToken(token).id;
        return _world.summary(userId ?? viewer, viewer);
      });

  @override
  Future<CursorPage<AwardOut>> awards(
    String? userId, {
    String? cursor,
    int limit = 50,
  }) => _gate.authorized((token) async {
    await _backend.call(
      userId == null
          ? ProfileOperations.myBadges.id
          : ProfileOperations.userBadges.id,
    );
    final viewer = _backend.userForToken(token).id;
    final owner = userId ?? viewer;
    return fakePage(
      _world.awards(owner, viewer),
      scope: 'awards|$owner|$viewer',
      cursor: cursor,
      limit: limit,
    );
  });

  @override
  Future<List<BadgeOut>> catalogue() async {
    await _backend.call(ProfileOperations.catalogue.id);
    return _world.catalogue;
  }
}
