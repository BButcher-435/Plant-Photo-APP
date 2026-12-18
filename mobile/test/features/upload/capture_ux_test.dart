import 'dart:async';
import 'dart:io';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/media/camera_capture.dart';
import 'package:circuif/core/media/image_reencoder.dart';
import 'package:circuif/core/media/media_uploader.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/upload.dart';
import 'package:circuif/core/permissions/camera_rationale.dart';
import 'package:circuif/core/permissions/system_settings.dart';
import 'package:circuif/features/observations/presentation/observation_detail_screen.dart';
import 'package:circuif/features/upload/application/upload_activity.dart';
import 'package:circuif/features/upload/presentation/capture_screen.dart';
import 'package:circuif/features/upload/presentation/upload_tab_icon.dart';
import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import 'capture_test_helpers.dart';

/// A camera whose access is refused while [deny] is set.
final class _GuardedCamera implements CameraCapture {
  _GuardedCamera(this._state);

  final _CameraState _state;
  final FakeCameraCapture _inner = FakeCameraCapture();

  @override
  bool get isReady => _inner.isReady;

  @override
  Future<void> initialize() async {
    _state.initializeCalls++;
    if (_state.deny) {
      throw const CameraUnavailableException(permissionDenied: true);
    }
    await _inner.initialize();
  }

  @override
  Widget preview() => _inner.preview();

  @override
  Future<File> takePicture() => _inner.takePicture();

  @override
  Future<void> dispose() => _inner.dispose();
}

final class _CameraState {
  bool deny = false;
  int initializeCalls = 0;
}

/// Holds the storage POST until [release]; then succeeds or fails.
final class _GatedUploader implements MediaUploader {
  _GatedUploader(this._inner);

  final MediaUploader _inner;
  final Completer<void> _gate = Completer<void>();
  Exception? failure;

  void release() => _gate.complete();

  @override
  Future<UploadResponse> requestUpload(UploadRequest request) =>
      _inner.requestUpload(request);

  @override
  Future<void> sendToStorage(
    PresignedForm form,
    UploadFile file, {
    UploadProgress? onProgress,
    CancelToken? cancelToken,
  }) async {
    onProgress?.call(40, 100);
    await _gate.future;
    final error = failure;
    if (error != null) {
      throw error;
    }
    await _inner.sendToStorage(form, file, onProgress: onProgress);
  }

  @override
  Future<String> upload(
    UploadFile file,
    UploadPurpose purpose, {
    UploadProgress? onProgress,
    CancelToken? cancelToken,
  }) => _inner.upload(file, purpose, onProgress: onProgress);
}

/// The capture screen in its own route (no shell).
List<RouteBase> _plainRoutes() => [
  GoRoute(
    path: AppRoutes.capture,
    builder: (context, state) => const CaptureScreen(),
  ),
];

/// A three-tab shell (feed, map, capture: the indexes of `ShellTab`) with
/// the upload mark on the capture tab, and S09 over it.
List<RouteBase> _shellRoutes() => [
  StatefulShellRoute.indexedStack(
    builder: (context, state, shell) => Scaffold(
      body: shell,
      bottomNavigationBar: Row(
        children: [
          TextButton(
            key: const ValueKey('test.feedTab'),
            onPressed: () => shell.goBranch(0),
            child: const Text('feed'),
          ),
          TextButton(
            key: const ValueKey('test.captureTab'),
            onPressed: () => shell.goBranch(2),
            child: const UploadTabIcon(child: Icon(Icons.add)),
          ),
        ],
      ),
    ),
    branches: [
      StatefulShellBranch(
        routes: [
          GoRoute(
            path: AppRoutes.feed,
            builder: (context, state) =>
                const Scaffold(body: Text('feed stub')),
          ),
        ],
      ),
      StatefulShellBranch(
        routes: [
          GoRoute(
            path: AppRoutes.map,
            builder: (context, state) => const Scaffold(body: Text('map stub')),
          ),
        ],
      ),
      StatefulShellBranch(
        routes: [
          GoRoute(
            path: AppRoutes.capture,
            builder: (context, state) => const CaptureScreen(),
          ),
        ],
      ),
    ],
  ),
  GoRoute(
    path: AppRoutes.observationDetailPattern,
    builder: (context, state) => ObservationDetailScreen(
      observationId: state.pathParameters['observationId']!,
    ),
  ),
];

Future<void> _settle(WidgetTester tester) async {
  for (var i = 0; i < 20; i++) {
    await tester.runAsync(
      () => Future<void>.delayed(const Duration(milliseconds: 30)),
    );
    await tester.pump(const Duration(milliseconds: 50));
  }
}

