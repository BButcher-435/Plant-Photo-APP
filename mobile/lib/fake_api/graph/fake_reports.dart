/// The single report store of the fake world: `POST /reports` and
/// `GET /me/reports` (social graph) and the moderator queue
/// (`/admin/reports`) read and write the same records.
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/moderation/domain/moderation_models.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';

/// A report of the fake world: filed by a user or raised by a moderation
/// rule, and handled by a moderator.
final class FakeReport {
  /// Creates a report.
  FakeReport({
    required this.id,
    required this.targetType,
    required this.targetId,
    required this.reason,
    required this.createdAt,
    this.ownerId,
    this.reporterId,
    this.details,
    this.source = ReportSource.user,
    this.ruleName,
    this.status = ReportStatus.open,
  });

  /// `id`.
  final String id;

  /// `target_type`.
  final ReportTargetType targetType;

  /// `target_id`.
  final String targetId;

  /// `reason`.
  final ReportReason reason;

  /// `created_at`.
  final DateTime createdAt;

  /// Owner of the target when the report was filed (the account itself
  /// for a user report); `null` when the fake world cannot tell (message
  /// reports).
  final String? ownerId;

  /// Reporter (`null` for system reports).
  final String? reporterId;

  /// `details`.
  final String? details;

  /// `source`.
  final ReportSource source;

  /// `rule_name` of a system report.
  final String? ruleName;

  /// `status`.
  ReportStatus status;

  /// `action`.
  ModerationAction? action;

  /// `handled_at`.
  DateTime? handledAt;

  /// Handling moderator.
  String? handledById;

  /// `resolution_note`.
  String? resolutionNote;

  /// Whether the report waits for a decision.
  bool get isOpen =>
      status == ReportStatus.open || status == ReportStatus.reviewing;

  /// `priority` from the reason (docs/api.md 16.1).
  int get priority => switch (reason) {
    ReportReason.sensitiveLocation => 0,
    ReportReason.harassment => 1,
    ReportReason.inappropriate || ReportReason.copyright => 2,
    _ => 3,
  };
}

/// Reports of one [FakeBackend], oldest first. Seeded lazily on first use
/// (the seed reads posts and comments of [FakeSocialStore]) and again after
/// a reseed. Like the server, a reporter has at most one open report per
/// target.
final class FakeReportStore {
  FakeReportStore._(this.backend) {
    backend.addResetListener(() {
      _seeded = false;
      _reports.clear();
    });
  }

  /// The store of [backend] (created on first use).
  static FakeReportStore of(FakeBackend backend) =>
      _stores[backend] ??= FakeReportStore._(backend);

  static final Expando<FakeReportStore> _stores = Expando();

  /// The core fake world.
  final FakeBackend backend;

  bool _seeded = false;
  final List<FakeReport> _reports = [];

  /// Every report, oldest first (the live records).
  List<FakeReport> get all {
    _ensureSeeded();
    return _reports;
  }

  /// The open user report of [reporterId] on the target, if any.
  FakeReport? openUserReport(
    String reporterId,
    ReportTargetType type,
    String targetId,
  ) {
    for (final r in all) {
      if (r.isOpen &&
          r.source == ReportSource.user &&
          r.reporterId == reporterId &&
          r.targetType == type &&
          r.targetId == targetId) {
        return r;
      }
    }
    return null;
  }

  /// Adds [report] after the seeded ones.
  FakeReport add(FakeReport report) {
    all.add(report);
    return report;
  }

  /// The owner of a target, or `null` when the fake world does not know it.
  String? ownerOf(ReportTargetType type, String targetId) {
    final social = FakeSocialStore.of(backend);
    return switch (type) {
      ReportTargetType.user => backend.users[targetId]?.id,
      ReportTargetType.post => social.posts[targetId]?.authorId,
      ReportTargetType.comment => social.comments[targetId]?.authorId,
      ReportTargetType.observation => backend.observations[targetId]?.ownerId,
      ReportTargetType.message || ReportTargetType.unknown => null,
    };
  }

