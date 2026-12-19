/// API operations of the moderator panel.
library;

import 'package:circuif/core/api/api_operation.dart';

/// Operations of `/admin/reports`, `/admin/posts`, `/admin/comments` and
/// `/admin/users` (role `moderator` only).
abstract final class ModerationOperations {
  /// `GET /admin/reports`.
  static const reports = ApiOperation(
    'moderation.reports',
    'GET',
    '/admin/reports',
  );

  /// `GET /admin/reports/{report_id}`.
  static const report = ApiOperation(
    'moderation.report',
    'GET',
    '/admin/reports/{report_id}',
  );

  /// `POST /admin/reports/{report_id}/resolve`.
  static const resolve = ApiOperation(
    'moderation.resolve',
    'POST',
    '/admin/reports/{report_id}/resolve',
  );

  /// `POST /admin/posts/{post_id}/remove`.
  static const removePost = ApiOperation(
    'moderation.removePost',
    'POST',
    '/admin/posts/{post_id}/remove',
  );

  /// `POST /admin/posts/{post_id}/restore`.
  static const restorePost = ApiOperation(
    'moderation.restorePost',
    'POST',
    '/admin/posts/{post_id}/restore',
  );

  /// `POST /admin/comments/{comment_id}/remove`.
  static const removeComment = ApiOperation(
    'moderation.removeComment',
    'POST',
    '/admin/comments/{comment_id}/remove',
  );

  /// `POST /admin/comments/{comment_id}/restore`.
  static const restoreComment = ApiOperation(
    'moderation.restoreComment',
    'POST',
    '/admin/comments/{comment_id}/restore',
  );

  /// `POST /admin/users/{user_id}/ban`.
  static const banUser = ApiOperation(
    'moderation.banUser',
    'POST',
    '/admin/users/{user_id}/ban',
  );

  /// `POST /admin/users/{user_id}/unban`.
  static const unbanUser = ApiOperation(
    'moderation.unbanUser',
    'POST',
    '/admin/users/{user_id}/unban',
  );
}
