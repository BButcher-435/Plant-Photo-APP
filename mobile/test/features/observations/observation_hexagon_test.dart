import 'package:circuif/core/h3/h3_providers.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/features/observations/presentation/map_tiles.dart';
import 'package:circuif/features/observations/presentation/observation_location_view.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:latlong2/latlong.dart';
import 'package:material_ui/material_ui.dart';

import '../../helpers/test_h3_service.dart';

ObservationLocationOut _generalized(
  String cell,
  int resolution, {
  double latitude = 38.6445,
  double longitude = 27.4321,
}) => ObservationLocationOut.fromJson({
  'visibility': 'generalized',
  'latitude': latitude,
  'longitude': longitude,
  'public_altitude_m': null,
  'cell': {'h3': cell, 'resolution': resolution},
});

Future<void> _pump(
  WidgetTester tester,
  ObservationLocationOut location, {
  required bool sensitive,
  bool keepCellResolution = false,
}) async {
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        h3ServiceProvider.overrideWithValue(const TestH3Service()),
        observationMapTilesEnabledProvider.overrideWithValue(false),
      ],
      child: MaterialApp(
        theme: CircuifTheme.light(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(
          body: ObservationLocationView(
            location: location,
            sensitive: sensitive,
            keepCellResolution: keepCellResolution,
          ),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('P6: a generalized location is the H3 hexagon of its cell', (
    tester,
  ) async {
    await _pump(tester, _generalized(spilCell6, 6), sensitive: false);
    final layer = tester.widget<PolygonLayer>(
      find.byKey(const ValueKey('location.cell')),
    );
    expect(layer.polygons.single.points, spilCell6Boundary);
    expect(find.byKey(const ValueKey('location.marker')), findsNothing);
  });

  testWidgets('P6: a sensitive species is coarsened to its resolution-6 '
      'parent and the map is centred on that parent', (tester) async {
    // The response points at the centre of the finer resolution-7 cell.
    await _pump(
      tester,
      _generalized(spilCell7, 7, latitude: 38.6123, longitude: 27.4456),
      sensitive: true,
    );
    final layer = tester.widget<PolygonLayer>(
      find.byKey(const ValueKey('location.cell')),
    );
    expect(layer.polygons.single.points, spilCell6Boundary);
    final map = tester.widget<FlutterMap>(find.byType(FlutterMap));
    expect(map.options.initialCenter, spilCell6Centre);
  });

  testWidgets('a cell that is not coarsened keeps the returned centre', (
    tester,
  ) async {
    await _pump(tester, _generalized(spilCell6, 6), sensitive: true);
    final map = tester.widget<FlutterMap>(find.byType(FlutterMap));
    // The default point of _generalized.
    expect(map.options.initialCenter, const LatLng(38.6445, 27.4321));
  });

  testWidgets('the review region keeps its cell; without a boundary it '
      'falls back to a circle', (tester) async {
    await _pump(
      tester,
      _generalized(spilCell7, 7),
      sensitive: true,
      keepCellResolution: true,
    );
    expect(
      tester.widget(find.byKey(const ValueKey('location.cell'))),
      isA<CircleLayer>(),
    );
  });
}
