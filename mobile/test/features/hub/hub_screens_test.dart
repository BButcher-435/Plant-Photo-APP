import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/time/clock.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/hub/fake_hub_world.dart';
import 'package:circuif/fake_api/hub/hub_fake_overrides.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/domain/hub_repository.dart';
import 'package:circuif/features/hub/hub_providers.dart';
import 'package:circuif/features/hub/presentation/announcement_detail_screen.dart';
import 'package:circuif/features/hub/presentation/contest_detail_screen.dart';
import 'package:circuif/features/hub/presentation/contest_entries_screen.dart';
import 'package:circuif/features/hub/presentation/contest_leaderboard_screen.dart';
import 'package:circuif/features/hub/presentation/event_detail_screen.dart';
import 'package:circuif/features/hub/presentation/hub_screen.dart';
import 'package:circuif/features/observations/presentation/map_tiles.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import 'hub_fixtures.dart';

/// A repository answering contest detail and leaderboard from scripts.
final class _ScriptedHub implements HubRepository {
  final List<ContestDetailOut> details = [];
  final List<LeaderboardOut> boards = [];
  int contestCalls = 0;
  int leaderboardCalls = 0;
  int joinCalls = 0;
  ApiException? joinError;

  @override
  Future<ContestDetailOut> contest(String slug) async {
    final i = contestCalls++;
    return details[i < details.length ? i : details.length - 1];
  }

  @override
  Future<ContestMeOut> join(String slug) async {
    joinCalls++;
    final error = joinError;
    if (error != null) {
      throw error;
    }
    return const ContestMeOut(
      joined: true,
      score: 0,
      entryCount: 0,
      rank: 4,
      isWinner: false,
    );
  }

  @override
  Future<LeaderboardOut> leaderboard(String slug, {int limit = 100}) async {
    final i = leaderboardCalls++;
    return boards[i < boards.length ? i : boards.length - 1];
  }

  @override
  Future<CursorPage<ContestOut>> contests(
    ContestListTab tab, {
    String? cursor,
    int limit = 20,
  }) async => const CursorPage.empty();

  @override
  Future<CursorPage<ContestEntryOut>> myEntries(
    String slug, {
    String? cursor,
    int limit = 20,
  }) async => const CursorPage.empty();

  @override
  Future<CursorPage<AnnouncementOut>> announcements({
    String? cursor,
    int limit = 20,
  }) async => const CursorPage.empty();

  @override
  Future<AnnouncementOut> announcement(String id) async =>
      AnnouncementOut.fromJson(announcementJson);

  @override
  Future<CursorPage<EventOut>> events(
    EventListTab tab, {
    String? cursor,
    int limit = 20,
  }) async => const CursorPage.empty();

  @override
  Future<EventDetailOut> event(String slug) async =>
      EventDetailOut.fromJson(eventDetailJson());
}

Future<ProviderContainer> _fakeContainer(FakeBackend backend) async {
  final container = ProviderContainer(
    overrides: [
      ...coreFakeOverrides(backend),
      ...hubFakeOverrides(backend),
      observationMapTilesEnabledProvider.overrideWithValue(false),
    ],
  );
  final session = container.read(sessionControllerProvider.notifier);
  await session.restore();
  await session.signIn('demo@example.com', 'dogaseverim1');
  return container;
}

ProviderContainer _scriptedContainer(_ScriptedHub hub, FakeClock clock) =>
    ProviderContainer(
      overrides: [
        ...coreFakeOverrides(FakeBackend(clock: clock)),
        hubRepositoryProvider.overrideWithValue(hub),
        observationMapTilesEnabledProvider.overrideWithValue(false),
      ],
    );

Finder _scrollableOf(String key) => find
    .descendant(
      of: find.byKey(ValueKey(key)),
      matching: find.byType(Scrollable),
    )
    .first;

