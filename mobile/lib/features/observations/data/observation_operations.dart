/// API operations of the observations feature.
library;

import 'package:circuif/core/api/api_operation.dart';

/// `/observations/...` operations.
abstract final class ObservationOperations {
  /// `POST /observations`.
  static const ApiOperation submit = ApiOperation(
    'observations.submit',
    'POST',
    '/observations',
  );

  /// `GET /observations/mine`.
  static const ApiOperation mine = ApiOperation(
    'observations.mine',
    'GET',
    '/observations/mine',
  );

  /// `GET /observations/{observation_id}`.
  static const ApiOperation get = ApiOperation(
    'observations.get',
    'GET',
    '/observations/{observation_id}',
  );

  /// `PATCH /observations/{observation_id}`.
  static const ApiOperation update = ApiOperation(
    'observations.update',
    'PATCH',
    '/observations/{observation_id}',
  );

  /// `DELETE /observations/{observation_id}`.
  static const ApiOperation delete = ApiOperation(
    'observations.delete',
    'DELETE',
    '/observations/{observation_id}',
  );
}
