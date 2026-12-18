/// HTTP implementation of [ObservationRepository].
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/features/observations/data/observation_operations.dart';
import 'package:circuif/features/observations/domain/observation_repository.dart';

/// [ObservationRepository] over [ApiClient].
final class HttpObservationRepository implements ObservationRepository {
  /// Creates the repository.
  HttpObservationRepository(this._client);

  final ApiClient _client;

  @override
  Future<ObservationOut> submit(ObservationCreate body) async =>
      ObservationOut.fromJson(
        await _client.sendJson(
          ObservationOperations.submit,
          body: body.toJson(),
          retryable: true,
        ),
      );

  @override
  Future<CursorPage<ObservationOut>> mine({
    ObservationStatus? status,
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      ObservationOperations.mine,
      query: {'status': status?.wire, 'cursor': cursor, 'limit': limit},
    ),
    ObservationOut.fromJson,
  );

  @override
  Future<ObservationOut> get(String observationId) async =>
      ObservationOut.fromJson(
        await _client.getJson(
          ObservationOperations.get,
          path: {'observation_id': observationId},
        ),
      );

  @override
  Future<ObservationOut> updateVisibility(
    String observationId,
    ObservationVisibilityUpdate update,
  ) async => ObservationOut.fromJson(
    await _client.sendJson(
      ObservationOperations.update,
      path: {'observation_id': observationId},
      body: update.toJson(),
    ),
  );

  @override
  Future<void> delete(String observationId) => _client.sendVoid(
    ObservationOperations.delete,
    path: {'observation_id': observationId},
  );
}
