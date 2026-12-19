import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/media/fixture_file.dart';
import 'package:circuif/core/media/gallery_picker.dart';
import 'package:circuif/features/observations/presentation/observation_detail_screen.dart';
import 'package:circuif/features/upload/presentation/capture_screen.dart';
import 'package:circuif/features/upload/presentation/location_picker_screen.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import 'capture_test_helpers.dart';

List<RouteBase> _routes() => [
  GoRoute(
    path: AppRoutes.capture,
    builder: (context, state) => const CaptureScreen(),
  ),
  GoRoute(
    path: AppRoutes.captureLocation,
    builder: (context, state) => const LocationPickerScreen(initialZoom: 13),
  ),
  GoRoute(
    path: AppRoutes.observationDetailPattern,
    builder: (context, state) => ObservationDetailScreen(
      observationId: state.pathParameters['observationId']!,
    ),
  ),
];

void main() {
  late CaptureHarness h;

  setUp(() async {
    h = await CaptureHarness.create();
  });

  tearDown(() => h.container.dispose());

  Future<void> settle(WidgetTester tester) async {
    for (var i = 0; i < 20; i++) {
      await tester.runAsync(
        () => Future<void>.delayed(const Duration(milliseconds: 30)),
      );
      await tester.pump(const Duration(milliseconds: 50));
    }
  }

  testWidgets('S07-1/S07-8: shutter, submit, then S09 and the done '
      'snackbar', (tester) async {
    await tester.pumpWidget(
      h.app(_routes(), initialLocation: AppRoutes.capture),
    );
    await settle(tester);
    expect(find.byKey(const ValueKey('capture.camera')), findsOneWidget);

    await tester.tap(find.byKey(const ValueKey('capture.shutter')));
    await settle(tester);

    expect(find.byKey(const ValueKey('capture.review')), findsOneWidget);
    expect(find.text('Konum alındı (±12 m)'), findsOneWidget);

    await tester.tap(find.byKey(const ValueKey('capture.submit')));
    await settle(tester);
    await tester.pump(const Duration(milliseconds: 400));

    expect(h.log.calls, ['intent', 'storage', 'submit']);
    expect(find.byKey(const ValueKey('obsDetail.screen')), findsOneWidget);
    expect(find.byKey(const ValueKey('capture.done')), findsOneWidget);
    expect(find.byKey(const ValueKey('obsDetail.timeline')), findsOneWidget);
  });

  testWidgets('S07-4: a gallery photo without GPS needs the picker', (
    tester,
  ) async {
    (h.container.read(galleryPickerProvider) as FakeGalleryPicker).asset =
        FixtureFiles.withoutGps;
    await tester.pumpWidget(
      h.app(_routes(), initialLocation: AppRoutes.capture),
    );
    await settle(tester);

    await tester.tap(find.byKey(const ValueKey('capture.gallery')));
    await settle(tester);

    expect(find.text('Konum seçilmedi'), findsOneWidget);
    final submit = tester.widget<FilledButton>(
      find.descendant(
        of: find.byKey(const ValueKey('capture.submit')),
        matching: find.byType(FilledButton),
      ),
    );
    expect(submit.onPressed, isNull);

    await tester.tap(find.byKey(const ValueKey('capture.pickLocation')));
    await settle(tester);
    expect(find.byKey(const ValueKey('locationPicker.screen')), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('locationPicker.confirm')));
    await settle(tester);

    expect(find.text('Haritadan seçtiğin konum kullanılacak'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('capture.submit')));
    await settle(tester);
    expect(h.log.submitBodies.single['location_source'], 'manual');
  });

  testWidgets('a denied location explains it and offers the picker', (
    tester,
  ) async {
    h.location.failure = LocationFailure.denied;
    await tester.pumpWidget(
      h.app(_routes(), initialLocation: AppRoutes.capture),
    );
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('capture.shutter')));
    await settle(tester);
    expect(
      find.text('Konum izni verilmedi. Konumu haritadan seçebilirsin.'),
      findsOneWidget,
    );
    expect(find.byKey(const ValueKey('capture.pickLocation')), findsOneWidget);
  });

  testWidgets('P11: before the first permission prompt "Neden konum?" '
      'explains it; "Devam" asks the device', (tester) async {
    h.location.permissionPromptPending = true;
    await tester.pumpWidget(
      h.app(_routes(), initialLocation: AppRoutes.capture),
    );
    await settle(tester);
    // Opening the tab asks nothing while the permission is not granted.
    expect(h.location.calls, 0);

    await tester.tap(find.byKey(const ValueKey('capture.shutter')));
    await settle(tester);
    expect(
      find.byKey(const ValueKey('capture.locationRationale')),
      findsOneWidget,
    );
    expect(find.text('Neden konum?'), findsOneWidget);
    expect(h.location.calls, 0);

    await tester.tap(
      find.byKey(const ValueKey('capture.locationRationale.continue')),
    );
    await settle(tester);
    expect(h.location.calls, 1);
    expect(find.byKey(const ValueKey('capture.review')), findsOneWidget);
    expect(find.text('Konum alındı (±12 m)'), findsOneWidget);
  });

  testWidgets('P11: "Şimdi değil" skips the prompt and offers the map '
      'picker', (tester) async {
    h.location.permissionPromptPending = true;
    await tester.pumpWidget(
      h.app(_routes(), initialLocation: AppRoutes.capture),
    );
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('capture.shutter')));
    await settle(tester);
    await tester.tap(
      find.byKey(const ValueKey('capture.locationRationale.notNow')),
    );
    await settle(tester);
    expect(h.location.calls, 0);
    expect(find.byKey(const ValueKey('capture.review')), findsOneWidget);
    expect(
      find.text('Konum izni verilmedi. Konumu haritadan seçebilirsin.'),
      findsOneWidget,
    );
    expect(find.byKey(const ValueKey('capture.pickLocation')), findsOneWidget);
  });

  testWidgets('S07-7: a 429 at step 2 shows the countdown and disables '
      'retry', (tester) async {
    await tester.pumpWidget(
      h.app(_routes(), initialLocation: AppRoutes.capture),
    );
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('capture.shutter')));
    await settle(tester);
    h.backend.failNext(
      'media.upload',
      const ProblemException(
        status: 429,
        code: 'rate_limited',
        retryAfter: Duration(seconds: 90),
      ),
    );
    await tester.tap(find.byKey(const ValueKey('capture.submit')));
    await settle(tester);

    expect(find.byKey(const ValueKey('capture.progress')), findsOneWidget);
    // Waits under two minutes are shown in seconds.
    expect(find.textContaining('90 saniye'), findsOneWidget);
    final retry = tester.widget<FilledButton>(
      find.descendant(
        of: find.byKey(const ValueKey('capture.retry')),
        matching: find.byType(FilledButton),
      ),
    );
    expect(retry.onPressed, isNull);
    expect(h.container.read(clockProvider).now(), h.backend.now);
  });
}
