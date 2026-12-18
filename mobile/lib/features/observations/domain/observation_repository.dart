/// Own observations: submit, list, detail, visibility, delete.
library;

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';

/// `/observations/...` operations. Implemented by
/// `HttpObservationRepository` and `FakeObservationRepository`. Errors are
/// `ApiException`s. Photo uploads go through `MediaUploader` first.
abstract interface class ObservationRepository {
  /// `POST /observations` (202, status `pending`). Safe to resend with the
  /// identical body (idempotent per `media_id`).
  Future<ObservationOut> submit(ObservationCreate body);

  /// `GET /observations/mine`, newest first. Restart without a cursor when
  /// [status] changes.
  Future<CursorPage<ObservationOut>> mine({
    ObservationStatus? status,
    String? cursor,
    int limit = 20,
  });

  /// `GET /observations/{observation_id}`; 404 `observation_not_found` when
  /// it is gone or not visible to the caller.
  Future<ObservationOut> get(String observationId);

  /// `PATCH /observations/{observation_id}`: visibility and/or location
  /// visibility of an own observation.
  Future<ObservationOut> updateVisibility(
    String observationId,
    ObservationVisibilityUpdate update,
  );

  /// `DELETE /observations/{observation_id}`.
  Future<void> delete(String observationId);
}
