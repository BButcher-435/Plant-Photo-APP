/// Fake [MapRepository] on the core [FakeBackend] world.
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/h3/h3_service.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_cells.dart';
import 'package:circuif/fake_api/fake_records.dart';
import 'package:circuif/features/map/data/map_operations.dart';
import 'package:circuif/features/map/domain/map_models.dart';
import 'package:circuif/features/map/domain/map_repository.dart';
import 'package:circuif/features/map/domain/map_viewport.dart';
import 'package:latlong2/latlong.dart';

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
/// `discoverable` and `recent` use the centre of the `near` cell from
/// [h3] (25 km for recent, 60 km for discoverable). Recent has no 30-day
/// window because the fake world's dates are fixed.
///
/// The fake cells are the square-grid ids of `fake_cells.dart`, not real H3.
/// The map endpoints are public reads, so no token is checked.
final class FakeMapRepository implements MapRepository {
  /// Creates the repository.
  FakeMapRepository(
    this._backend, {
    this.maxPoints = 500,
    this._h3 = const UnavailableH3Service(),
  });

  final FakeBackend _backend;
  final H3Service _h3;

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

  /// Visible observations in [box] (anywhere when `null`) with their
  /// public location and species.
  Iterable<(FakeObservation, ObservationLocationOut, FakeSpecies)> _visible(
    MapLayerQuery query,
    MapBbox? box,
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
          !(box?.contains(location.latitude!, location.longitude!) ?? true)) {
        continue;
      }
      yield (o, location, species);
    }
  }

  /// Verified public observations of non-sensitive species whose public
  /// location is within [radiusKm] of the centre of [near].
  List<(FakeObservation, ObservationLocationOut, FakeSpecies)> _around(
    NearCell near,
    double radiusKm,
  ) {
    final centre = _h3.cellToCenter(near.value);
    if (centre == null) {
      throw const ProblemException(status: 422, code: 'invalid_cell');
    }
    const distance = Distance();
    return [
      for (final entry in _visible(
        const MapLayerQuery(bbox: '', zoom: 0),
        null,
      ))
        if (!entry.$3.isSensitive &&
            distance.as(
                  LengthUnit.Kilometer,
                  centre,
                  LatLng(entry.$2.latitude!, entry.$2.longitude!),
                ) <=
                radiusKm)
          entry,
    ];
  }

  @override
  Future<DiscoverableOut> discoverable(NearCell near, {int limit = 20}) async {
    await _backend.call(MapOperations.discoverable.id);
    final counts = <String, int>{};
    final species = <String, FakeSpecies>{};
    for (final (_, _, sp) in _around(near, 60)) {
      counts.update(sp.id, (c) => c + 1, ifAbsent: () => 1);
      species[sp.id] = sp;
    }
    final ids = counts.keys.toList()
      ..sort((a, b) => counts[b]!.compareTo(counts[a]!));
    return DiscoverableOut.fromJson(
      DiscoverableOut(
        month: _backend.clock.now().toUtc().month,
        items: [
          for (final id in ids.take(limit))
            DiscoverableSpeciesOut(
              species: species[id]!.toBrief(),
              score: counts[id]!.toDouble(),
              nearbyObservations: counts[id]!,
              inHabitat: true,
            ),
        ],
      ).toJson(),
    );
  }

  @override
  Future<RecentObservationsOut> recent(NearCell near, {int limit = 20}) async {
    await _backend.call(MapOperations.recent.id);
    final items = _around(near, 25)
      ..sort(
        (a, b) => (b.$1.verifiedAt ?? b.$1.observedAt).compareTo(
          a.$1.verifiedAt ?? a.$1.observedAt,
        ),
      );
    return RecentObservationsOut.fromJson(
      RecentObservationsOut(
        items: [
          for (final (o, location, sp) in items.take(limit))
            RecentObservationOut(
              observationId: o.id,
              user: _publicUser(o.ownerId),
              species: sp.toBrief(),
              categoryCode: sp.summary.categoryCode,
              observedAt: o.observedAt,
              verifiedAt: o.verifiedAt,
              location: location,
              media: ObservationMediaOut(
                thumbUrl: o.imageUrl,
                displayUrl: o.imageUrl,
              ),
            ),
        ],
      ).toJson(),
    );
  }

  PublicUserOut? _publicUser(String userId) {
    final user = _backend.users[userId];
    return user != null &&
            user.isActive &&
            user.profileVisibility == ContentVisibility.public
        ? user.toPublic()
        : null;
  }
}
