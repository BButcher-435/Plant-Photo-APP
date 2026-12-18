/// HTTP implementation of [HubRepository].
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/hub/data/hub_operations.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/domain/hub_repository.dart';

/// [HubRepository] over [ApiClient].
final class HttpHubRepository implements HubRepository {
  /// Creates the repository.
  HttpHubRepository(this._client);

  final ApiClient _client;

  @override
  Future<CursorPage<ContestOut>> contests(
    ContestListTab tab, {
    String? cursor,
    int limit = 20,
  }) async {
    final page = ContestPageOut.fromJson(
      await _client.getJson(
        HubOperations.contests,
        query: {'status': tab.wire, 'limit': limit, 'cursor': cursor},
      ),
    );
    return CursorPage(items: page.items, nextCursor: page.nextCursor);
  }

  @override
  Future<ContestDetailOut> contest(String slug) async =>
      ContestDetailOut.fromJson(
        await _client.getJson(HubOperations.contest, path: {'slug': slug}),
      );

  @override
  Future<ContestMeOut> join(String slug) async => ContestMeOut.fromJson(
    await _client.sendJson(
      HubOperations.join,
      path: {'slug': slug},
      retryable: true,
    ),
  );

  @override
  Future<LeaderboardOut> leaderboard(String slug, {int limit = 100}) async =>
      LeaderboardOut.fromJson(
        await _client.getJson(
          HubOperations.leaderboard,
          path: {'slug': slug},
          query: {'limit': limit},
        ),
      );

  @override
  Future<CursorPage<ContestEntryOut>> myEntries(
    String slug, {
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      HubOperations.myEntries,
      path: {'slug': slug},
      query: {'limit': limit, 'cursor': cursor},
    ),
    ContestEntryOut.fromJson,
  );

  @override
  Future<CursorPage<AnnouncementOut>> announcements({
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      HubOperations.announcements,
      query: {'limit': limit, 'cursor': cursor},
    ),
    AnnouncementOut.fromJson,
  );

  @override
  Future<AnnouncementOut> announcement(String id) async =>
      AnnouncementOut.fromJson(
        await _client.getJson(
          HubOperations.announcement,
          path: {'announcement_id': id},
        ),
      );

  @override
  Future<CursorPage<EventOut>> events(
    EventListTab tab, {
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      HubOperations.events,
      query: {'when': tab.wire, 'limit': limit, 'cursor': cursor},
    ),
    EventOut.fromJson,
  );

  @override
  Future<EventDetailOut> event(String slug) async => EventDetailOut.fromJson(
    await _client.getJson(HubOperations.event, path: {'slug': slug}),
  );
}
