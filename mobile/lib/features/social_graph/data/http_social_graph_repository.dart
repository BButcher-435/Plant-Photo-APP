/// HTTP implementation of [SocialGraphRepository].
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/social_graph/data/social_graph_operations.dart';
import 'package:circuif/features/social_graph/domain/social_graph_repository.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';

/// [SocialGraphRepository] over [ApiClient].
final class HttpSocialGraphRepository implements SocialGraphRepository {
  /// Creates the repository.
  HttpSocialGraphRepository(this._client);

  final ApiClient _client;

  Map<String, String> _user(String userId) => {'user_id': userId};

  @override
  Future<ProfileOut> profile(String userId) async => ProfileOut.fromJson(
    await _client.getJson(SocialGraphOperations.profile, path: _user(userId)),
  );

  @override
  Future<FollowStatus> follow(String userId) async => FollowStatus.fromWire(
    (await _client.sendJson(
          SocialGraphOperations.follow,
          path: _user(userId),
        ))['status']
        as String?,
  );

  @override
  Future<void> unfollow(String userId) =>
      _client.sendVoid(SocialGraphOperations.unfollow, path: _user(userId));

  @override
  Future<CursorPage<FollowUserOut>> followers(
    String userId, {
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      SocialGraphOperations.followers,
      path: _user(userId),
      query: {'cursor': cursor, 'limit': limit},
    ),
    FollowUserOut.fromJson,
  );

  @override
  Future<CursorPage<FollowUserOut>> following(
    String userId, {
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      SocialGraphOperations.following,
      path: _user(userId),
      query: {'cursor': cursor, 'limit': limit},
    ),
    FollowUserOut.fromJson,
  );

  @override
  Future<CursorPage<FollowRequestOut>> followRequests({
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      SocialGraphOperations.followRequests,
      query: {'cursor': cursor, 'limit': limit},
    ),
    FollowRequestOut.fromJson,
  );

  @override
  Future<void> acceptRequest(String userId) => _client.sendVoid(
    SocialGraphOperations.acceptRequest,
    path: _user(userId),
    retryable: true,
  );

  @override
  Future<void> declineRequest(String userId) => _client.sendVoid(
    SocialGraphOperations.declineRequest,
    path: _user(userId),
    retryable: true,
  );

  @override
  Future<void> removeFollower(String userId) => _client.sendVoid(
    SocialGraphOperations.removeFollower,
    path: _user(userId),
  );

  @override
  Future<void> block(String userId) =>
      _client.sendVoid(SocialGraphOperations.block, path: _user(userId));

  @override
  Future<void> unblock(String userId) =>
      _client.sendVoid(SocialGraphOperations.unblock, path: _user(userId));

  @override
  Future<CursorPage<BlockedUserOut>> blocks({
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      SocialGraphOperations.blocks,
      query: {'cursor': cursor, 'limit': limit},
    ),
    BlockedUserOut.fromJson,
  );

  @override
  Future<ReportReceiptOut> report(ReportCreate body) async =>
      ReportReceiptOut.fromJson(
        await _client.sendJson(
          SocialGraphOperations.report,
          body: body.toJson(),
        ),
      );

  @override
  Future<CursorPage<MyReportOut>> myReports({
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      SocialGraphOperations.myReports,
      query: {'cursor': cursor, 'limit': limit},
    ),
    MyReportOut.fromJson,
  );
}
