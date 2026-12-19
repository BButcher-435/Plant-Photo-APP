import 'package:circuif/app/preferences.dart';
import 'package:circuif/core/permissions/camera_rationale.dart';
import 'package:circuif/core/permissions/permission_rationale.dart';
import 'package:circuif/core/permissions/system_settings.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../helpers/ui_harness.dart';

void main() {
  group('PreferencesCameraRationale', () {
    setUp(() => SharedPreferences.setMockInitialValues({}));

    test('explains once on a platform with a camera prompt', () async {
      final preferences = await SharedPreferences.getInstance();
      final rationale = PreferencesCameraRationale(
        preferences,
        platformPrompts: true,
      );
      expect(rationale.needed, isTrue);

      await rationale.markShown();
      expect(rationale.needed, isFalse);
      expect(preferences.getBool(kCameraRationaleShownKey), isTrue);
      // A new start reads the stored answer.
      expect(
        PreferencesCameraRationale(preferences, platformPrompts: true).needed,
        isFalse,
      );
    });

    test('never explains without a platform prompt or preferences', () async {
      final preferences = await SharedPreferences.getInstance();
      expect(
        PreferencesCameraRationale(preferences, platformPrompts: false).needed,
        isFalse,
      );
      final withoutStore = PreferencesCameraRationale(
        null,
        platformPrompts: true,
      );
      expect(withoutStore.needed, isFalse);
      await withoutStore.markShown();
    });

    test('the provider reads the app preferences', () async {
      final preferences = await SharedPreferences.getInstance();
      final container = ProviderContainer(
        overrides: [sharedPreferencesProvider.overrideWithValue(preferences)],
      );
      addTearDown(container.dispose);
      final rationale = container.read(cameraRationaleProvider);
      expect(rationale, isA<PreferencesCameraRationale>());
      // Host tests run on a desktop platform: no camera prompt there.
      expect(rationale.needed, isFalse);
    });
  });

  test('MemoryCameraRationale forgets the need after the answer', () async {
    final rationale = MemoryCameraRationale(needed: true);
    expect(rationale.needed, isTrue);
    await rationale.markShown();
    expect(rationale.needed, isFalse);
  });

  test('RecordingSettingsOpener counts both settings pages', () async {
    final opener = RecordingSettingsOpener();
    expect(await opener.openAppSettings(), isTrue);
    expect(await opener.openLocationSettings(), isTrue);
    expect(await opener.openAppSettings(), isTrue);
    expect(opener.appSettingsOpened, 2);
    expect(opener.locationSettingsOpened, 1);
  });

  group('showLocationRationale', () {
    Future<Future<bool>> open(WidgetTester tester) async {
      late BuildContext context;
      await tester.pumpWidget(
        localizedTestApp(
          Builder(
            builder: (c) {
              context = c;
              return const Scaffold();
            },
          ),
        ),
      );
      final result = showLocationRationale(context);
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('capture.locationRationale')),
        findsOneWidget,
      );
      expect(find.text('Neden konum?'), findsOneWidget);
      return result;
    }

    testWidgets('"Devam" continues to the system prompt', (tester) async {
      final result = await open(tester);
      await tester.tap(
        find.byKey(const ValueKey('capture.locationRationale.continue')),
      );
      await tester.pumpAndSettle();
      expect(await result, isTrue);
    });

    testWidgets('"Şimdi değil" asks nothing', (tester) async {
      final result = await open(tester);
      await tester.tap(
        find.byKey(const ValueKey('capture.locationRationale.notNow')),
      );
      await tester.pumpAndSettle();
      expect(await result, isFalse);
    });
  });
}
