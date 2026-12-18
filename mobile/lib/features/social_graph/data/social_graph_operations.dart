/// API operations of profiles, the follow graph, blocks and reports.
library;

import 'package:circuif/core/api/api_operation.dart';

/// `/users/...`, `/me/...` graph and `/reports` operations.
abstract final class SocialGraphOperations {
  /// `GET /users/{user_id}`.
  static const ApiOperation profile = ApiOperation(
    'graph.profile',
    'GET',
    '/users/{user_id}',
  );

  /// `PUT /users/{user_id}/follow`.
  static const ApiOperation follow = ApiOperation(
    'graph.follow',
    'PUT',
    '/users/{user_id}/follow',
  );

  /// `DELETE /users/{user_id}/follow`.
  static const ApiOperation unfollow = ApiOperation(
    'graph.unfollow',
    'DELETE',
    '/users/{user_id}/follow',
  );

  /// `GET /users/{user_id}/followers`.
  static const ApiOperation followers = ApiOperation(
    'graph.followers',
    'GET',
    '/users/{user_id}/followers',
  );

  /// `GET /users/{user_id}/following`.
  static const ApiOperation following = ApiOperation(
    'graph.following',
    'GET',
    '/users/{user_id}/following',
  );

  /// `GET /me/follow-requests`.
  static const ApiOperation followRequests = ApiOperation(
    'graph.followRequests',
    'GET',
    '/me/follow-requests',
  );

  /// `POST /me/follow-requests/{user_id}/accept`.
  static const ApiOperation acceptRequest = ApiOperation(
    'graph.acceptRequest',
    'POST',
    '/me/follow-requests/{user_id}/accept',
  );

  /// `POST /me/follow-requests/{user_id}/decline`.
  static const ApiOperation declineRequest = ApiOperation(
    'graph.declineRequest',
    'POST',
    '/me/follow-requests/{user_id}/decline',
  );

  /// `DELETE /me/followers/{user_id}`.
  static const ApiOperation removeFollower = ApiOperation(
    'graph.removeFollower',
    'DELETE',
    '/me/followers/{user_id}',
  );

  /// `PUT /users/{user_id}/block`.
  static const ApiOperation block = ApiOperation(
    'graph.block',
    'PUT',
    '/users/{user_id}/block',
  );

  /// `DELETE /users/{user_id}/block`.
  static const ApiOperation unblock = ApiOperation(
    'graph.unblock',
    'DELETE',
    '/users/{user_id}/block',
  );

  /// `GET /me/blocks`.
  static const ApiOperation blocks = ApiOperation(
    'graph.blocks',
    'GET',
    '/me/blocks',
  );

  /// `POST /reports`.
  static const ApiOperation report = ApiOperation(
    'graph.report',
    'POST',
    '/reports',
  );

  /// `GET /me/reports`.
  static const ApiOperation myReports = ApiOperation(
    'graph.myReports',
    'GET',
    '/me/reports',
  );
}
