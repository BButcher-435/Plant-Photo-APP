/// Fake [HubRepository] on [FakeHubWorld].
library;

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_paging.dart';
import 'package:circuif/fake_api/hub/fake_hub_world.dart';
import 'package:circuif/features/hub/data/hub_operations.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/domain/hub_repository.dart';

/// [HubRepository] answering from the fake world. Every call runs with the
/// signed-in user (the hub is only reachable with a session).
final class FakeHubRepository implements HubRepository {
  /// Creates the repository.
  FakeHubRepository(this._world, this._gate);

  final FakeHubWorld _world;
  final AccessTokenGate _gate;

  FakeBackend get _backend => _world.backend;

  Future<T> _run<T>(String opId, T Function(String userId) body) =>
      _gate.authorized((token) async {
        await _backend.call(opId);
        final user = _backend.userForToken(token);
        return body(user.id);
      });

  @override
  Future<CursorPage<ContestOut>> contests(
    ContestListTab tab, {
    String? cursor,
    int limit = 20,
  }) => _run(HubOperations.contests.id, (userId) {
    final page = fakePage(
      _world.contestList(tab),
      scope: '${HubOperations.contests.id}|${tab.wire}',
      cursor: cursor,
      limit: limit,
    );
    return CursorPage(
      items: [for (final c in page.items) _world.card(c)],
      nextCursor: page.nextCursor,
    );
  });

  @override
  Future<ContestDetailOut> contest(String slug) => _run(
    HubOperations.contest.id,
    (userId) => _world.detail(_world.requireContest(slug), userId),
  );

  @override
  Future<ContestMeOut> join(String slug) => _run(
    HubOperations.join.id,
    (userId) => _world.join(_world.requireContest(slug), userId),
  );

  @override
  Future<LeaderboardOut> leaderboard(String slug, {int limit = 100}) => _run(
    HubOperations.leaderboard.id,
    (userId) => _world.leaderboard(_world.requireContest(slug), userId, limit),
  );

  @override
  Future<CursorPage<ContestEntryOut>> myEntries(
    String slug, {
    String? cursor,
    int limit = 20,
  }) => _run(HubOperations.myEntries.id, (userId) {
    final contest = _world.requireContest(slug);
    return fakePage(
      _world.entriesOf(contest, userId),
      scope: '${HubOperations.myEntries.id}|$slug|$userId',
      cursor: cursor,
      limit: limit,
    );
  });

  @override
  Future<CursorPage<AnnouncementOut>> announcements({
    String? cursor,
    int limit = 20,
  }) => _run(
    HubOperations.announcements.id,
    (userId) => fakePage(
      _world.announcements,
      scope: HubOperations.announcements.id,
      cursor: cursor,
      limit: limit,
    ),
  );

  @override
  Future<AnnouncementOut> announcement(String id) => _run(
    HubOperations.announcement.id,
    (userId) => _world.requireAnnouncement(id),
  );

  @override
  Future<CursorPage<EventOut>> events(
    EventListTab tab, {
    String? cursor,
    int limit = 20,
  }) => _run(HubOperations.events.id, (userId) {
    final page = fakePage(
      _world.eventList(tab),
      scope: '${HubOperations.events.id}|${tab.wire}',
      cursor: cursor,
      limit: limit,
    );
    return CursorPage(
      items: [for (final e in page.items) _world.eventCard(e)],
      nextCursor: page.nextCursor,
    );
  });

  @override
  Future<EventDetailOut> event(String slug) => _run(
    HubOperations.event.id,
    (userId) => _world.eventDetail(_world.requireEvent(slug)),
  );
}
