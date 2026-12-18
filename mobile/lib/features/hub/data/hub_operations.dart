/// API operations of contests, announcements and community events.
library;

import 'package:circuif/core/api/api_operation.dart';

/// `/contests`, `/announcements` and `/events` operations (read-only plus
/// joining a contest). Admin operations are not used.
abstract final class HubOperations {
  /// `GET /contests?status=active|upcoming|past`.
  static const ApiOperation contests = ApiOperation(
    'hub.contests',
    'GET',
    '/contests',
    auth: AuthMode.none,
  );

  /// `GET /contests/{slug}` (`me` with a token).
  static const ApiOperation contest = ApiOperation(
    'hub.contest',
    'GET',
    '/contests/{slug}',
  );

  /// `POST /contests/{slug}/join` (no body, idempotent).
  static const ApiOperation join = ApiOperation(
    'hub.join',
    'POST',
    '/contests/{slug}/join',
  );

  /// `GET /contests/{slug}/leaderboard`.
  static const ApiOperation leaderboard = ApiOperation(
    'hub.leaderboard',
    'GET',
    '/contests/{slug}/leaderboard',
  );

  /// `GET /contests/{slug}/entries/mine`.
  static const ApiOperation myEntries = ApiOperation(
    'hub.myEntries',
    'GET',
    '/contests/{slug}/entries/mine',
  );

  /// `GET /announcements`.
  static const ApiOperation announcements = ApiOperation(
    'hub.announcements',
    'GET',
    '/announcements',
    auth: AuthMode.none,
  );

  /// `GET /announcements/{announcement_id}`.
  static const ApiOperation announcement = ApiOperation(
    'hub.announcement',
    'GET',
    '/announcements/{announcement_id}',
  );

  /// `GET /events?when=upcoming|past`.
  static const ApiOperation events = ApiOperation(
    'hub.events',
    'GET',
    '/events',
    auth: AuthMode.none,
  );

  /// `GET /events/{slug}`.
  static const ApiOperation event = ApiOperation(
    'hub.event',
    'GET',
    '/events/{slug}',
  );
}
