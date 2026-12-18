/// Taking a photo with the camera.
library;

import 'dart:io';

import 'package:camera/camera.dart';
import 'package:circuif/core/media/fixture_file.dart';
import 'package:flutter/widgets.dart';

/// A camera session: initialise, show the preview, take pictures, dispose.
abstract interface class CameraCapture {
  /// Opens the back camera. Throws [CameraUnavailableException] when no
  /// camera exists or access was denied.
  Future<void> initialize();

  /// Whether [preview] and [takePicture] can be used.
  bool get isReady;

  /// The live preview.
  Widget preview();

  /// Takes a photo and returns its file.
  Future<File> takePicture();

  /// Releases the camera.
  Future<void> dispose();
}

/// The camera could not be opened.
final class CameraUnavailableException implements Exception {
  /// Creates the exception; [permissionDenied] when the user refused.
  const CameraUnavailableException({this.permissionDenied = false});

  /// Whether the user denied camera access.
  final bool permissionDenied;

  @override
  String toString() => 'CameraUnavailableException';
}

/// [CameraCapture] on the `camera` package.
final class DeviceCameraCapture implements CameraCapture {
  CameraController? _controller;

  @override
  bool get isReady => _controller?.value.isInitialized ?? false;

  @override
  Future<void> initialize() async {
    try {
      final cameras = await availableCameras();
      if (cameras.isEmpty) {
        throw const CameraUnavailableException();
      }
      final back = cameras.firstWhere(
        (c) => c.lensDirection == CameraLensDirection.back,
        orElse: () => cameras.first,
      );
      final controller = CameraController(
        back,
        ResolutionPreset.high,
        enableAudio: false,
      );
      await controller.initialize();
      _controller = controller;
    } on CameraException catch (e) {
      throw CameraUnavailableException(
        permissionDenied: e.code.contains('AccessDenied'),
      );
    }
  }

  @override
  Widget preview() {
    final controller = _controller;
    return controller == null
        ? const SizedBox.expand()
        : CameraPreview(controller);
  }

  @override
  Future<File> takePicture() async {
    final controller = _controller;
    if (controller == null || !controller.value.isInitialized) {
      throw const CameraUnavailableException();
    }
    final shot = await controller.takePicture();
    return File(shot.path);
  }

  @override
  Future<void> dispose() async {
    final controller = _controller;
    _controller = null;
    await controller?.dispose();
  }
}

/// Fake-mode [CameraCapture]: a static preview and the fixture photo
/// without GPS.
final class FakeCameraCapture implements CameraCapture {
  bool _ready = false;

  @override
  bool get isReady => _ready;

  @override
  Future<void> initialize() async {
    _ready = true;
  }

  @override
  Widget preview() => const DecoratedBox(
    decoration: BoxDecoration(
      gradient: LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: [Color(0xFF1B5E43), Color(0xFF0E2F22)],
      ),
    ),
    child: SizedBox.expand(),
  );

  @override
  Future<File> takePicture() =>
      copyAssetToTemp(FixtureFiles.withoutGps, 'camera');

  @override
  Future<void> dispose() async {
    _ready = false;
  }
}
