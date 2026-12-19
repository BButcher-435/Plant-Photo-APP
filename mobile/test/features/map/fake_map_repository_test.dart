import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/map/fake_map_repository.dart';
import 'package:circuif/features/map/domain/map_models.dart';
import 'package:circuif/features/map/domain/map_repository.dart';
import 'package:flutter_test/flutter_test.dart';

const String _wholeTurkey = '20,30,50,45';

void main() {
  late FakeBackend backend;
  late FakeMapRepository repo;

  setUp(() {
    backend = newTestBackend();
    repo = FakeMapRepository(backend);
  });

  Set<String> visibleIds({bool sensitive = false}) => {
    for (final o in backend.observations.values)
      if (!o.deleted &&
          o.speciesId != null &&
          o.status == ObservationStatus.verified &&
          o.visibility == ContentVisibility.public &&
          (backend.users[o.ownerId]?.isActive ?? false) &&
          backend.locationOf(o).visibility != LocationVisibility.hidden &&
          (sensitive || !backend.species[o.speciesId]!.isSensitive))
        o.id,
  };

  test('points are verified public non-sensitive observations only', () async {
    final answer = await repo.observations(
      const MapLayerQuery(bbox: _wholeTurkey, zoom: 6),
    );
    final points = (answer as MapPointsOut).points;
    expect(points.map((p) => p.observationId).toSet(), visibleIds());
    expect(points.any((p) => p.species.cellsOnly), isFalse);
    for (final point in points) {
      expect(point.isArea, point.cell != null);
    }
    final crocus = backend.speciesIdsByKey['crocus_ancyrensis'];
    expect(points.any((p) => p.species.id == crocus), isFalse);
  });

  test('the heatmap counts sensitive species too', () async {
    final crocus = backend.speciesIdsByKey['crocus_ancyrensis']!;
    final heatmap = await repo.heatmap(
      MapLayerQuery(bbox: _wholeTurkey, zoom: 5, speciesId: crocus),
    );
    expect(heatmap.resolution, 4);
    expect(heatmap.totalCount, greaterThan(0));
    final all = await repo.heatmap(
      const MapLayerQuery(bbox: _wholeTurkey, zoom: 5),
    );
    expect(all.totalCount, visibleIds(sensitive: true).length);
    expect(
      all.maxCount,
      all.cells.map((c) => c.count).reduce((a, b) => a > b ? a : b),
    );
  });

  test('category and month filters narrow the layers', () async {
    final trees = await repo.observations(
      const MapLayerQuery(bbox: _wholeTurkey, zoom: 6, category: 'tree'),
    );
    expect(
      (trees as MapPointsOut).points.every(
        (p) => p.species.categoryCode == 'tree',
      ),
      isTrue,
    );
    final months = {
      for (final id in visibleIds(sensitive: true))
        backend.observations[id]!.observedAt.toUtc().month,
    };
    final month = months.first;
    final heatmap = await repo.heatmap(
      MapLayerQuery(bbox: _wholeTurkey, zoom: 5, month: month),
    );
    final expected = visibleIds(sensitive: true)
        .where(
          (id) => backend.observations[id]!.observedAt.toUtc().month == month,
        )
        .length;
    expect(heatmap.totalCount, expected);
  });

  test('many points become clusters', () async {
    final small = FakeMapRepository(backend, maxPoints: 2);
    final answer = await small.observations(
      const MapLayerQuery(bbox: _wholeTurkey, zoom: 6),
    );
    expect(answer, isA<MapClustersOut>());
    final clusters = (answer as MapClustersOut).clusters;
    expect(
      clusters.fold<int>(0, (sum, c) => sum + c.count),
      visibleIds().length,
    );
    final close = await small.observations(
      const MapLayerQuery(bbox: _wholeTurkey, zoom: 13),
    );
    expect(close, isA<MapPointsOut>());
  });

  test('an invalid bbox is 422 invalid_bbox', () async {
    await expectLater(
      repo.heatmap(const MapLayerQuery(bbox: '10,10,-170,20', zoom: 5)),
      throwsA(
        isA<ProblemException>().having((e) => e.code, 'code', 'invalid_bbox'),
      ),
    );
  });
}
