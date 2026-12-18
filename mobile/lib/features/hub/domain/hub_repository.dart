/// Contests, announcements and community events (S15-S20).
library;

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';

/// Read-only hub API plus joining a contest.
///
/// Errors: 404 `contest_not_found` / `event_not_found`, 409
/// `contest_closed` on join, 422 `invalid_cursor`.
abstract interface class HubRepository {
  /// `GET /contests?status=<tab>`.
  Future<CursorPage<ContestOut>> contests(
    ContestListTab tab, {
    String? cursor,
    int limit = 20,
  });

  /// `GET /contests/{slug}`.
  Future<ContestDetailOut> contest(String slug);

  /// `POST /contests/{slug}/join`.
  Future<ContestMeOut> join(String slug);

  /// `GET /contests/{slug}/leaderboard?limit=<limit>`.
  Future<LeaderboardOut> leaderboard(String slug, {int limit = 100});

  /// `GET /contests/{slug}/entries/mine`.
  Future<CursorPage<ContestEntryOut>> myEntries(
    String slug, {
    String? cursor,
    int limit = 20,
  });

  /// `GET /announcements`.
  Future<CursorPage<AnnouncementOut>> announcements({
    String? cursor,
    int limit = 20,
  });

  /// `GET /announcements/{announcement_id}`.
  Future<AnnouncementOut> announcement(String id);

  /// `GET /events?when=<tab>`.
  Future<CursorPage<EventOut>> events(
    EventListTab tab, {
    String? cursor,
    int limit = 20,
  });

  /// `GET /events/{slug}`.
  Future<EventDetailOut> event(String slug);
}
