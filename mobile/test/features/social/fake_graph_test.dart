import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/graph/fake_graph_repositories.dart';
import 'package:circuif/fake_api/graph/fake_graph_world.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:flutter_test/flutter_test.dart';

final class _TokenGate implements AccessTokenGate {
  _TokenGate(this.token);

  final String token;

  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) =>
      call(token);
}

String _tokenOf(FakeBackend backend, String email) {
  final response = backend.login(email, 'dogaseverim1');
  return (response['tokens']! as Map)['access_token']! as String;
}

Matcher _problem(int status, String code) => isA<ProblemException>()
    .having((e) => e.status, 'status', status)
    .having((e) => e.code, 'code', code);

void main() {
  late FakeBackend backend;
  late FakeGraphWorld world;
  late String demo;
  late String elif;
  late String can;

  FakeSocialGraphRepository graphAs(String email) =>
      FakeSocialGraphRepository(world, _TokenGate(_tokenOf(backend, email)));

  FakeProfileRepository profilesAs(String email) =>
      FakeProfileRepository(world, _TokenGate(_tokenOf(backend, email)));

  setUp(() {
    backend = newTestBackend();
    world = FakeGraphWorld.of(backend);
    demo = backend.userIdsByKey['demo']!;
    elif = backend.userIdsByKey['elif']!;
    can = backend.userIdsByKey['can']!;
  });

  test('own profile counts the seeded graph', () async {
    final me = await graphAs('demo@example.com').profile(demo);
    expect(me.isSelf, isTrue);
    expect(me.followerCount, 2);
    expect(me.followingCount, 2);
    expect(me.contentVisible, isTrue);
  });

  test('following a private profile creates a pending request', () async {
    final repo = graphAs('demo@example.com');
    final before = await repo.profile(can);
    expect(before.contentVisible, isFalse);
    expect(await repo.follow(can), FollowStatus.pending);
    expect((await repo.profile(can)).viewerFollowStatus, FollowStatus.pending);
    await expectLater(
      repo.followers(can),
      throwsA(_problem(404, 'user_not_found')),
    );
    final canRepo = graphAs('can.demir@example.com');
    final requests = await canRepo.followRequests();
    expect(requests.items.map((r) => r.user.id), contains(demo));
    await canRepo.acceptRequest(demo);
    final after = await repo.profile(can);
    expect(after.viewerFollowStatus, FollowStatus.accepted);
    expect(after.contentVisible, isTrue);
    await expectLater(
      canRepo.acceptRequest(demo),
      throwsA(_problem(404, 'follow_request_not_found')),
    );
  });

  test('incoming request can be declined; followers can be removed', () async {
    final repo = graphAs('demo@example.com');
    final requests = await repo.followRequests();
    expect(requests.items.single.user.id, can);
    await repo.declineRequest(can);
    expect((await repo.followRequests()).items, isEmpty);
    await repo.removeFollower(elif);
    final followers = await repo.followers(demo);
    expect(followers.items.map((r) => r.user.id), isNot(contains(elif)));
  });

  test('a block drops both follow edges and hides both sides', () async {
    final repo = graphAs('demo@example.com');
    await repo.block(elif);
    await expectLater(
      repo.profile(elif),
      throwsA(_problem(404, 'user_not_found')),
    );
    await expectLater(
      graphAs('elif.yildiz@example.com').profile(demo),
      throwsA(_problem(404, 'user_not_found')),
    );
    expect(world.edge(demo, elif), isNull);
    expect(world.edge(elif, demo), isNull);
    final blocks = await repo.blocks();
    expect(blocks.items.single.userId, elif);
    await repo.unblock(elif);
    expect((await repo.profile(elif)).viewerFollowStatus, isNull);
    expect((await repo.blocks()).items, isEmpty);
  });

  test('reports are listed newest first with their status', () async {
    final repo = graphAs('demo@example.com');
    final receipt = await repo.report(
      ReportCreate(
        targetType: ReportTargetType.user,
        targetId: elif,
        reason: ReportReason.harassment,
      ),
    );
    expect(receipt.status, ReportStatus.open);
    final mine = await repo.myReports();
    expect(mine.items.first.id, receipt.id);
    expect(mine.items.first.reason, ReportReason.harassment);
    expect(mine.items.last.status, ReportStatus.reviewing);
    expect(mine.items.map((r) => r.id).toSet(), hasLength(mine.items.length));
    final again = await repo.report(
      ReportCreate(
        targetType: ReportTargetType.user,
        targetId: elif,
        reason: ReportReason.spam,
      ),
    );
    expect(again.id, receipt.id, reason: 'one open report per target');
    final elifs = (await graphAs('elif.yildiz@example.com').myReports()).items;
    expect(elifs.map((r) => r.id), isNot(contains(receipt.id)));
    expect(
      world.reports
          .where((r) => r.reporterId == backend.userIdsByKey['elif'])
          .map((r) => r.id),
      unorderedEquals(elifs.map((r) => r.id)),
    );
  });

  test(
    'journal: newest first, first-of-species once, others see public only',
    () async {
      final own = await profilesAs('demo@example.com')
          .journal(null, limit: 100);
      expect(own.items, isNotEmpty);
      for (var i = 1; i < own.items.length; i++) {
        expect(
          own.items[i - 1].observedAt.isBefore(own.items[i].observedAt),
          isFalse,
        );
      }
      final firsts = own.items.where((e) => e.isFirstOfSpecies).toList();
      expect(
        firsts.map((e) => e.species.id).toSet().length,
        firsts.length,
        reason: 'one first sighting per species',
      );
      final summary = await profilesAs('demo@example.com').summary(null);
      expect(summary.totals.observations, own.items.length);
      expect(summary.totals.firstSightings, firsts.length);
      final seenByOther = await profilesAs('elif.yildiz@example.com')
          .journal(demo, limit: 100);
      final hidden = backend
          .observationsOf(demo)
          .where((o) => o.visibility != ContentVisibility.public)
          .map((o) => o.id)
          .toSet();
      expect(
        seenByOther.items.where((e) => hidden.contains(e.observationId)),
        isEmpty,
      );
      await expectLater(
        profilesAs('demo@example.com').journal(can),
        throwsA(_problem(404, 'user_not_found')),
      );
    },
  );

  test('awards follow the journal totals', () async {
    final repo = profilesAs('demo@example.com');
    final summary = await repo.summary(null);
    final awards = await repo.awards(null);
    final codes = awards.items.map((a) => a.badge.code).toSet();
    expect(
      codes.contains('first_discovery'),
      summary.totals.uniqueSpecies >= 1,
    );
    expect(codes.contains('observer'), summary.totals.observations >= 5);
    expect(codes, isNot(contains('contest_podium')));
    expect(await repo.catalogue(), hasLength(6));
  });

  test('reseed restores the seeded graph', () async {
    final seeded = world.reports.length;
    final repo = graphAs('demo@example.com');
    await repo.block(elif);
    await repo.report(
      ReportCreate(
        targetType: ReportTargetType.user,
        targetId: elif,
        reason: ReportReason.spam,
      ),
    );
    expect(world.reports, hasLength(seeded + 1));
    backend.reseed();
    expect(world.blocks, isEmpty);
    expect(world.reports, hasLength(seeded));
    expect(
      world.reports.where(
        (r) => r.reason == ReportReason.spam && r.targetId == elif,
      ),
      isEmpty,
    );
    expect(world.edge(demo, backend.userIdsByKey['elif']!), isNotNull);
  });
}
