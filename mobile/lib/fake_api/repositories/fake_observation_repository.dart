/// Fake [ObservationRepository] on [FakeBackend].
library;

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_paging.dart';
import 'package:circuif/features/observations/data/observation_operations.dart';
import 'package:circuif/features/observations/domain/observation_repository.dart';

/// [ObservationRepository] answering from the fake world.
final class FakeObservationRepository implements ObservationRepository {
  /// Creates the repository.
  FakeObservationRepository(this._backend, this._gate);

  final FakeBackend _backend;
  final AccessTokenGate _gate;

  @override
  Future<ObservationOut> submit(ObservationCreate body) => _gate.authorized((
    token,
  ) async {
    await _backend.call(ObservationOperations.submit.id);
    final user = _backend.userForToken(token);
    final created = _backend.submitObservation(user, body);
    return ObservationOut.fromJson(_backend.observationJson(created, user.id));
  });

  @override
  Future<CursorPage<ObservationOut>> mine({
    ObservationStatus? status,
    String? cursor,
    int limit = 20,
  }) => _gate.authorized((token) async {
    await _backend.call(ObservationOperations.mine.id);
    final user = _backend.userForToken(token);
    final all = _backend
        .observationsOf(user.id)
        .where((o) => status == null || o.status == status)
        .toList();
    final page = fakePage(
      all,
      scope: 'observations-mine|${user.id}',
      cursor: cursor,
      limit: limit,
    );
    return CursorPage(
      items: page.items
          .map(
            (o) =>
                ObservationOut.fromJson(_backend.observationJson(o, user.id)),
          )
          .toList(growable: false),
      nextCursor: page.nextCursor,
    );
  });

  @override
  Future<ObservationOut> get(String observationId) =>
      _gate.authorized((token) async {
        await _backend.call(ObservationOperations.get.id);
        final user = _backend.userForToken(token);
        final o = _backend.requireVisibleObservation(observationId, user.id);
        return ObservationOut.fromJson(_backend.observationJson(o, user.id));
      });

  @override
  Future<ObservationOut> updateVisibility(
    String observationId,
    ObservationVisibilityUpdate update,
  ) => _gate.authorized((token) async {
    await _backend.call(ObservationOperations.update.id);
    final user = _backend.userForToken(token);
    final o = _backend.observations[observationId];
    if (o == null || o.deleted || o.ownerId != user.id) {
      throw const ProblemException(status: 404, code: 'observation_not_found');
    }
    if (update.visibility == null && update.locationVisibility == null) {
      throw const ProblemException(status: 422, code: 'empty_update');
    }
    if (update.visibility != null) {
      o.visibility = update.visibility!;
    }
    if (update.locationVisibility != null) {
      o.requestedLocationVisibility = update.locationVisibility!;
    }
    return ObservationOut.fromJson(_backend.observationJson(o, user.id));
  });

  @override
  Future<void> delete(String observationId) => _gate.authorized((token) async {
    await _backend.call(ObservationOperations.delete.id);
    final user = _backend.userForToken(token);
    final o = _backend.observations[observationId];
    if (o == null || o.ownerId != user.id) {
      throw const ProblemException(status: 404, code: 'observation_not_found');
    }
    o.deleted = true;
  });
}
