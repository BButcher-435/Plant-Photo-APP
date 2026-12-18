/// Fake [MapRepository] on the core [FakeBackend] world.
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_cells.dart';
import 'package:circuif/fake_api/fake_records.dart';
import 'package:circuif/features/map/data/map_operations.dart';
import 'package:circuif/features/map/domain/map_models.dart';
import 'package:circuif/features/map/domain/map_repository.dart';
import 'package:circuif/features/map/domain/map_viewport.dart';

/// [MapRepository] answering from the fake world with the server's rules
/// (API_NOTES.md 12.3):
///
/// - only verified, public, non-deleted observations of active users with a
///   known species and a non-hidden location count;
/// - the heatmap includes sensitive species, at resolution 4/5/6 by zoom;
/// - points and clusters never include sensitive (endemic, protected or
///   location-sensitive) species; points sit at the public location (the
///   exact point or the cell centre);
/// - `points` mode when `zoom >= 13` or at most [maxPoints] points, else
///   clusters at resolution `clamp(zoom - 3, 2, 9)`.
///
/// The fake cells are the square-grid ids of `fake_cells.dart`, not real H3.
/// The map endpoints are public reads, so no token is checked.
final class FakeMapRepository implements MapRepository {
  /// Creates the repository.
  FakeMapRepository(this._backend, {this.maxPoints = 500});

  final FakeBackend _backend;

  /// Largest number of points answered in `points` mode.
  final int maxPoints;

  @override
  Future<HeatmapOut> heatmap(MapLayerQuery query) async {
    await _backend.call(MapOperations.heatmap.id);
    final box = _bbox(query);
    final resolution = heatmapResolutionForZoom(query.zoom);
    final counts = <String, int>{};
    final centres = <String, FakeCell>{};
    for (final entry in _visible(query, box)) {
      if (query.month != null &&
          entry.$1.observedAt.toUtc().month != query.month) {
        continue;
      }
      final location = entry.$2;
      final cell = fakeCellFor(
        location.latitude!,
        location.longitude!,
        resolution,
      );
      counts.update(cell.cell.h3, (c) => c + 1, ifAbsent: () => 1);
      centres[cell.cell.h3] = cell;
    }
    final cells = [
      for (final id in counts.keys)
        HeatmapCellOut(
          h3: id,
          count: counts[id]!,
          center: CellCenterOut(
            latitude: centres[id]!.centerLatitude,
            longitude: centres[id]!.centerLongitude,
          ),
        ),
    ];
    final maxCount = counts.values.fold(0, (m, c) => c > m ? c : m);
    return HeatmapOut.fromJson(
      HeatmapOut(
        resolution: resolution,
        cells: cells,
        maxCount: maxCount,
      ).toJson(),
    );
  }

  @override
  Future<MapObservationsOut> observations(MapLayerQuery query) async {
    await _backend.call(MapOperations.observations.id);
    final box = _bbox(query);
    final visible =
        _visible(query, box).where((e) => !e.$3.isSensitive).toList()
          ..sort((a, b) => b.$1.observedAt.compareTo(a.$1.observedAt));
    final MapObservationsOut answer;
    if (query.zoom >= 13 || visible.length <= maxPoints) {
      answer = MapPointsOut(
        points: [
          for (final (o, location, species) in visible.take(maxPoints))
            MapPointOut(
              observationId: o.id,
              species: species.toBrief(),
              latitude: location.latitude!,
              longitude: location.longitude!,
              locationVisibility:
                  location.visibility == LocationVisibility.exact
                  ? MapPointVisibility.exact
                  : MapPointVisibility.generalized,
              cell: location.visibility == LocationVisibility.exact
                  ? null
                  : location.cell?.h3,
              observedAt: o.observedAt,
              media: ObservationMediaOut(
                thumbUrl: o.imageUrl,
                displayUrl: o.imageUrl,
              ),
            ),
        ],
      );
    } else {
      final resolution = clusterResolutionForZoom(query.zoom);
      final counts = <String, int>{};
      final centres = <String, FakeCell>{};
      for (final (_, location, _) in visible) {
        final cell = fakeCellFor(
          location.latitude!,
          location.longitude!,
          resolution,
        );
        counts.update(cell.cell.h3, (c) => c + 1, ifAbsent: () => 1);
        centres[cell.cell.h3] = cell;
      }
      answer = MapClustersOut(
        clusters: [
          for (final id in counts.keys)
            MapClusterOut(
              h3: id,
              count: counts[id]!,
              center: CellCenterOut(
                latitude: centres[id]!.centerLatitude,
                longitude: centres[id]!.centerLongitude,
              ),
            ),
        ],
      );
    }
    return MapObservationsOut.fromJson(answer.toJson());
  }

  MapBbox _bbox(MapLayerQuery query) {
    final box = MapBbox.tryParse(query.bbox);
    if (box == null || query.zoom < 0 || query.zoom > 22) {
      throw const ProblemException(status: 422, code: 'invalid_bbox');
    }
    return box;
  }

  /// Visible observations in [box] with their public location and species.
  Iterable<(FakeObservation, ObservationLocationOut, FakeSpecies)> _visible(
    MapLayerQuery query,
    MapBbox box,
  ) sync* {
    for (final o in _backend.observations.values) {
      final speciesId = o.speciesId;
      if (o.deleted ||
          speciesId == null ||
          o.status != ObservationStatus.verified ||
          o.visibility != ContentVisibility.public ||
          !(_backend.users[o.ownerId]?.isActive ?? false)) {
        continue;
      }
      final species = _backend.species[speciesId];
      if (species == null ||
          (query.speciesId != null && species.id != query.speciesId) ||
          (query.category != null &&
              species.summary.categoryCode != query.category)) {
        continue;
      }
      final location = _backend.locationOf(o);
      if (location.visibility == LocationVisibility.hidden ||
          location.latitude == null ||
          location.longitude == null ||
          !box.contains(location.latitude!, location.longitude!)) {
        continue;
      }
      yield (o, location, species);
    }
  }
}
