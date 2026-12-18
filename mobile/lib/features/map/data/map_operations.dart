/// API operations of the discovery map.
library;

import 'package:circuif/core/api/api_operation.dart';

/// `/map/...` operations used by the app. `GET /map/discoverable` and
/// `GET /map/recent` need a device cell (`near`) and are not used.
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
}