  void _ensureSeeded() {
    if (_seeded) {
      return;
    }
    _seeded = true;
    _reports.clear();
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
    final social = FakeSocialStore.of(backend);
    final now = backend.now;
    final posts = social.posts.values.where((p) => !p.deleted).toList();

    FakeReport add(
      ReportTargetType type,
      String targetId,
      String ownerId,
      ReportReason reason,
      Duration ago, {
      String? reporter,
      String? details,
      ReportSource source = ReportSource.user,
      String? ruleName,
      ReportStatus status = ReportStatus.open,
    }) {
      final report = FakeReport(
        id: backend.nextId(),
        source: source,
        targetType: type,
        targetId: targetId,
        ownerId: ownerId,
        reason: reason,
        createdAt: now.subtract(ago),
        reporterId: reporter,
        details: details,
        ruleName: ruleName,
        status: status,
      );
      _reports.add(report);
      return report;
    }

    add(
      ReportTargetType.user,
      can,
      can,
      ReportReason.harassment,
      const Duration(days: 3),
      reporter: demo,
      details: 'Yorumlarda başkalarıyla alay ediyor.',
      status: ReportStatus.reviewing,
    );
    final sensitive = backend.observations.values.where(
      (o) =>
          !o.deleted &&
          o.ownerId == elif &&
          o.status == ObservationStatus.verified &&
          o.visibility == ContentVisibility.public,
    );
    if (sensitive.isNotEmpty) {
      add(
        ReportTargetType.observation,
        sensitive.first.id,
        elif,
        ReportReason.sensitiveLocation,
        const Duration(hours: 2),
        reporter: demo,
        details: 'Fotoğraftaki patika levhası yeri açıkça gösteriyor.',
      );
    }
    final forest = posts.where(
      (p) => p.authorId == can && p.kind == PostKind.photo,
    );
    if (forest.isNotEmpty) {
      add(
        ReportTargetType.post,
        forest.first.id,
        can,
        ReportReason.copyright,
        const Duration(hours: 20),
        reporter: elif,
        details: 'Bu fotoğraflar başka bir sitede yayımlanmış.',
      );
      add(
        ReportTargetType.post,
        forest.first.id,
        can,
        ReportReason.copyright,
        const Duration(hours: 4),
        reporter: demo,
      );
    }
    final canComment = social.comments.values.where(
      (c) => c.authorId == can && !c.deleted,
    );
    if (canComment.isNotEmpty) {
      add(
        ReportTargetType.comment,
        canComment.first.id,
        can,
        ReportReason.spam,
        const Duration(hours: 10),
        reporter: expert,
        details: 'Aynı yorumu birçok gönderiye yazıyor.',
      );
    }
    final held = posts.where((p) => p.status == ContentStatus.held);
    if (held.isNotEmpty) {
      add(
        ReportTargetType.post,
        held.first.id,
        held.first.authorId,
        ReportReason.spam,
        const Duration(minutes: 50),
        source: ReportSource.system,
        ruleName: 'link_limit',
        // The server's fixed text of a system report: rule name and code.
        details: 'automatic: link_limit (too_many_links)',
      );
    }
    final walk = posts.where(
      (p) => p.authorId == elif && p.kind == PostKind.note,
    );
    if (walk.isNotEmpty) {
      add(
          ReportTargetType.post,
          walk.first.id,
          elif,
          ReportReason.misinformation,
          const Duration(days: 2),
          reporter: can,
          details: 'Yürüyüş tarihi yanlış yazılmış.',
          status: ReportStatus.dismissed,
        )
        ..action = ModerationAction.dismiss
        ..handledAt = now.subtract(const Duration(days: 1))
        ..resolutionNote = 'Yanıltıcı bir bilgi bulunmadı.';
    }
  }
}
