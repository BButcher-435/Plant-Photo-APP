/// Species encyclopedia endpoints.
library;

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';

/// `/species/...` operations. Implemented by `HttpSpeciesRepository` and
/// `FakeSpeciesRepository`. Errors are `ApiException`s.
abstract interface class SpeciesRepository {
  /// `GET /species/categories`.
  Future<List<CategoryOut>> categories();

  /// `GET /species`. With `query.q` the API returns a single relevance
  /// page (`nextCursor` is always null; sending a cursor with `q` is 422
  /// `invalid_cursor`). Short or invalid search text: 422
  /// `invalid_search_query`.
  Future<CursorPage<SpeciesSummary>> list(
    SpeciesQuery query, {
    String? cursor,
    int limit = 20,
  });

  /// `GET /species/{species_id}`; 404 `species_not_found`.
  Future<SpeciesDetail> detail(String speciesId);

  /// `GET /species/{species_id}/bookmark`.
  Future<bool> isBookmarked(String speciesId);

  /// `PUT /species/{species_id}/bookmark`; returns the new state (true).
  Future<bool> bookmark(String speciesId);

  /// `DELETE /species/{species_id}/bookmark`.
  Future<void> unbookmark(String speciesId);

  /// `GET /species/{species_id}/observations`: public verified
  /// observations of the species, newest first (`limit` 1-50).
  Future<CursorPage<ObservationCardOut>> observations(
    String speciesId, {
    String? cursor,
    int limit = 20,
  });
}
