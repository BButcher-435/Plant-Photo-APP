/// [MapRepository] over HTTP.
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:circuif/features/map/data/map_operations.dart';
import 'package:circuif/features/map/domain/map_models.dart';
import 'package:circuif/features/map/domain/map_repository.dart';

/// Calls `/map/heatmap`, `/map/observations`, `/map/discoverable` and
/// `/map/recent`. Location goes out only as a viewport `bbox` or a
/// resolution-6 `near` cell; never `resolution` or coordinates.
final class HttpMapRepository implements MapRepository {
  /// Creates the repository.
  HttpMapRepository(this._client);

  final ApiClient _client;

  @override
  Future<HeatmapOut> heatmap(MapLayerQuery query) async => HeatmapOut.fromJson(
    await _client.getJson(
      MapOperations.heatmap,
      query: {
        'bbox': query.bbox,
        'zoom': query.zoom,
        'category': query.category,
        'species_id': query.speciesId,
        'month': query.month,
      },
    ),
  );

  @override
  Future<MapObservationsOut> observations(MapLayerQuery query) async =>
      MapObservationsOut.fromJson(
        await _client.getJson(
          MapOperations.observations,
          query: {
            'bbox': query.bbox,
            'zoom': query.zoom,
            'category': query.category,
            'species_id': query.speciesId,
          },
        ),
      );

  @override
  Future<DiscoverableOut> discoverable(NearCell near, {int limit = 20}) async =>
      DiscoverableOut.fromJson(
        await _client.getJson(
          MapOperations.discoverable,
          query: {'near': near.value, 'limit': limit},
        ),
      );

  @override
  Future<RecentObservationsOut> recent(NearCell near, {int limit = 20}) async =>
      RecentObservationsOut.fromJson(
        await _client.getJson(
          MapOperations.recent,
          query: {'near': near.value, 'limit': limit},
        ),
      );
}
