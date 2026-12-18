/// API operations of the expert review panel.
library;

import 'package:circuif/core/api/api_operation.dart';

/// Operations of `/review/...`.
abstract final class ReviewOperations {
  /// `GET /review/queue`.
  static const queue = ApiOperation('review.queue', 'GET', '/review/queue');

  /// `GET /review/observations/{observation_id}`.
  static const detail = ApiOperation(
    'review.detail',
    'GET',
    '/review/observations/{observation_id}',
  );

  /// `POST /review/observations/{observation_id}/decision`.
  static const decide = ApiOperation(
    'review.decide',
    'POST',
    '/review/observations/{observation_id}/decision',
  );
}
