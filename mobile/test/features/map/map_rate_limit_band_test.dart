import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/time/clock.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/map/fake_map_overrides.dart';
import 'package:circuif/features/map/application/map_controller.dart';
import 'package:circuif/features/map/data/map_operations.dart';
import 'package:circuif/features/map/presentation/map_screen.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

void main() {
  testWidgets('the 429 band counts down every second and disappears at '
      'zero; the layers load again', (tester) async {
    final backend = newTestBackend();
    final clock = backend.clock as FakeClock;
    final container = ProviderContainer(
      overrides: [...coreFakeOverrides(backend), ...mapFakeOverrides(backend)],
    );
    addTearDown(container.dispose);
    backend.failNext(
      MapOperations.heatmap.id,
      const ProblemException(
        status: 429,
        code: 'rate_limited',
        retryAfter: Duration(seconds: 3),
      ),
    );
    tester.view.physicalSize = const Size(1080, 1920);
    tester.view.devicePixelRatio = 2.5;
    addTearDown(tester.view.reset);
    final router = GoRouter(
      initialLocation: AppRoutes.map,
      routes: [
        GoRoute(path: AppRoutes.map, builder: (_, _) => const MapScreen()),
      ],
    );
    addTearDown(router.dispose);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp.router(
          theme: CircuifTheme.light(),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          routerConfig: router,
        ),
      ),
    );
    await tester.pump();
    await tester.pump(MapViewController.debounce);
    await tester.pump();

    final band = find.byKey(const ValueKey('map.rateLimited'));
    expect(band, findsOneWidget);
    expect(
      find.descendant(of: band, matching: find.textContaining('3 saniye')),
      findsOneWidget,
    );
    clock.advance(const Duration(seconds: 1));
    await tester.pump(const Duration(seconds: 1));
    expect(
      find.descendant(of: band, matching: find.textContaining('2 saniye')),
      findsOneWidget,
    );
    clock.advance(const Duration(seconds: 1));
    await tester.pump(const Duration(seconds: 1));
    expect(
      find.descendant(of: band, matching: find.textContaining('1 saniye')),
      findsOneWidget,
    );
    clock.advance(const Duration(seconds: 1));
    await tester.pump(const Duration(seconds: 1));
    await tester.pump();
    expect(band, findsNothing);
    final state = container.read(mapControllerProvider);
    expect(state.rateLimitedUntil, isNull);
    expect(state.heatmap, isNotNull);
  });
}
