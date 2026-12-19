// Caustic shader on a real device or desktop (DESIGN_SYSTEM.md 7.1): the
// bundled program loads through the bootstrap loader within its timeout and
// animated frames render without errors.
//
// Run: `flutter test integration_test/caustics_test.dart -d <device>`
// (on Linux under `xvfb-run -a`).

import 'package:circuif/design_system/design_system.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:material_ui/material_ui.dart';

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('the caustic shader loads and renders animated frames', (
    tester,
  ) async {
    final program = await tester.runAsync(loadCausticProgram);
    expect(program, isNotNull, reason: 'shader failed to load or warm up');

    for (final mode in [ThemeMode.light, ThemeMode.dark]) {
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            causticRuntimeProvider.overrideWithValue(
              CausticRuntime(program: program, animationAllowed: true),
            ),
          ],
          child: MaterialApp(
            theme: CircuifTheme.light(),
            darkTheme: CircuifTheme.dark(),
            themeMode: mode,
            home: const Scaffold(
              body: CausticBackground(child: Center(child: Text('Circuif'))),
            ),
          ),
        ),
      );
      for (var i = 0; i < 10; i++) {
        await tester.pump(const Duration(milliseconds: 50));
      }
      final light = tester
          .widget<CustomPaint>(find.byKey(const ValueKey('caustic.light')))
          .painter;
      expect(light, isA<CausticShaderPainter>());
      expect(tester.takeException(), isNull);
    }
  });
}
