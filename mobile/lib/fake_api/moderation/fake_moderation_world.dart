/// The moderation part of the fake world: reports on seed content and the
/// moderator's decisions.
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_paging.dart';
import 'package:circuif/fake_api/fake_records.dart';
import 'package:circuif/fake_api/graph/fake_reports.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/moderation/domain/moderation_models.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The moderation fake state on the fake backend (fake mode and tests).
final fakeModerationWorldProvider = Provider<FakeModerationWorld>(
  (ref) => FakeModerationWorld(ref.watch(fakeBackendProvider)),
);

/// Moderator decisions on the reports of the fake world. Users,
/// observations and the clock come from [FakeBackend], posts and comments
/// from [FakeSocialStore], and the reports from [FakeReportStore], the
/// same records `POST /reports` adds and `GET /me/reports` lists: a report
/// filed in the app reaches this queue, and a decision here sets the
/// status and `handled_at` its reporter sees.
///
/// Rules follow docs/api.md 16: only `moderator` accounts (403
/// `permission_denied`); the open queue by priority then age, the handled
/// history newest first; a resolution closes every open report of the
/// target (409 `report_already_resolved` for a closed one); nobody
/// moderates their own content (422 `cannot_moderate_self`); moderators
/// cannot be banned (403 `cannot_target_staff`); unban of an account that
/// is not banned is 409 `not_banned`.
///
/// Fake simplifications: a removed comment disappears for everyone (the
/// fake social store has no comment status); message reports are not
/// seeded, and a message reported in fake mode has no known owner and no
/// preview (the messages world is not part of [FakeBackend]).
final class FakeModerationWorld {
  /// Creates the world on [backend].
  FakeModerationWorld(this.backend) {
    backend.addResetListener(_removedComments.clear);
  }

  /// The core fake server.
  final FakeBackend backend;

  final Set<String> _removedComments = {};

  /// The social part of the same world.
  FakeSocialStore get social => FakeSocialStore.of(backend);

  /// The report store shared with `POST /reports` and `GET /me/reports`.
  FakeReportStore get store => FakeReportStore.of(backend);

  List<FakeReport> get _reports => store.all;

  /// Every report, oldest first (tests).
  List<FakeReport> get reports => List.unmodifiable(_reports);

  // ---------------------------------------------------------------- access

  void _requireModerator(FakeUser user) {
    if (user.role != UserRole.moderator) {
      throw const ProblemException(status: 403, code: 'permission_denied');
    }
  }

  FakeReport _report(String reportId) {
    for (final r in _reports) {
      if (r.id == reportId) {
        return r;
      }
    }
    throw const ProblemException(status: 404, code: 'report_not_found');
  }

  // ---------------------------------------------------------------- reads

  /// `GET /admin/reports`.
  CursorPage<AdminReportOut> list(
    FakeUser user, {
    required ReportQueueFilter filter,
    String? cursor,
    int limit = 20,
  }) {
    _requireModerator(user);
    final handled =
        filter.status == ReportStatus.actioned ||
        filter.status == ReportStatus.dismissed;
    final items =
        _reports
            .where(
              (r) =>
                  (handled ? r.status == filter.status : r.isOpen) &&
                  (filter.targetType == null ||
                      r.targetType == filter.targetType) &&
                  (filter.reason == null || r.reason == filter.reason) &&
                  (filter.source == null || r.source == filter.source),
            )
            .toList()
          ..sort(
            handled
                ? (a, b) {
                    final byTime = b.handledAt!.compareTo(a.handledAt!);
                    return byTime != 0 ? byTime : b.id.compareTo(a.id);
                  }
                : (a, b) {
                    final byPriority = a.priority.compareTo(b.priority);
                    if (byPriority != 0) {
                      return byPriority;
                    }
                    final byAge = a.createdAt.compareTo(b.createdAt);
                    return byAge != 0 ? byAge : a.id.compareTo(b.id);
                  },
          );
    final scope = [
      'moderation.reports',
      user.id,
      filter.status?.wire,
      filter.targetType?.wire,
      filter.reason?.wire,
      filter.source?.wire,
    ].join('|');
    return fakePage(
      items.map(_out).toList(),
      scope: scope,
      cursor: cursor,
      limit: limit,
    );
  }

  /// `GET /admin/reports/{report_id}`.
  AdminReportDetailOut detail(FakeUser user, String reportId) {
    _requireModerator(user);
    final report = _report(reportId);
    return AdminReportDetailOut(report: _out(report), target: _preview(report));
  }

  AdminUserOut? _adminUser(String? userId) {
    final user = userId == null ? null : backend.users[userId];
    if (user == null) {
      return null;
    }
    return AdminUserOut(
      id: user.id,
      username: user.status == UserStatus.deleted ? null : user.username,
      role: user.role,
      status: user.status,
    );
  }

