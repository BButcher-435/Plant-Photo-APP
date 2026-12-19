/// HTTP implementation of [SpeciesRepository].
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/features/species/data/species_operations.dart';
import 'package:circuif/features/species/domain/species_repository.dart';

/// [SpeciesRepository] over [ApiClient].
final class HttpSpeciesRepository implements SpeciesRepository {
  /// Creates the repository.
  HttpSpeciesRepository(this._client);

  final ApiClient _client;

  @override
  Future<List<CategoryOut>> categories() async =>
      (await _client.getJson(SpeciesOperations.categories))
          .list('items', CategoryOut.fromJson);

  @override
  Future<CursorPage<SpeciesSummary>> list(
    SpeciesQuery query, {
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      SpeciesOperations.list,
      query: {...query.toQuery(), 'cursor': cursor, 'limit': limit},
    ),
    SpeciesSummary.fromJson,
  );

  @override
  Future<SpeciesDetail> detail(String speciesId) async =>
      SpeciesDetail.fromJson(
        await _client.getJson(
          SpeciesOperations.detail,
          path: {'species_id': speciesId},
        ),
      );

  @override
  Future<bool> isBookmarked(String speciesId) async => (await _client.getJson(
    SpeciesOperations.bookmarkState,
    path: {'species_id': speciesId},
  )).boolean('bookmarked');

  @override
  Future<bool> bookmark(String speciesId) async => (await _client.sendJson(
    SpeciesOperations.bookmark,
    path: {'species_id': speciesId},
  )).boolean('bookmarked');

  @override
  Future<void> unbookmark(String speciesId) => _client.sendVoid(
    SpeciesOperations.unbookmark,
    path: {'species_id': speciesId},
  );

  @override
  Future<CursorPage<ObservationCardOut>> observations(
    String speciesId, {
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      SpeciesOperations.observations,
      path: {'species_id': speciesId},
      query: {'cursor': cursor, 'limit': limit},
    ),
    ObservationCardOut.fromJson,
  );
}
