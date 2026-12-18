/// [MapRepository] over HTTP.
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/features/map/data/map_operations.dart';
import 'package:circuif/features/map/domain/map_models.dart';
import 'package:circuif/features/map/domain/map_repository.dart';

/// Calls `/map/heatmap` and `/map/observations`. Never sends `near`,
/// `resolution` or any device position.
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
}
