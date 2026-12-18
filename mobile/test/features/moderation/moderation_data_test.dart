import 'dart:convert';
import 'dart:math';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/retry_policy.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/moderation/fake_moderation_world.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/moderation/data/http_moderation_repository.dart';
import 'package:circuif/features/moderation/domain/moderation_models.dart';
import 'package:circuif/features/moderation/domain/moderation_repository.dart';
import 'package:circuif/features/moderation/moderation_providers.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:circuif/features/social_graph/social_graph_providers.dart';
import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../helpers/fake_http_adapter.dart';
import 'moderation_fixtures.dart';
import 'moderation_test_support.dart';

final class _Gate implements AccessTokenGate {
  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) =>
      call('tok');
}

Matcher _problem(String code) =>
    throwsA(isA<ProblemException>().having((e) => e.code, 'code', code));

void main() {
  group('DTOs', () {
    test('AdminReportOut parses the server shape', () {
      final r = AdminReportOut.fromJson(adminReportJson());
      expect(r.id, 'r1');
      expect(r.source, ReportSource.user);
      expect(r.targetType, ReportTargetType.post);
      expect(r.reason, ReportReason.sensitiveLocation);
      expect(r.priority, 0);
      expect(r.status, ReportStatus.open);
      expect(r.isOpen, isTrue);
      expect(r.action, isNull);
      expect(r.reporter!.username, 'ayse.doga');
      expect(r.targetOwner!.role, UserRole.user);
      expect(r.targetOwner!.status, UserStatus.active);
      expect(r.handledBy, isNull);
      expect(r.openReportsOnTarget, 2);
      expect(r.createdAt.isUtc, isTrue);
    });

    test('handled report, system source and unknown values', () {
      final r = AdminReportOut.fromJson(
        adminReportJson(
          source: 'system',
          status: 'actioned',
          action: 'ban_user',
          reporter: null,
          handledAt: '2026-12-18T09:00:00Z',
          note: 'tekrar eden spam',
        ),
      );
      expect(r.source, ReportSource.system);
      expect(r.isOpen, isFalse);
      expect(r.action, ModerationAction.banUser);
      expect(r.reporter, isNull);
      expect(r.handledAt, DateTime.utc(2026, 12, 18, 9));
      expect(r.resolutionNote, 'tekrar eden spam');
      final odd = AdminReportOut.fromJson(
        adminReportJson(source: 'robot', action: 'freeze', reason: 'new'),
      );
      expect(odd.source, ReportSource.unknown);
      expect(odd.action, ModerationAction.unknown);
      expect(odd.reason, ReportReason.unknown);
    });

    test('target previews of every type', () {
      final post = AdminReportDetailOut.fromJson(
        reportDetailJson(target: postPreviewJson()),
      );
      expect(post.target.available, isTrue);
      expect(post.target.post!.kind, PostKind.photo);
      expect(post.target.post!.status, ContentStatus.held);
      expect(post.target.post!.media.single.thumbUrl, contains('thumb'));
      expect(post.target.post!.media.single.expiresAt, isNotNull);

      final comment = ReportTargetPreviewOut.fromJson(commentPreviewJson());
      expect(comment.comment!.parentId, 'c0');
      expect(comment.comment!.status, ContentStatus.removed);

      final user = ReportTargetPreviewOut.fromJson(userPreviewJson());
      expect(user.user!.username, 'can.jeoloji');
      expect(user.user!.status, UserStatus.banned);

      final observation = ReportTargetPreviewOut.fromJson(
        observationPreviewJson(),
      );
      final o = observation.observation!;
      expect(o.species!.isLocationSensitive, isTrue);
      expect(o.location.visibility, LocationVisibility.generalized);
      expect(o.location.cell!.resolution, 6);
      expect(o.media.thumbUrl, isNotNull);

      final message = ReportTargetPreviewOut.fromJson(messagePreviewJson());
      expect(message.message!.kind, MessageKind.image);
      expect(message.message!.sender!.username, 'mehmet.kus');
      expect(message.message!.image!.displayUrl, isNotNull);

      final gone = ReportTargetPreviewOut.fromJson({'available': false});
      expect(gone.available, isFalse);
      expect(gone.post, isNull);
    });

    test('request bodies carry only schema fields', () {
      expect(const ResolveRequest(action: ModerationAction.dismiss).toJson(), {
        'action': 'dismiss',
      });
      expect(
        const ResolveRequest(
          action: ModerationAction.removeContent,
          note: '  kural ihlali  ',
        ).toJson(),
        {'action': 'remove_content', 'note': 'kural ihlali'},
      );
      expect(
        const ResolveRequest(
          action: ModerationAction.banUser,
          note: '   ',
        ).toJson(),
        {'action': 'ban_user'},
      );
      expect(const ModerationNoteIn().toJson(), isEmpty);
      expect(const ModerationNoteIn('not').toJson(), {'note': 'not'});
      expect(
        const ReportQueueFilter(
          status: ReportStatus.dismissed,
          targetType: ReportTargetType.comment,
          reason: ReportReason.spam,
          source: ReportSource.system,
        ).toQuery(),
        {
          'status': 'dismissed',
          'target_type': 'comment',
          'reason': 'spam',
          'source': 'system',
        },
      );
      expect(
        const ReportQueueFilter(reason: ReportReason.spam),
        const ReportQueueFilter(reason: ReportReason.spam),
      );
    });
  });

  group('HTTP repository', () {
    late FakeHttpAdapter adapter;
    late HttpModerationRepository repo;

    CannedResponse answer(RecordedRequest r) {
      final path = r.uri.path;
      if (path.endsWith('/admin/reports')) {
        return CannedResponse.json(200, {
          'items': [adminReportJson()],
          'next_cursor': 'n2',
        });
      }
      if (path.endsWith('/resolve')) {
        return path.contains('/done/')
            ? CannedResponse.problem(409, 'report_already_resolved')
            : CannedResponse.json(200, {
                'action': 'remove_content',
                'target_type': 'post',
                'target_id': 'p1',
                'resolved_reports': 2,
              });
      }
      if (path.contains('/admin/reports/')) {
        return CannedResponse.json(200, reportDetailJson());
      }
      if (path.contains('/admin/posts/fail')) {
        return CannedResponse.problem(503, 'service_unavailable');
      }
      if (path.endsWith('/unban')) {
        return CannedResponse.problem(409, 'not_banned');
      }
      return const CannedResponse(204);
    }

    setUp(() {
      adapter = FakeHttpAdapter(answer);
      repo = HttpModerationRepository(
        ApiClient(
          baseUrl: 'http://10.0.2.2:8000',
          gate: _Gate.new,
          dio: Dio()..httpClientAdapter = adapter,
          retryPolicy: RetryPolicy(random: Random(1)),
          sleep: (_) async {},
          random: Random(2),
          logRequests: false,
        ),
      );
    });

    Map<String, Object?> bodyOf(RecordedRequest r) =>
        (jsonDecode(r.body) as Map).cast<String, Object?>();

    test('queue: filters, cursor, limit and bearer', () async {
      final page = await repo.reports(
        filter: const ReportQueueFilter(
          status: ReportStatus.actioned,
          targetType: ReportTargetType.user,
        ),
        cursor: 'c1',
      );
      expect(page.items.single.id, 'r1');
      expect(page.nextCursor, 'n2');
      final r = adapter.requests.single;
      expect(r.method, 'GET');
      expect(r.uri.path, '/api/v1/admin/reports');
      expect(r.uri.queryParameters, {
        'status': 'actioned',
        'target_type': 'user',
        'limit': '20',
        'cursor': 'c1',
      });
      expect(r.headers['Authorization'], 'Bearer tok');

      await repo.reports();
      expect(adapter.requests.last.uri.queryParameters, {'limit': '20'});
    });

    test('detail and resolve', () async {
      final detail = await repo.report('r1');
      expect(detail.report.id, 'r1');
      expect(adapter.requests.last.uri.path, '/api/v1/admin/reports/r1');

      final out = await repo.resolve(
        'r1',
        const ResolveRequest(action: ModerationAction.removeContent, note: 'x'),
      );
      expect(out.resolvedReports, 2);
      expect(out.action, ModerationAction.removeContent);
      final r = adapter.requests.last;
      expect(r.method, 'POST');
      expect(r.uri.path, '/api/v1/admin/reports/r1/resolve');
      expect(bodyOf(r), {'action': 'remove_content', 'note': 'x'});

      await expectLater(
        repo.resolve(
          'done',
          const ResolveRequest(action: ModerationAction.dismiss),
        ),
        _problem('report_already_resolved'),
      );
    });

    test('direct actions: paths, note bodies, ban without body', () async {
      await repo.removePost('p1', note: 'spam');
      await repo.restorePost('p1');
      await repo.removeComment('c1');
      await repo.restoreComment('c1', note: 'geri');
      await repo.banUser('u9');
      final sent = adapter.requests;
      expect(
        [for (final r in sent) '${r.method} ${r.uri.path}'],
        [
          'POST /api/v1/admin/posts/p1/remove',
          'POST /api/v1/admin/posts/p1/restore',
          'POST /api/v1/admin/comments/c1/remove',
          'POST /api/v1/admin/comments/c1/restore',
          'POST /api/v1/admin/users/u9/ban',
        ],
      );
      expect(bodyOf(sent[0]), {'note': 'spam'});
      expect(bodyOf(sent[1]), isEmpty);
      expect(bodyOf(sent[2]), isEmpty);
      expect(bodyOf(sent[3]), {'note': 'geri'});
      expect(sent[4].body, isEmpty);
      await expectLater(repo.unbanUser('u9'), _problem('not_banned'));
    });

    test('a failed decision is never resent automatically', () async {
      await expectLater(
        repo.removePost('fail'),
        throwsA(isA<ProblemException>()),
      );
      expect(adapter.requests, hasLength(1));
    });
  });

  group('fake world', () {
    late ProviderContainer container;
    late FakeBackend backend;
    late FakeModerationWorld world;
    late ModerationRepository repo;

    Future<void> signIn(String email) async {
      await container
          .read(sessionControllerProvider.notifier)
          .signIn(email, testPassword);
    }

    setUp(() async {
      (container, backend, world) = await signedInModeration();
      repo = container.read(moderationRepositoryProvider);
    });

    tearDown(() => container.dispose());

    String id(String key) => backend.userIdsByKey[key]!;

    test('only moderators may use the panel', () async {
      await signIn('demo@example.com');
      await expectLater(repo.reports(), _problem('permission_denied'));
      await signIn('uzman@example.com');
      await expectLater(repo.reports(), _problem('permission_denied'));
    });

    test('open queue by priority then age; history newest first', () async {
      final open = (await repo.reports()).items;
      expect(open, isNotEmpty);
      expect(open.every((r) => r.isOpen), isTrue);
      for (var i = 1; i < open.length; i++) {
        final a = open[i - 1];
        final b = open[i];
        expect(
          a.priority < b.priority ||
              (a.priority == b.priority && !a.createdAt.isAfter(b.createdAt)),
          isTrue,
        );
      }
      expect(open.first.reason, ReportReason.sensitiveLocation);
      expect(open.first.priority, 0);
      final forest = open.where(
        (r) =>
            r.targetType == ReportTargetType.post &&
            r.reason == ReportReason.copyright,
      );
      expect(forest, hasLength(2));
      expect(forest.first.openReportsOnTarget, 2);
      final system = open.singleWhere((r) => r.source == ReportSource.system);
      expect(system.reporter, isNull);
      expect(system.ruleName, isNotNull);

      final dismissed = (await repo.reports(
        filter: const ReportQueueFilter(status: ReportStatus.dismissed),
      )).items;
      expect(dismissed.single.action, ModerationAction.dismiss);
      final comments = (await repo.reports(
        filter: const ReportQueueFilter(targetType: ReportTargetType.comment),
      )).items;
      expect(comments.single.targetType, ReportTargetType.comment);
      final bySource = (await repo.reports(
        filter: const ReportQueueFilter(source: ReportSource.system),
      )).items;
      expect(bySource.single.id, system.id);
    });

    test('paging uses opaque cursors bound to the filter', () async {
      final first = await repo.reports(limit: 2);
      expect(first.items, hasLength(2));
      final second = await repo.reports(cursor: first.nextCursor, limit: 2);
      expect(second.items.first.id, isNot(first.items.first.id));
      await expectLater(
        repo.reports(
          filter: const ReportQueueFilter(status: ReportStatus.dismissed),
          cursor: first.nextCursor,
        ),
        _problem('invalid_cursor'),
      );
    });

    test('observation preview has the public location only', () async {
      final report = (await repo.reports()).items.firstWhere(
        (r) => r.targetType == ReportTargetType.observation,
      );
      final detail = await repo.report(report.id);
      final o = detail.target.observation!;
      final raw = backend.observations[report.targetId]!;
      expect(o.location.visibility, isNot(LocationVisibility.exact));
      expect(o.location.latitude, isNot(raw.rawLatitude));
      await expectLater(repo.report('missing'), _problem('report_not_found'));
    });

    test('resolving removes the post and closes every open report', () async {
      final copyright = (await repo.reports()).items.firstWhere(
        (r) => r.reason == ReportReason.copyright,
      );
      final out = await repo.resolve(
        copyright.id,
        const ResolveRequest(
          action: ModerationAction.removeContent,
          note: 'telif',
        ),
      );
      expect(out.resolvedReports, 2);
      final post = FakeSocialStore.of(backend).posts[copyright.targetId]!;
      expect(post.status, ContentStatus.removed);
      final open = (await repo.reports()).items;
      expect(open.where((r) => r.targetId == copyright.targetId), isEmpty);
      final actioned = (await repo.reports(
        filter: const ReportQueueFilter(status: ReportStatus.actioned),
      )).items;
      expect(actioned, hasLength(2));
      expect(actioned.first.resolutionNote, 'telif');
      expect(actioned.first.handledBy!.role, UserRole.moderator);
      await expectLater(
        repo.resolve(
          copyright.id,
          const ResolveRequest(action: ModerationAction.dismiss),
        ),
        _problem('report_already_resolved'),
      );
      await repo.restorePost(copyright.targetId);
      expect(post.status, ContentStatus.published);
    });

    test('dismiss publishes a held post', () async {
      final system = (await repo.reports()).items.firstWhere(
        (r) => r.source == ReportSource.system,
      );
      final post = FakeSocialStore.of(backend).posts[system.targetId]!;
      expect(post.status, ContentStatus.held);
      await repo.resolve(
        system.id,
        const ResolveRequest(action: ModerationAction.dismiss),
      );
      expect(post.status, ContentStatus.published);
    });

    test('ban_user bans the owner and ends their sessions', () async {
      final user = (await repo.reports()).items.firstWhere(
        (r) => r.targetType == ReportTargetType.user,
      );
      final can = backend.users[id('can')]!;
      await repo.resolve(
        user.id,
        const ResolveRequest(action: ModerationAction.banUser),
      );
      expect(can.status, UserStatus.banned);
      await repo.unbanUser(can.id);
      expect(can.status, UserStatus.active);
      await expectLater(repo.unbanUser(can.id), _problem('not_banned'));
    });

    test('comments: remove hides them, restore brings them back', () async {
      final report = (await repo.reports()).items.firstWhere(
        (r) => r.targetType == ReportTargetType.comment,
      );
      final comment = FakeSocialStore.of(backend).comments[report.targetId]!;
      await repo.removeComment(comment.id, note: 'spam');
      expect(comment.deleted, isTrue);
      final detail = await repo.report(report.id);
      expect(detail.report.status, ReportStatus.actioned);
      expect(detail.target.comment!.status, ContentStatus.removed);
      expect(detail.target.comment!.deleted, isFalse);
      await repo.restoreComment(comment.id);
      expect(comment.deleted, isFalse);
      await expectLater(
        repo.removeComment('missing'),
        _problem('comment_not_found'),
      );
      await expectLater(repo.removePost('missing'), _problem('post_not_found'));
    });

    test('one report store: a report filed in the app reaches the queue and '
        'the decision reaches the reporter', () async {
      await signIn('demo@example.com');
      final graph = container.read(socialGraphRepositoryProvider);
      final mineBefore = (await graph.myReports()).items;
      final seededOwn = mineBefore.map((r) => r.id).toSet();
      expect(
        world.reports
            .where((r) => r.reporterId == id('demo'))
            .map((r) => r.id)
            .toSet(),
        seededOwn,
        reason: 'the seeded reports of demo are the ones Şikâyetlerim lists',
      );
      final post = FakeSocialStore.of(backend).posts.values.firstWhere(
        (p) =>
            p.authorId == id('elif') &&
            !p.deleted &&
            p.status == ContentStatus.published &&
            world.reports.every((r) => r.targetId != p.id),
      );
      final receipt = await graph.report(
        ReportCreate(
          targetType: ReportTargetType.post,
          targetId: post.id,
          reason: ReportReason.inappropriate,
          details: 'Uygunsuz fotoğraf.',
        ),
      );

      await signIn(moderatorEmail);
      final queued = (await repo.reports()).items.singleWhere(
        (r) => r.id == receipt.id,
      );
      expect(queued.targetId, post.id);
      expect(queued.reporter!.id, id('demo'));
      expect(queued.targetOwner!.id, id('elif'));
      expect(queued.details, 'Uygunsuz fotoğraf.');
      await repo.resolve(
        receipt.id,
        const ResolveRequest(action: ModerationAction.removeContent),
      );
      final seededHandled = world.reports.firstWhere(
        (r) =>
            r.reporterId == id('demo') && r.targetType == ReportTargetType.user,
      );
      await repo.resolve(
        seededHandled.id,
        const ResolveRequest(action: ModerationAction.dismiss),
      );

      await signIn('demo@example.com');
      final mine = {for (final r in (await graph.myReports()).items) r.id: r};
      expect(mine[receipt.id]!.status, ReportStatus.actioned);
      expect(mine[receipt.id]!.handledAt, backend.now);
      expect(mine[seededHandled.id]!.status, ReportStatus.dismissed);
      expect(mine[seededHandled.id]!.handledAt, isNotNull);
      expect(
        mine.values
            .where((r) => r.id != receipt.id && r.id != seededHandled.id)
            .every((r) => r.handledAt == null && r.status == ReportStatus.open),
        isTrue,
      );
    });

    test('staff and self cannot be targeted', () async {
      final me = backend.userByEmail('moderator@example.com')!;
      await expectLater(repo.banUser(me.id), _problem('cannot_target_self'));
      final other = backend.userByEmail('moderator.iki@example.com');
      expect(other, isNull);
      await signIn('moderator.iki@example.com');
      await expectLater(repo.banUser(me.id), _problem('cannot_target_staff'));
      await expectLater(repo.banUser('missing'), _problem('user_not_found'));
      expect(world.reports, isNotEmpty);
    });
  });
}