Widget _app(ProviderContainer container, String initial) {
  Widget stub(GoRouterState state) =>
      Scaffold(body: Text('stub:${state.uri.path}'));
  final router = GoRouter(
    initialLocation: initial,
    routes: [
      GoRoute(
        path: AppRoutes.hub,
        builder: (_, state) =>
            HubScreen(initialTab: state.uri.queryParameters['tab']),
      ),
      GoRoute(
        path: AppRoutes.contestLeaderboardPattern,
        builder: (_, state) =>
            ContestLeaderboardScreen(slug: state.pathParameters['slug']!),
      ),
      GoRoute(
        path: AppRoutes.contestEntriesPattern,
        builder: (_, state) =>
            ContestEntriesScreen(slug: state.pathParameters['slug']!),
      ),
      GoRoute(
        path: AppRoutes.contestDetailPattern,
        builder: (_, state) =>
            ContestDetailScreen(slug: state.pathParameters['slug']!),
      ),
      GoRoute(
        path: AppRoutes.announcementDetailPattern,
        builder: (_, state) => AnnouncementDetailScreen(
          announcementId: state.pathParameters['announcementId']!,
          initial: state.extra is AnnouncementOut
              ? state.extra! as AnnouncementOut
              : null,
        ),
      ),
      GoRoute(
        path: AppRoutes.eventDetailPattern,
        builder: (_, state) =>
            EventDetailScreen(slug: state.pathParameters['slug']!),
      ),
      GoRoute(path: '/observations/:id', builder: (_, state) => stub(state)),
      GoRoute(path: '/users/:id', builder: (_, state) => stub(state)),
      GoRoute(path: AppRoutes.photo, builder: (_, state) => stub(state)),
    ],
  );
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp.router(
      theme: CircuifTheme.light(),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      routerConfig: router,
    ),
  );
}

