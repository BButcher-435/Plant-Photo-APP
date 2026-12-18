/// Profiles, follow graph, blocks and reports.
library;

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';

/// Implemented by `HttpSocialGraphRepository` and
/// `FakeSocialGraphRepository`. Errors are `ApiException`s; a missing,
/// blocked or inactive user is 404 `user_not_found`.
abstract interface class SocialGraphRepository {
  /// `GET /users/{user_id}`.
  Future<ProfileOut> profile(String userId);

  /// `PUT /users/{user_id}/follow`: `accepted`, or `pending` for a private
  /// profile.
  Future<FollowStatus> follow(String userId);

  /// `DELETE /users/{user_id}/follow`: unfollows or cancels the request.
  Future<void> unfollow(String userId);

  /// `GET /users/{user_id}/followers`.
  Future<CursorPage<FollowUserOut>> followers(
    String userId, {
    String? cursor,
    int limit = 20,
  });

  /// `GET /users/{user_id}/following`.
  Future<CursorPage<FollowUserOut>> following(
    String userId, {
    String? cursor,
    int limit = 20,
  });

  /// `GET /me/follow-requests`.
  Future<CursorPage<FollowRequestOut>> followRequests({
    String? cursor,
    int limit = 20,
  });

  /// `POST /me/follow-requests/{user_id}/accept`.
  Future<void> acceptRequest(String userId);

  /// `POST /me/follow-requests/{user_id}/decline`.
  Future<void> declineRequest(String userId);

  /// `DELETE /me/followers/{user_id}`.
  Future<void> removeFollower(String userId);

  /// `PUT /users/{user_id}/block`.
  Future<void> block(String userId);

  /// `DELETE /users/{user_id}/block`.
  Future<void> unblock(String userId);

  /// `GET /me/blocks`.
  Future<CursorPage<BlockedUserOut>> blocks({String? cursor, int limit = 20});

  /// `POST /reports` (202).
  Future<ReportReceiptOut> report(ReportCreate body);

  /// `GET /me/reports`.
  Future<CursorPage<MyReportOut>> myReports({String? cursor, int limit = 20});
}
