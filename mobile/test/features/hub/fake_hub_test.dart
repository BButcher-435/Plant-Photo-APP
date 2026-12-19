import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/hub/fake_hub_world.dart';
import 'package:circuif/fake_api/hub/hub_fake_overrides.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/hub_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  late ProviderContainer container;

  setUp(() async {
    final backend = newTestBackend();
    container = ProviderContainer(
      overrides: [...coreFakeOverrides(backend), ...hubFakeOverrides(backend)],
    );
    final session = container.read(sessionControllerProvider.notifier);
    await session.restore();
    await session.signIn('demo@example.com', 'dogaseverim1');
  });

  tearDown(() => container.dispose());

  test('contest tabs list contests by their status', () async {
    final repo = container.read(hubRepositoryProvider);
    final active = await repo.contests(ContestListTab.active);
    final upcoming = await repo.contests(ContestListTab.upcoming);
    final past = await repo.contests(ContestListTab.past);
    expect(active.items.map((c) => c.status), [ContestStatus.active]);
    expect(upcoming.items.map((c) => c.status), [ContestStatus.scheduled]);
    expect(past.items.map((c) => c.status), [
      ContestStatus.finished,
      ContestStatus.archived,
    ]);
  });

  test('joining is idempotent and closed contests answer 409', () async {
    final repo = container.read(hubRepositoryProvider);
    final before = await repo.contest('bahar-cicekleri-avi');
    expect(before.me!.joined, isFalse);
    expect(before.secondsRemaining, greaterThan(0));
    final me = await repo.join('bahar-cicekleri-avi');
    expect(me.joined, isTrue);
    expect(me.rank, 4);
    final again = await repo.join('bahar-cicekleri-avi');
    expect(again.rank, 4);
    final detail = await repo.contest('bahar-cicekleri-avi');
    expect(detail.contest.participantCount, 4);
    await expectLater(
      repo.join('endemik-flora-haftasi'),
      throwsA(
        isA<ProblemException>().having((e) => e.code, 'code', 'contest_closed'),
      ),
    );
    await expectLater(
      repo.contest('yok'),
      throwsA(
        isA<ProblemException>().having(
          (e) => e.code,
          'code',
          'contest_not_found',
        ),
      ),
    );
  });

  test('finished contest: final leaderboard, winner and entries', () async {
    final repo = container.read(hubRepositoryProvider);
    final board = await repo.leaderboard('endemik-flora-haftasi');
    expect(board.finalized, isTrue);
    expect(board.items.first.user!.username, 'demo');
    // The private profile hides from the leaderboard.
    expect(board.items.last.user, isNull);
    expect(board.me!.isWinner, isTrue);
    final entries = await repo.myEntries('endemik-flora-haftasi');
    expect(entries.items.map((e) => e.status), [
      EntryStatus.counted,
      EntryStatus.counted,
      EntryStatus.disqualified,
    ]);
  });

  test('announcements are pinned first and events split by time', () async {
    final repo = container.read(hubRepositoryProvider);
    final announcements = await repo.announcements();
    expect(announcements.items.first.isPinned, isTrue);
    expect(announcements.items.skip(1).every((a) => !a.isPinned), isTrue);
    final upcoming = await repo.events(EventListTab.upcoming);
    final past = await repo.events(EventListTab.past);
    expect(upcoming.items.map((e) => e.slug), [
      'fotograf-atolyesi',
      'spil-dagi-bahar-yuruyusu',
    ]);
    expect(past.items.single.status, EventStatus.completed);
    final detail = await repo.event(past.items.single.slug);
    expect(detail.gallery.map((g) => g.position), [0, 1, 2]);
    expect(detail.winnersSummary!.winners, hasLength(3));
  });

  test('reseed restores the world', () async {
    final repo = container.read(hubRepositoryProvider);
    await repo.join('kus-gocu-haftasi');
    final world = FakeHubWorld.of(container.read(fakeBackendProvider));
    expect(world.contests['kus-gocu-haftasi']!.standings, hasLength(2));
    world.backend.reseed();
    expect(world.contests['kus-gocu-haftasi']!.standings, hasLength(1));
  });
}