void main() {
  testWidgets('S22 announcement target opens the "Duyurular" tab', (
    tester,
  ) async {
    final backend = newTestBackend();
    final container = await _fakeContainer(backend);
    addTearDown(container.dispose);
    await tester.pumpWidget(_app(container, AppRoutes.hubAnnouncements));
    await tester.pumpAndSettle();

    final pinned = FakeHubWorld.of(backend).announcements.first;
    expect(
      find.byKey(ValueKey('hub.announcement.pin.${pinned.id}')),
      findsOneWidget,
    );
    expect(
      find.byKey(const ValueKey('hub.contest.bahar-cicekleri-avi')),
      findsNothing,
    );
  });

  testWidgets('S15 hub tabs: contests, announcements and events', (
    tester,
  ) async {
    final backend = newTestBackend();
    final container = await _fakeContainer(backend);
    addTearDown(container.dispose);
    await tester.pumpWidget(_app(container, AppRoutes.hub));
    await tester.pumpAndSettle();

    // S15-1: the default segment is "active".
    expect(
      find.byKey(const ValueKey('hub.contest.bahar-cicekleri-avi')),
      findsOneWidget,
    );
    expect(find.text('3 gün kaldı'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('hub.contests.upcoming')));
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey('hub.contest.kus-gocu-haftasi')),
      findsOneWidget,
    );
    expect(find.text('5 gün sonra başlıyor'), findsOneWidget);

    // S15-2: the pinned announcement shows the pin icon.
    await tester.tap(find.byKey(const ValueKey('hub.tab.announcements')));
    await tester.pumpAndSettle();
    final pinned = FakeHubWorld.of(backend).announcements.first;
    expect(
      find.byKey(ValueKey('hub.announcement.pin.${pinned.id}')),
      findsOneWidget,
    );

    // S15-3: the past events segment.
    await tester.tap(find.byKey(const ValueKey('hub.tab.events')));
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey('hub.event.spil-dagi-bahar-yuruyusu')),
      findsOneWidget,
    );
    await tester.tap(find.byKey(const ValueKey('hub.events.past')));
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey('hub.event.endemik-flora-odul-toreni')),
      findsOneWidget,
    );
  });

  testWidgets('S16-3 joining replaces the join button with the standing', (
    tester,
  ) async {
    final backend = newTestBackend();
    final container = await _fakeContainer(backend);
    addTearDown(container.dispose);
    await tester.pumpWidget(
      _app(container, AppRoutes.contestDetail('bahar-cicekleri-avi')),
    );
    await tester.pumpAndSettle();

    expect(find.byKey(const ValueKey('contest.countdown')), findsOneWidget);
    expect(find.byKey(const ValueKey('contest.me')), findsNothing);
    await tester.tap(find.byKey(const ValueKey('contest.join')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('contest.join')), findsNothing);
    expect(find.byKey(const ValueKey('contest.me')), findsOneWidget);
    await tester.scrollUntilVisible(
      find.byKey(const ValueKey('contest.joined')),
      100,
      scrollable: _scrollableOf('contest.list'),
    );
    expect(find.byKey(const ValueKey('contest.joined')), findsOneWidget);
    expect(find.textContaining('Sıran 4'), findsOneWidget);

    await tester.tap(find.byKey(const ValueKey('contest.leaderboard')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('leaderboard.item.1')), findsOneWidget);
    // The private profile is a hidden participant, not tappable.
    expect(find.text('Gizli katılımcı'), findsOneWidget);
  });

  testWidgets('S16-1/S16-2 countdown ticks and refetches at zero', (
    tester,
  ) async {
    final clock = FakeClock();
    final hub = _ScriptedHub()
      ..details.addAll([
        ContestDetailOut.fromJson(contestDetailJson(secondsRemaining: 3661)),
        ContestDetailOut.fromJson(
          contestDetailJson(status: 'finished', secondsRemaining: null),
        ),
      ]);
    final container = _scriptedContainer(hub, clock);
    addTearDown(container.dispose);
    await tester.pumpWidget(_app(container, AppRoutes.contestDetail('k')));
    await tester.pump();
    await tester.pump();

    Text text() => tester.widget<Text>(
      find.byKey(const ValueKey('contest.countdown.text')),
    );
    expect(text().data, '01:01:01');
    clock.advance(const Duration(seconds: 1));
    await tester.pump(const Duration(seconds: 1));
    expect(text().data, '01:01:00');

    clock.advance(const Duration(seconds: 3660));
    await tester.pump(const Duration(seconds: 1));
    expect(text().data, '00:00:00');
    expect(hub.contestCalls, 1);
    await tester.pump(const Duration(seconds: 4));
    expect(hub.contestCalls, 1);
    await tester.pump(const Duration(seconds: 1));
    await tester.pump();
    expect(hub.contestCalls, 2);
    expect(find.byKey(const ValueKey('contest.finalizing')), findsOneWidget);
  });

  testWidgets('S16-4 contest_closed shows the message and refetches', (
    tester,
  ) async {
    final hub = _ScriptedHub()
      ..joinError = const ProblemException(status: 409, code: 'contest_closed')
      ..details.addAll([
        ContestDetailOut.fromJson(contestDetailJson(me: null)),
        ContestDetailOut.fromJson(
          contestDetailJson(status: 'finished', secondsRemaining: null),
        ),
      ]);
    final container = _scriptedContainer(hub, FakeClock());
    addTearDown(container.dispose);
    await tester.pumpWidget(_app(container, AppRoutes.contestDetail('k')));
    await tester.pump();
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('contest.join')));
    await tester.pump();
    await tester.pump();
    expect(hub.joinCalls, 1);
    expect(
      find.text('Bu yarışmaya artık katılım yapılamıyor.'),
      findsOneWidget,
    );
    expect(hub.contestCalls, 2);
    expect(find.byKey(const ValueKey('contest.join')), findsNothing);
  });

  testWidgets('S17 hidden participant and 30 s refresh until final', (
    tester,
  ) async {
    final hub = _ScriptedHub()
      ..boards.add(LeaderboardOut.fromJson(leaderboardJson));
    final container = _scriptedContainer(hub, FakeClock());
    addTearDown(container.dispose);
    await tester.pumpWidget(_app(container, AppRoutes.contestLeaderboard('k')));
    await tester.pump();
    await tester.pump();
    expect(find.byKey(const ValueKey('leaderboard.live')), findsOneWidget);
    expect(find.text('Gizli katılımcı'), findsOneWidget);
    expect(
      find.descendant(
        of: find.byKey(const ValueKey('leaderboard.item.2')),
        matching: find.byType(InkWell),
      ),
      findsNothing,
    );
    // The user is outside the list: pinned footer.
    expect(find.byKey(const ValueKey('leaderboard.me')), findsOneWidget);
    expect(hub.leaderboardCalls, 1);
    await tester.pump(const Duration(seconds: 30));
    await tester.pump();
    expect(hub.leaderboardCalls, 2);
  });

  testWidgets('S18 a disqualified entry shows "Sayılmadı" and no points', (
    tester,
  ) async {
    final backend = newTestBackend();
    final container = await _fakeContainer(backend);
    addTearDown(container.dispose);
    await tester.pumpWidget(
      _app(container, AppRoutes.contestEntries('endemik-flora-haftasi')),
    );
    await tester.pumpAndSettle();
    final entries = FakeHubWorld.of(backend)
        .contests['endemik-flora-haftasi']!
        .entries[backend.userIdsByKey['demo']]!;
    final disqualified = entries.last.observationId;
    expect(
      find.descendant(
        of: find.byKey(ValueKey('entries.status.$disqualified')),
        matching: find.text('Sayılmadı'),
      ),
      findsOneWidget,
    );
    expect(find.byKey(ValueKey('entries.points.$disqualified')), findsNothing);
    expect(
      find.byKey(ValueKey('entries.points.${entries.first.observationId}')),
      findsOneWidget,
    );
  });

  testWidgets('S19-1 an announcement with a contest opens S16', (tester) async {
    final hub = _ScriptedHub()
      ..details.add(ContestDetailOut.fromJson(contestDetailJson()));
    final container = _scriptedContainer(hub, FakeClock());
    addTearDown(container.dispose);
    await tester.pumpWidget(
      _app(
        container,
        AppRoutes.announcementDetail(announcementJson['id']! as String),
      ),
    );
    await tester.pump();
    await tester.pump();
    expect(find.text('https://example.org/yarisma'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('announcement.contest')));
    await tester.pump();
    await tester.pump();
    await tester.pump();
    expect(find.byKey(const ValueKey('contest.screen')), findsOneWidget);
    expect(hub.contestCalls, 1);
  });

  testWidgets('S20 gallery in position order and winners', (tester) async {
    final hub = _ScriptedHub();
    final container = _scriptedContainer(hub, FakeClock());
    addTearDown(container.dispose);
    await tester.pumpWidget(_app(container, AppRoutes.eventDetail('e')));
    await tester.pump();
    await tester.pump();
    expect(find.byKey(const ValueKey('event.winners')), findsOneWidget);
    await tester.scrollUntilVisible(
      find.byKey(const ValueKey('event.gallery.0')),
      100,
      scrollable: _scrollableOf('event.list'),
    );
    expect(find.byKey(const ValueKey('event.gallery')), findsOneWidget);
    expect(find.text('Manisa Kültür ve Sanat Merkezi'), findsOneWidget);
    // No coordinate text anywhere.
    expect(find.textContaining('38.5'), findsNothing);
    await tester.ensureVisible(find.byKey(const ValueKey('event.gallery.0')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('event.gallery.0')));
    await tester.pumpAndSettle();
    expect(find.text('stub:/photo'), findsOneWidget);
  });

  testWidgets('S20-2 no winners summary hides the winners block', (
    tester,
  ) async {
    final backend = newTestBackend();
    final container = await _fakeContainer(backend);
    addTearDown(container.dispose);
    await tester.pumpWidget(
      _app(container, AppRoutes.eventDetail('spil-dagi-bahar-yuruyusu')),
    );
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('event.place')), findsOneWidget);
    expect(find.byKey(const ValueKey('event.meetingPoint')), findsOneWidget);
    expect(find.textContaining('38.58'), findsNothing);
    expect(find.byKey(const ValueKey('event.winners')), findsNothing);
    expect(find.byKey(const ValueKey('event.gallery')), findsNothing);
  });
}
