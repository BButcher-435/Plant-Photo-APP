/// [ModerationRepository] on [FakeModerationWorld].
library;

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_operation.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/fake_api/fake_records.dart';
import 'package:circuif/fake_api/moderation/fake_moderation_world.dart';
import 'package:circuif/features/moderation/data/moderation_operations.dart';
import 'package:circuif/features/moderation/domain/moderation_models.dart';
import 'package:circuif/features/moderation/domain/moderation_repository.dart';

/// [ModerationRepository] answering from the fake world.
final class FakeModerationRepository implements ModerationRepository {
  /// Creates the repository.
  FakeModerationRepository(this.world, this.gate);

  /// The fake moderation state.
  final FakeModerationWorld world;

  /// Token gate of the session.
  final AccessTokenGate gate;

  Future<T> _run<T>(ApiOperation op, T Function(FakeUser user) body) =>
      gate.authorized((token) async {
        await world.backend.call(op.id);
        return body(world.backend.userForToken(token));
      });

  @override
  Future<CursorPage<AdminReportOut>> reports({
    ReportQueueFilter filter = const ReportQueueFilter(),
    String? cursor,
    int limit = 20,
  }) => _run(
    ModerationOperations.reports,
    (user) => world.list(user, filter: filter, cursor: cursor, limit: limit),
  );

  @override
  Future<AdminReportDetailOut> report(String reportId) =>
      _run(ModerationOperations.report, (user) => world.detail(user, reportId));

  @override
  Future<ResolutionOut> resolve(String reportId, ResolveRequest request) =>
      _run(
        ModerationOperations.resolve,
        (user) => world.resolve(user, reportId, request),
      );

  @override
  Future<void> removePost(String postId, {String? note}) => _run(
    ModerationOperations.removePost,
    (user) => world.moderatePost(user, postId, restore: false, note: note),
  );

  @override
  Future<void> restorePost(String postId, {String? note}) => _run(
    ModerationOperations.restorePost,
    (user) => world.moderatePost(user, postId, restore: true, note: note),
  );

  @override
  Future<void> removeComment(String commentId, {String? note}) => _run(
    ModerationOperations.removeComment,
    (user) =>
        world.moderateComment(user, commentId, restore: false, note: note),
  );

  @override
  Future<void> restoreComment(String commentId, {String? note}) => _run(
    ModerationOperations.restoreComment,
    (user) => world.moderateComment(user, commentId, restore: true, note: note),
  );

  @override
  Future<void> banUser(String userId) =>
      _run(ModerationOperations.banUser, (user) => world.ban(user, userId));

  @override
  Future<void> unbanUser(String userId) =>
      _run(ModerationOperations.unbanUser, (user) => world.unban(user, userId));
}
