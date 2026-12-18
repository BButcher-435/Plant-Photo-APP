/// [ModerationRepository] over HTTP.
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/moderation/data/moderation_operations.dart';
import 'package:circuif/features/moderation/domain/moderation_models.dart';
import 'package:circuif/features/moderation/domain/moderation_repository.dart';

/// [ModerationRepository] on the [ApiClient].
final class HttpModerationRepository implements ModerationRepository {
  /// Creates the repository.
  HttpModerationRepository(this._api);

  final ApiClient _api;

  @override
  Future<CursorPage<AdminReportOut>> reports({
    ReportQueueFilter filter = const ReportQueueFilter(),
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _api.getJson(
      ModerationOperations.reports,
      query: {...filter.toQuery(), 'limit': limit, 'cursor': cursor},
    ),
    AdminReportOut.fromJson,
  );

  @override
  Future<AdminReportDetailOut> report(String reportId) async =>
      AdminReportDetailOut.fromJson(
        await _api.getJson(
          ModerationOperations.report,
          path: {'report_id': reportId},
        ),
      );

  @override
  Future<ResolutionOut> resolve(
    String reportId,
    ResolveRequest request,
  ) async => ResolutionOut.fromJson(
    await _api.sendJson(
      ModerationOperations.resolve,
      path: {'report_id': reportId},
      body: request.toJson(),
    ),
  );

  @override
  Future<void> removePost(String postId, {String? note}) => _api.sendVoid(
    ModerationOperations.removePost,
    path: {'post_id': postId},
    body: ModerationNoteIn(note).toJson(),
  );

  @override
  Future<void> restorePost(String postId, {String? note}) => _api.sendVoid(
    ModerationOperations.restorePost,
    path: {'post_id': postId},
    body: ModerationNoteIn(note).toJson(),
  );

  @override
  Future<void> removeComment(String commentId, {String? note}) => _api.sendVoid(
    ModerationOperations.removeComment,
    path: {'comment_id': commentId},
    body: ModerationNoteIn(note).toJson(),
  );

  @override
  Future<void> restoreComment(String commentId, {String? note}) =>
      _api.sendVoid(
        ModerationOperations.restoreComment,
        path: {'comment_id': commentId},
        body: ModerationNoteIn(note).toJson(),
      );

  @override
  Future<void> banUser(String userId) =>
      _api.sendVoid(ModerationOperations.banUser, path: {'user_id': userId});

  @override
  Future<void> unbanUser(String userId) =>
      _api.sendVoid(ModerationOperations.unbanUser, path: {'user_id': userId});
}
