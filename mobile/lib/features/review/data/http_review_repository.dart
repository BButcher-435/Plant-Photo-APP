/// [ReviewRepository] over HTTP.
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/review/data/review_operations.dart';
import 'package:circuif/features/review/domain/review_models.dart';
import 'package:circuif/features/review/domain/review_repository.dart';

/// [ReviewRepository] on the [ApiClient].
final class HttpReviewRepository implements ReviewRepository {
  /// Creates the repository.
  HttpReviewRepository(this._api);

  final ApiClient _api;

  @override
  Future<CursorPage<ReviewQueueItem>> queue({
    String? category,
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _api.getJson(
      ReviewOperations.queue,
      query: {'category': category, 'limit': limit, 'cursor': cursor},
    ),
    ReviewQueueItem.fromJson,
  );

  @override
  Future<ReviewDetailOut> detail(String observationId) async =>
      ReviewDetailOut.fromJson(
        await _api.getJson(
          ReviewOperations.detail,
          path: {'observation_id': observationId},
        ),
      );

  @override
  Future<ReviewDecisionOut> decide(
    String observationId,
    ReviewDecision decision,
  ) async => ReviewDecisionOut.fromJson(
    await _api.sendJson(
      ReviewOperations.decide,
      path: {'observation_id': observationId},
      body: decision.toJson(),
    ),
  );
}
