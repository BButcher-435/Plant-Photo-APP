/// Repository of the moderator panel.
library;

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/moderation/domain/moderation_models.dart';

/// Moderation (docs/api.md 16.2, 16.3): role `moderator` only; other roles
/// get 403 `permission_denied`. Decisions are never resent automatically.
abstract interface class ModerationRepository {
  /// `GET /admin/reports`: the open queue by priority (no status filter) or
  /// the handled history, newest first.
  Future<CursorPage<AdminReportOut>> reports({
    ReportQueueFilter filter = const ReportQueueFilter(),
    String? cursor,
    int limit = 20,
  });

  /// `GET /admin/reports/{report_id}` with a preview of the target.
  Future<AdminReportDetailOut> report(String reportId);

  /// `POST /admin/reports/{report_id}/resolve`: one action for every open
  /// report of the target.
  Future<ResolutionOut> resolve(String reportId, ResolveRequest request);

  /// `POST /admin/posts/{post_id}/remove`.
  Future<void> removePost(String postId, {String? note});

  /// `POST /admin/posts/{post_id}/restore`.
  Future<void> restorePost(String postId, {String? note});

  /// `POST /admin/comments/{comment_id}/remove`.
  Future<void> removeComment(String commentId, {String? note});

  /// `POST /admin/comments/{comment_id}/restore`.
  Future<void> restoreComment(String commentId, {String? note});

  /// `POST /admin/users/{user_id}/ban` (no body: the API takes no reason).
  Future<void> banUser(String userId);

  /// `POST /admin/users/{user_id}/unban`.
  Future<void> unbanUser(String userId);
}
