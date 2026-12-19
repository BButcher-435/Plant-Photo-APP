import 'package:circuif/app/routes.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/map/fake_map_overrides.dart';
import 'package:circuif/features/map/application/map_controller.dart';
import 'package:circuif/features/map/presentation/map_screen.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

Widget _app(ProviderContainer container) {
  final router = GoRouter(
    initialLocation: AppRoutes.map,
    routes: [
      GoRoute(path: AppRoutes.map, builder: (_, _) => const MapScreen()),
      GoRoute(
        path: AppRoutes.observationDetailPattern,
        builder: (_, state) => Scaffold(body: Text('stub:${state.uri.path}')),
      ),
    ],
  );
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp.router(
      theme: CircuifTheme.light(),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      routerConfig: router,
    ),
  );
}

/// Pumps the map and lets the first debounced load finish.
Future<void> _pumpMap(WidgetTester tester, ProviderContainer container) async {
  tester.view.physicalSize = const Size(1080, 1920);
  tester.view.devicePixelRatio = 2.5;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(_app(container));
  await tester.pump();
  await tester.pump(MapViewController.debounce);
  await tester.pump();
}

void main() {
  late FakeBackend backend;
  late ProviderContainer container;

  setUp(() {
    backend = newTestBackend();
    container = ProviderContainer(
      overrides: [...coreFakeOverrides(backend), ...mapFakeOverrides(backend)],
    );
  });

  tearDown(() => container.dispose());

  String observationOf(String speciesKey, LocationVisibility applied) {
    final speciesId = backend.speciesIdsByKey[speciesKey];
    return backend.observations.values
        .firstWhere(
          (o) =>
              o.speciesId == speciesId &&
              o.status == ObservationStatus.verified &&
              o.visibility == ContentVisibility.public &&
              backend.locationOf(o).visibility == applied,
        )
        .id;
  }

  testWidgets('shows points, areas and heatmap, never sensitive points', (
    tester,
  ) async {
    await _pumpMap(tester, container);
    expect(find.byKey(const ValueKey('map.screen')), findsOneWidget);
    expect(find.byKey(const ValueKey('map.attribution')), findsOneWidget);
    expect(find.text('© OpenStreetMap katkıcıları'), findsOneWidget);

    final exact = observationOf('pinus_brutia', LocationVisibility.exact);
    expect(find.byKey(ValueKey('map.point.$exact')), findsOneWidget);
    expect(find.byKey(const ValueKey('map.heatmap')), findsOneWidget);
    final heatmap = tester.widget<CircleLayer>(
      find.byKey(const ValueKey('map.heatmap')),
    );
    expect(heatmap.circles, isNotEmpty);

    final state = container.read(mapControllerProvider);
    final crocus = backend.speciesIdsByKey['crocus_ancyrensis'];
    for (final o in backend.observations.values.where(
      (o) => o.speciesId == crocus,
    )) {
      expect(find.byKey(ValueKey('map.point.${o.id}')), findsNothing);
      expect(find.byKey(ValueKey('map.area.${o.id}')), findsNothing);
    }
    expect(state.loaded, isTrue);
    expect(find.byKey(const ValueKey('map.empty')), findsNothing);
  });

  testWidgets('a point opens its card and the detail', (tester) async {
    await _pumpMap(tester, container);
    final exact = observationOf('pinus_brutia', LocationVisibility.exact);
    // Markers may overlap at country zoom; tap the marker's own handler.
    tester
        .widget<GestureDetector>(find.byKey(ValueKey('map.point.$exact')))
        .onTap!();
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('map.pointCard')), findsOneWidget);
    expect(find.text('Kızılçam'), findsWidgets);
    await tester.tap(find.byKey(const ValueKey('map.pointCard.detail')));
    await tester.pumpAndSettle();
    expect(find.text('stub:/observations/$exact'), findsOneWidget);
  });

  testWidgets('list view lists the loaded layers and opens details', (
    tester,
  ) async {
    await _pumpMap(tester, container);
    await tester.tap(find.byKey(const ValueKey('map.listToggle')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('map.list')), findsOneWidget);
    expect(
      find.byKey(const ValueKey('map.list.heatmapSummary')),
      findsOneWidget,
    );
    final exact = observationOf('pinus_brutia', LocationVisibility.exact);
    final row = find.byKey(ValueKey('map.list.point.$exact'));
    await tester.scrollUntilVisible(
      row,
      200,
      scrollable: find
          .descendant(
            of: find.byKey(const ValueKey('map.list')),
            matching: find.byType(Scrollable),
          )
          .first,
    );
    await tester.tap(row);
    await tester.pumpAndSettle();
    expect(find.text('stub:/observations/$exact'), findsOneWidget);
  });

  testWidgets('a sensitive species filter shows the info and no points', (
    tester,
  ) async {
    await _pumpMap(tester, container);
    container
        .read(mapControllerProvider.notifier)
        .showSpecies(
          const MapSpeciesFilter(
            id: 'crocus',
            name: 'Ankara çiğdemi',
            sensitive: true,
          ),
        );
    await tester.pump();
    await tester.pump(MapViewController.debounce);
    await tester.pump();
    expect(find.byKey(const ValueKey('map.sensitiveInfo')), findsOneWidget);
    expect(find.byKey(const ValueKey('map.filter.species')), findsOneWidget);
    expect(
      find.byWidgetPredicate(
        (w) =>
            w.key is ValueKey<String> &&
            (w.key! as ValueKey<String>).value.startsWith('map.point.'),
      ),
      findsNothing,
    );
    final clear = find.byKey(const ValueKey('map.filter.species.clear'));
    await tester.ensureVisible(clear);
    await tester.pump();
    await tester.tap(clear);
    await tester.pump();
    expect(find.byKey(const ValueKey('map.sensitiveInfo')), findsNothing);
    await tester.pump(MapViewController.debounce);
  });

  testWidgets('category chips filter and the legend opens', (tester) async {
    await _pumpMap(tester, container);
    final rock = find.byKey(const ValueKey('map.filter.category.rock'));
    await tester.ensureVisible(rock);
    await tester.pump();
    await tester.tap(rock);
    await tester.pump();
    expect(container.read(mapControllerProvider).category, 'rock');
    await tester.pump(MapViewController.debounce);
    await tester.pump();
    final exact = observationOf('pinus_brutia', LocationVisibility.exact);
    expect(find.byKey(ValueKey('map.point.$exact')), findsNothing);

    await tester.tap(find.byKey(const ValueKey('map.legendButton')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('map.legend')), findsOneWidget);
  });

  testWidgets('the month chip opens the month menu and filters', (
    tester,
  ) async {
    await _pumpMap(tester, container);
    final month = find.byKey(const ValueKey('map.filter.month'));
    await tester.ensureVisible(month);
    await tester.pump();
    await tester.tap(month);
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('map.filter.month.4')));
    await tester.pumpAndSettle();
    expect(container.read(mapControllerProvider).month, 4);
    expect(find.text('Ay: Nisan'), findsOneWidget);

    await tester.tap(month);
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('map.filter.month.0')));
    await tester.pumpAndSettle();
    expect(container.read(mapControllerProvider).month, isNull);
  });

  testWidgets('offline shows the error row with a retry', (tester) async {
    await container.read(speciesCategoriesProvider.future);
    backend.offline = true;
    await _pumpMap(tester, container);
    expect(find.byKey(const ValueKey('map.error')), findsOneWidget);
    backend.offline = false;
    await tester.tap(find.byKey(const ValueKey('map.error.retry')));
    await tester.pump();
    await tester.pump();
    expect(find.byKey(const ValueKey('map.error')), findsNothing);
  });
}
