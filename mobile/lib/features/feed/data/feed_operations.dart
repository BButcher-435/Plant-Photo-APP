/// API operations of the feed.
library;

import 'package:circuif/core/api/api_operation.dart';

/// `/feed` operations. The `near` parameter is never sent (no H3 on the
/// device in the demo).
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
