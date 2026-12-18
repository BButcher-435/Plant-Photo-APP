/// API operations of the discovery map.
library;

import 'package:circuif/core/api/api_operation.dart';

/// `/map/...` operations used by the app. `discoverable` and `recent` take
/// a resolution-6 `near` cell, never coordinates.
abstract final class MapOperations {
  /// `GET /map/heatmap`: H3 density cells of a viewport.
  static const ApiOperation heatmap = ApiOperation(
    'map.heatmap',
    'GET',
    '/map/heatmap',
  );

  /// `GET /map/observations`: points or clusters of a viewport.
  static const ApiOperation observations = ApiOperation(
    'map.observations',
    'GET',
    '/map/observations',
  );

  /// `GET /map/discoverable`: species likely to be found around a cell.
  static const ApiOperation discoverable = ApiOperation(
    'map.discoverable',
    'GET',
    '/map/discoverable',
  );

  /// `GET /map/recent`: recently verified observations around a cell.
  static const ApiOperation recent = ApiOperation(
    'map.recent',
    'GET',
    '/map/recent',
  );
}