  AdminReportOut _out(FakeReport r) => AdminReportOut(
    id: r.id,
    source: r.source,
    targetType: r.targetType,
    targetId: r.targetId,
    reason: r.reason,
    priority: r.priority,
    details: r.details,
    ruleName: r.ruleName,
    status: r.status,
    action: r.action,
    createdAt: r.createdAt,
    handledAt: r.handledAt,
    resolutionNote: r.resolutionNote,
    reporter: _adminUser(r.reporterId),
    targetOwner: _adminUser(r.ownerId),
    handledBy: _adminUser(r.handledById),
    openReportsOnTarget: _openOn(r.targetType, r.targetId).length,
  );

  List<FakeReport> _openOn(ReportTargetType type, String targetId) => [
    for (final r in _reports)
      if (r.isOpen && r.targetType == type && r.targetId == targetId) r,
  ];

  ReportTargetPreviewOut _preview(FakeReport r) {
    const gone = ReportTargetPreviewOut(available: false);
    switch (r.targetType) {
      case ReportTargetType.post:
        final post = social.posts[r.targetId];
        if (post == null) {
          return gone;
        }
        return ReportTargetPreviewOut(
          available: true,
          post: ReportPostPreviewOut(
            id: post.id,
            kind: post.kind,
            body: post.body,
            status: post.status,
            visibility: post.visibility,
            deleted: post.deleted,
            observationId: post.observationId,
            createdAt: post.createdAt,
            media: [
              for (final url in post.mediaUrls)
                ReportImageOut(
                  thumbUrl: url,
                  displayUrl: url,
                  width: null,
                  height: null,
                  expiresAt: null,
                ),
            ],
          ),
        );
      case ReportTargetType.comment:
        final comment = social.comments[r.targetId];
        if (comment == null) {
          return gone;
        }
        final removed = _removedComments.contains(comment.id);
        return ReportTargetPreviewOut(
          available: true,
          comment: ReportCommentPreviewOut(
            id: comment.id,
            postId: comment.postId,
            parentId: comment.parentId,
            body: comment.body,
            status: removed ? ContentStatus.removed : ContentStatus.published,
            deleted: comment.deleted && !removed,
            createdAt: comment.createdAt,
          ),
        );
      case ReportTargetType.user:
        final user = backend.users[r.targetId];
        if (user == null || user.status == UserStatus.deleted) {
          return gone;
        }
        return ReportTargetPreviewOut(
          available: true,
          user: ReportUserPreviewOut(
            id: user.id,
            username: user.username,
            displayName: user.displayName,
            bio: user.bio,
            avatarUrl: user.avatarUrl,
            status: user.status,
            createdAt: user.createdAt,
          ),
        );
      case ReportTargetType.observation:
        // A deleted observation is still previewed, flagged `deleted`
        // (as the server does).
        final o = backend.observations[r.targetId];
        if (o == null) {
          return gone;
        }
        // The public representation only (viewer `null`): never the raw
        // point of the observation.
        final json = backend.observationJson(o, null);
        return ReportTargetPreviewOut(
          available: true,
          observation: ReportObservationPreviewOut.fromJson({
            'id': o.id,
            'status': o.status.wire,
            'visibility': o.visibility.wire,
            'deleted': o.deleted,
            'species': json['species'],
            'observed_at': utcIso(o.observedAt),
            'verified_at': o.verifiedAt == null ? null : utcIso(o.verifiedAt!),
            'media': json['media'],
            'location': json['location'],
          }),
        );
      case ReportTargetType.message || ReportTargetType.unknown:
        return gone;
    }
  }

  // ---------------------------------------------------------------- writes

  /// `POST /admin/reports/{report_id}/resolve`.
  ResolutionOut resolve(
    FakeUser user,
    String reportId,
    ResolveRequest request,
  ) {
    _requireModerator(user);
    final report = _report(reportId);
    if (report.ownerId == user.id) {
      throw const ProblemException(status: 422, code: 'cannot_moderate_self');
    }
    if (!report.isOpen) {
      throw const ProblemException(
        status: 409,
        code: 'report_already_resolved',
      );
    }
    final owner = backend.users[report.ownerId];
    if (request.action == ModerationAction.banUser) {
      if (owner == null || owner.status == UserStatus.deleted) {
        throw const ProblemException(status: 404, code: 'user_not_found');
      }
      if (owner.role == UserRole.moderator) {
        throw const ProblemException(status: 403, code: 'cannot_target_staff');
      }
    }
    switch (request.action) {
      case ModerationAction.dismiss:
        _restore(report.targetType, report.targetId, heldOnly: true);
      case ModerationAction.removeContent:
        _remove(report.targetType, report.targetId);
      case ModerationAction.banUser:
        _remove(report.targetType, report.targetId);
        _ban(owner!);
      case ModerationAction.unknown:
        throw const ProblemException(
          status: 422,
          code: 'request_validation_failed',
        );
    }
    final closed = _close(
      report.targetType,
      report.targetId,
      request.action,
      user,
      request.note,
    );
    return ResolutionOut(
      action: request.action,
      targetType: report.targetType,
      targetId: report.targetId,
      resolvedReports: closed,
    );
  }

