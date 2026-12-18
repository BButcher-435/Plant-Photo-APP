/// The home and explore feeds.
library;

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/posts/domain/post_models.dart';

/// Which feed a list shows.
enum FeedTab {
  /// `GET /feed` ("Senin için").
  home,

  /// `GET /feed/explore` ("Keşfet").
  explore,
}

/// `GET /feed` and `GET /feed/explore` (items are `FeedItemOut`, which has
/// the fields of `PostCardOut`).
///
/// A next page can fail with 410 `feed_expired` or 422 `invalid_cursor`:
/// the caller reloads page 1 without a cursor.
abstract interface class FeedRepository {
  /// One page of [tab].
  Future<CursorPage<PostCardOut>> page(
    FeedTab tab, {
    String? cursor,
    int limit = 20,
  });
}
