/// The discovery map's data access.
library;

import 'package:circuif/features/map/domain/map_models.dart';

/// Parameters of one layer request. [bbox] is the padded viewport string of
/// `MapBbox.query` (`min_lon,min_lat,max_lon,max_lat`, at most 4 decimals).
final class MapLayerQuery {
  /// Creates a query.
  const MapLayerQuery({
    required this.bbox,
    required this.zoom,
    this.category,
    this.speciesId,
    this.month,
  });

  /// `bbox`.
  final String bbox;

  /// `zoom` (integer web-map zoom 0..22).
  final int zoom;

  /// `category` filter.
  final String? category;

  /// `species_id` filter.
  final String? speciesId;

  /// `month` filter (1-12; heatmap only).
  final int? month;
}

/// `/map/...` operations. Implemented by `HttpMapRepository` and
/// `FakeMapRepository`. Errors are `ApiException`s (422 `invalid_bbox`,
/// 422 `bbox_too_large`, 429 `rate_limited`).
abstract interface class MapRepository {
  /// `GET /map/heatmap?bbox&zoom&category&species_id&month`.
  Future<HeatmapOut> heatmap(MapLayerQuery query);

  /// `GET /map/observations?bbox&zoom&category&species_id` (no month).
  Future<MapObservationsOut> observations(MapLayerQuery query);
}
