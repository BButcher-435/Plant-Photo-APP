/// HTTP implementation of [FeedRepository].
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/feed/data/feed_operations.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/posts/domain/post_models.dart';

/// [FeedRepository] over [ApiClient]. Never sends `near`.
final class HttpFeedRepository implements FeedRepository {
  /// Creates the repository.
  HttpFeedRepository(this._client);

  final ApiClient _client;

  @override
  Future<CursorPage<PostCardOut>> page(
    FeedTab tab, {
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      tab == FeedTab.home ? FeedOperations.home : FeedOperations.explore,
      query: {'cursor': cursor, 'limit': limit},
    ),
    PostCardOut.fromJson,
  );
}
