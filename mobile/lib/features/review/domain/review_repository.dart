/// Repository of the expert review panel.
library;

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/review/domain/review_models.dart';

/// Expert review (API_NOTES.md 16): role `expert` only.
abstract interface class ReviewRepository {
  /// `GET /review/queue`, oldest first; [category] narrows the scope.
  Future<CursorPage<ReviewQueueItem>> queue({
    String? category,
    String? cursor,
    int limit = 20,
  });

  /// `GET /review/observations/{observation_id}`.
  Future<ReviewDetailOut> detail(String observationId);

  /// `POST /review/observations/{observation_id}/decision`. Never resent
  /// automatically.
  Future<ReviewDecisionOut> decide(
    String observationId,
    ReviewDecision decision,
  );
}