void main() {
  group('camera permission', () {
    late CaptureHarness h;
    late _CameraState camera;
    late MemoryCameraRationale rationale;
    late RecordingSettingsOpener settings;

    setUp(() async {
      camera = _CameraState();
      rationale = MemoryCameraRationale();
      settings = RecordingSettingsOpener();
      h = await CaptureHarness.create(
        camera: () => _GuardedCamera(camera),
        overrides: [
          cameraRationaleProvider.overrideWithValue(rationale),
          systemSettingsOpenerProvider.overrideWithValue(settings),
        ],
      );
    });

    tearDown(() => h.container.dispose());

    testWidgets('P11: "Neden kamera?" comes before the camera is opened; '
        '"Kamerayı aç" opens it', (tester) async {
      rationale.needed = true;
      await tester.pumpWidget(
        h.app(_plainRoutes(), initialLocation: AppRoutes.capture),
      );
      await _settle(tester);

      expect(
        find.byKey(const ValueKey('capture.cameraRationale')),
        findsOneWidget,
      );
      expect(find.text('Neden kamera?'), findsOneWidget);
      expect(camera.initializeCalls, 0);
      // The gallery stays available.
      expect(find.byKey(const ValueKey('capture.gallery')), findsOneWidget);

      await tester.tap(
        find.byKey(const ValueKey('capture.cameraRationale.continue')),
      );
      await _settle(tester);
      expect(camera.initializeCalls, 1);
      expect(rationale.needed, isFalse);
      expect(
        find.byKey(const ValueKey('capture.cameraRationale')),
        findsNothing,
      );
      final shutter = tester.widget<FilledButton>(
        find.byKey(const ValueKey('capture.shutter')),
      );
      expect(shutter.onPressed, isNotNull);
    });

    testWidgets('a refused camera offers the app settings and a retry', (
      tester,
    ) async {
      camera.deny = true;
      await tester.pumpWidget(
        h.app(_plainRoutes(), initialLocation: AppRoutes.capture),
      );
      await _settle(tester);

      expect(
        find.byKey(const ValueKey('capture.cameraDenied')),
        findsOneWidget,
      );
      expect(find.textContaining('Kamera izni kapalı'), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('capture.cameraSettings')));
      await _settle(tester);
      expect(settings.appSettingsOpened, 1);

      // Granted in the settings: "Tekrar dene" opens the camera.
      camera.deny = false;
      await tester.tap(find.byKey(const ValueKey('capture.cameraRetry')));
      await _settle(tester);
      expect(find.byKey(const ValueKey('capture.cameraDenied')), findsNothing);
      expect(camera.initializeCalls, 2);
    });
    testWidgets('a refusal is not asked again when the permission dialog '
        'closes; coming back from the settings opens the camera', (
      tester,
    ) async {
      camera.deny = true;
      await tester.pumpWidget(
        h.app(_plainRoutes(), initialLocation: AppRoutes.capture),
      );
      await _settle(tester);
      expect(camera.initializeCalls, 1);

      // The system dialog paused the app; the refusal came first, then the
      // app resumes.
      tester.binding
        ..handleAppLifecycleStateChanged(AppLifecycleState.inactive)
        ..handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await _settle(tester);
      expect(camera.initializeCalls, 1);
      expect(
        find.byKey(const ValueKey('capture.cameraDenied')),
        findsOneWidget,
      );

      // "Ayarları aç", granted there, back in the app: the camera opens.
      await tester.tap(find.byKey(const ValueKey('capture.cameraSettings')));
      await _settle(tester);
      camera.deny = false;
      tester.binding
        ..handleAppLifecycleStateChanged(AppLifecycleState.inactive)
        ..handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await _settle(tester);
      expect(camera.initializeCalls, 2);
      expect(find.byKey(const ValueKey('capture.cameraDenied')), findsNothing);
    });
  });

  group('location permission', () {
    late CaptureHarness h;
    late RecordingSettingsOpener settings;

    setUp(() async {
      settings = RecordingSettingsOpener();
      h = await CaptureHarness.create(
        overrides: [systemSettingsOpenerProvider.overrideWithValue(settings)],
      );
    });

    tearDown(() => h.container.dispose());

    testWidgets('refused for good: "Ayarları aç", then the device is asked '
        'again when the app resumes', (tester) async {
      h.location.failure = LocationFailure.deniedForever;
      await tester.pumpWidget(
        h.app(_plainRoutes(), initialLocation: AppRoutes.capture),
      );
      await _settle(tester);
      await tester.tap(find.byKey(const ValueKey('capture.shutter')));
      await _settle(tester);

      expect(find.textContaining('Konum izni kapalı'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('capture.pickLocation')),
        findsOneWidget,
      );
      final callsBefore = h.location.calls;
      await tester.tap(find.byKey(const ValueKey('capture.locationSettings')));
      await _settle(tester);
      expect(settings.appSettingsOpened, 1);
      expect(settings.locationSettingsOpened, 0);

      h.location.failure = null;
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await _settle(tester);
      expect(h.location.calls, callsBefore + 1);
      expect(find.text('Konum alındı (±12 m)'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('capture.locationSettings')),
        findsNothing,
      );
    });

    testWidgets('location service off: "Konum ayarlarını aç"', (tester) async {
      h.location.failure = LocationFailure.serviceDisabled;
      await tester.pumpWidget(
        h.app(_plainRoutes(), initialLocation: AppRoutes.capture),
      );
      await _settle(tester);
      await tester.tap(find.byKey(const ValueKey('capture.shutter')));
      await _settle(tester);

      expect(find.text('Konum ayarlarını aç'), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('capture.locationSettings')));
      await _settle(tester);
      expect(settings.locationSettingsOpened, 1);
      expect(settings.appSettingsOpened, 0);
    });

    testWidgets('a once-refused permission shows no settings button', (
      tester,
    ) async {
      h.location.failure = LocationFailure.denied;
      await tester.pumpWidget(
        h.app(_plainRoutes(), initialLocation: AppRoutes.capture),
      );
      await _settle(tester);
      await tester.tap(find.byKey(const ValueKey('capture.shutter')));
      await _settle(tester);
      expect(
        find.text('Konum izni verilmedi. Konumu haritadan seçebilirsin.'),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('capture.locationSettings')),
        findsNothing,
      );
    });
  });

  group('upload in the background', () {
    late CaptureHarness h;
    late _GatedUploader uploader;

    setUp(() async {
      h = await CaptureHarness.create(
        uploader: (recording) => uploader = _GatedUploader(recording),
      );
    });

    tearDown(() => h.container.dispose());

    Future<void> startUpload(WidgetTester tester) async {
      await tester.pumpWidget(
        h.app(_shellRoutes(), initialLocation: AppRoutes.capture),
      );
      await _settle(tester);
      await tester.tap(find.byKey(const ValueKey('capture.shutter')));
      await _settle(tester);
      await tester.tap(find.byKey(const ValueKey('capture.submit')));
      await _settle(tester);
      expect(find.byKey(const ValueKey('capture.progress')), findsOneWidget);
      expect(
        h.container.read(uploadActivityProvider),
        const UploadActivity(progress: 0.4),
      );
    }

    testWidgets('minimise, the tab shows the progress, the snackbar links '
        'to the observation', (tester) async {
      await startUpload(tester);
      await tester.tap(find.byKey(const ValueKey('capture.minimize')));
      await _settle(tester);
      expect(find.text('feed stub'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('nav.capture.progress')),
        findsOneWidget,
      );
      expect(find.bySemanticsLabel('Gözlem yükleniyor, yüzde 40'), findsOne);

      uploader.release();
      await _settle(tester);
      expect(h.log.calls, ['intent', 'storage', 'submit']);
      expect(find.byKey(const ValueKey('nav.capture.progress')), findsNothing);
      expect(h.container.read(uploadActivityProvider), isNull);
      // Still on the feed: no navigation, a snackbar with a link.
      expect(find.text('feed stub'), findsOneWidget);
      expect(find.byKey(const ValueKey('obsDetail.screen')), findsNothing);
      expect(find.byKey(const ValueKey('upload.doneSnack')), findsOneWidget);

      await tester.tap(find.byKey(const ValueKey('upload.showObservation')));
      await _settle(tester);
      expect(find.byKey(const ValueKey('obsDetail.screen')), findsOneWidget);
    });

    testWidgets('a failure in the background marks the tab and links back '
        'to the capture tab', (tester) async {
      await startUpload(tester);
      await tester.tap(find.byKey(const ValueKey('capture.minimize')));
      await _settle(tester);

      uploader
        ..failure = const NetworkException()
        ..release();
      await _settle(tester);
      expect(find.byKey(const ValueKey('nav.capture.failed')), findsOneWidget);
      expect(find.byKey(const ValueKey('upload.failedSnack')), findsOneWidget);

      await tester.tap(find.byKey(const ValueKey('upload.showCapture')));
      await _settle(tester);
      expect(find.byKey(const ValueKey('capture.error')), findsOneWidget);
      expect(find.byKey(const ValueKey('capture.retry')), findsOneWidget);
    });

    testWidgets('staying on the tab keeps the v1 behaviour (S09 opens)', (
      tester,
    ) async {
      await startUpload(tester);
      uploader.release();
      await _settle(tester);
      expect(find.byKey(const ValueKey('obsDetail.screen')), findsOneWidget);
      expect(find.byKey(const ValueKey('capture.done')), findsOneWidget);
      expect(find.byKey(const ValueKey('upload.doneSnack')), findsNothing);
    });
  });
}
