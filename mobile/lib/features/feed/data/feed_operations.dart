/// API operations of the feed.
library;

import 'package:circuif/core/api/api_operation.dart';

/// `/feed` operations. `near` (a resolution-6 cell) is sent only after the
/// user turned "Yakınımda" on.
abstract final class FeedOperations {
  /// `GET /feed`: the caller's home feed.
  static const ApiOperation home = ApiOperation('feed.home', 'GET', '/feed');

  /// `GET /feed/explore`.
  static const ApiOperation explore = ApiOperation(
    'feed.explore',
    'GET',
    '/feed/explore',
  );
}
