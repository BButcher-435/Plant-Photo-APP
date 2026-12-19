/// API operations of the species feature.
library;

import 'package:circuif/core/api/api_operation.dart';

/// `/species/...` operations.
abstract final class SpeciesOperations {
  /// `GET /species/categories`.
  static const ApiOperation categories = ApiOperation(
    'species.categories',
    'GET',
    '/species/categories',
    auth: AuthMode.none,
  );

  /// `GET /species`.
  static const ApiOperation list = ApiOperation(
    'species.list',
    'GET',
    '/species',
    auth: AuthMode.none,
  );

  /// `GET /species/{species_id}`.
  static const ApiOperation detail = ApiOperation(
    'species.detail',
    'GET',
    '/species/{species_id}',
    auth: AuthMode.none,
  );

  /// `GET /species/{species_id}/bookmark`.
  static const ApiOperation bookmarkState = ApiOperation(
    'species.bookmarkState',
    'GET',
    '/species/{species_id}/bookmark',
  );

  /// `PUT /species/{species_id}/bookmark`.
  static const ApiOperation bookmark = ApiOperation(
    'species.bookmark',
    'PUT',
    '/species/{species_id}/bookmark',
  );

  /// `DELETE /species/{species_id}/bookmark`.
  static const ApiOperation unbookmark = ApiOperation(
    'species.unbookmark',
    'DELETE',
    '/species/{species_id}/bookmark',
  );

  /// `GET /species/{species_id}/observations`.
  static const ApiOperation observations = ApiOperation(
    'species.observations',
    'GET',
    '/species/{species_id}/observations',
  );
}