  /// `POST /admin/posts/{post_id}/remove|restore`.
  void moderatePost(
    FakeUser user,
    String postId, {
    required bool restore,
    String? note,
  }) {
    _requireModerator(user);
    final post = social.posts[postId];
    if (post == null) {
      throw const ProblemException(status: 404, code: 'post_not_found');
    }
    _moderate(
      user,
      ReportTargetType.post,
      postId,
      post.authorId,
      restore,
      note,
    );
  }

  /// `POST /admin/comments/{comment_id}/remove|restore`.
  void moderateComment(
    FakeUser user,
    String commentId, {
    required bool restore,
    String? note,
  }) {
    _requireModerator(user);
    final comment = social.comments[commentId];
    if (comment == null) {
      throw const ProblemException(status: 404, code: 'comment_not_found');
    }
    _moderate(
      user,
      ReportTargetType.comment,
      commentId,
      comment.authorId,
      restore,
      note,
    );
  }

  void _moderate(
    FakeUser user,
    ReportTargetType type,
    String targetId,
    String ownerId,
    bool restore,
    String? note,
  ) {
    if (ownerId == user.id) {
      throw const ProblemException(status: 422, code: 'cannot_moderate_self');
    }
    if (restore) {
      _restore(type, targetId, heldOnly: false);
    } else {
      _remove(type, targetId);
    }
    _close(
      type,
      targetId,
      restore ? ModerationAction.dismiss : ModerationAction.removeContent,
      user,
      note,
    );
  }

  /// `POST /admin/users/{user_id}/ban` (idempotent).
  void ban(FakeUser user, String userId) {
    _requireModerator(user);
    _ban(_moderationTarget(user, userId));
  }

  /// `POST /admin/users/{user_id}/unban`.
  void unban(FakeUser user, String userId) {
    _requireModerator(user);
    final target = _moderationTarget(user, userId);
    if (target.status != UserStatus.banned) {
      throw const ProblemException(status: 409, code: 'not_banned');
    }
    target.status = UserStatus.active;
  }

  FakeUser _moderationTarget(FakeUser user, String userId) {
    final target = backend.users[userId];
    if (target == null || target.status == UserStatus.deleted) {
      throw const ProblemException(status: 404, code: 'user_not_found');
    }
    if (target.id == user.id) {
      throw const ProblemException(status: 422, code: 'cannot_target_self');
    }
    if (target.role == UserRole.moderator) {
      throw const ProblemException(status: 403, code: 'cannot_target_staff');
    }
    return target;
  }

  void _ban(FakeUser target) {
    target.status = UserStatus.banned;
    backend.endAllSessions(target.id);
  }

  void _remove(ReportTargetType type, String targetId) {
    switch (type) {
      case ReportTargetType.post:
        social.posts[targetId]?.status = ContentStatus.removed;
      case ReportTargetType.comment:
        final comment = social.comments[targetId];
        if (comment != null && !comment.deleted) {
          comment.deleted = true;
          _removedComments.add(targetId);
        }
      case ReportTargetType.user:
        final user = backend.users[targetId];
        if (user != null) {
          user
            ..displayName = null
            ..bio = null
            ..locationLabel = null
            ..avatarUrl = null;
        }
      case ReportTargetType.observation:
        backend.observations[targetId]?.deleted = true;
      case ReportTargetType.message || ReportTargetType.unknown:
        break;
    }
  }

  void _restore(
    ReportTargetType type,
    String targetId, {
    required bool heldOnly,
  }) {
    switch (type) {
      case ReportTargetType.post:
        final post = social.posts[targetId];
        if (post != null &&
            (post.status == ContentStatus.held ||
                (!heldOnly && post.status == ContentStatus.removed))) {
          post.status = ContentStatus.published;
        }
      case ReportTargetType.comment:
        if (!heldOnly && _removedComments.remove(targetId)) {
          social.comments[targetId]?.deleted = false;
        }
      case ReportTargetType.user ||
          ReportTargetType.observation ||
          ReportTargetType.message ||
          ReportTargetType.unknown:
        break;
    }
  }

  int _close(
    ReportTargetType type,
    String targetId,
    ModerationAction action,
    FakeUser moderator,
    String? note,
  ) {
    final open = _openOn(type, targetId);
    final trimmed = note?.trim();
    for (final r in open) {
      r
        ..status = action == ModerationAction.dismiss
            ? ReportStatus.dismissed
            : ReportStatus.actioned
        ..action = action
        ..handledAt = backend.now
        ..handledById = moderator.id
        ..resolutionNote = (trimmed == null || trimmed.isEmpty)
            ? null
            : trimmed;
    }
    return open.length;
  }
}
