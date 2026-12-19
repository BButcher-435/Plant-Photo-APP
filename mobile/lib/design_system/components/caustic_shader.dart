/// Loading of the caustic fragment program and the app-wide caustic and
/// route-visibility providers (DESIGN_SYSTEM.md 7.1, 10.4).
library;

import 'dart:async';
import 'dart:ui' as ui;

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// Asset key of the caustic shader (declared under `flutter: shaders:`).
const String causticShaderAsset = 'shaders/caustics.frag';

/// Longest wait for the shader during bootstrap; slower or failing loads
/// select the painter renderer for the session.
const Duration causticShaderLoadTimeout = Duration(seconds: 2);

/// Loads a fragment program; tests inject failing or slow loaders.
typedef CausticProgramLoader = Future<ui.FragmentProgram> Function();

Future<ui.FragmentProgram> _loadBundledProgram() =>
    ui.FragmentProgram.fromAsset(causticShaderAsset);

/// Loads the caustic program and draws it once into an 8 x 8 picture so the
/// first visible frame does not compile it (DESIGN_SYSTEM.md 10.4).
///
/// Returns `null` when loading or the warm-up draw fails or takes longer
/// than [timeout]; the backgrounds then use `CausticPainter`. A failure is
/// not shown to the user.
Future<ui.FragmentProgram?> loadCausticProgram({
  CausticProgramLoader loader = _loadBundledProgram,
  Duration timeout = causticShaderLoadTimeout,
}) async {
  try {
    return await _loadAndWarmUp(loader).timeout(timeout);
  } on Object {
    return null;
  }
}

Future<ui.FragmentProgram> _loadAndWarmUp(CausticProgramLoader loader) async {
  final program = await loader();
  final shader = program.fragmentShader();
  try {
    const size = 8.0;
    // Uniform layout of shaders/caustics.frag: size, time, scale,
    // intensity, then three straight RGBA colours.
    final values = <double>[size, size, 12, 3.2, 1, ...List.filled(12, 0.5)];
    for (var i = 0; i < values.length; i++) {
      shader.setFloat(i, values[i]);
    }
    final recorder = ui.PictureRecorder();
    ui.Canvas(recorder).drawRect(
      const ui.Rect.fromLTWH(0, 0, size, size),
      ui.Paint()..shader = shader,
    );
    final picture = recorder.endRecording();
    try {
      final image = await picture.toImage(size.toInt(), size.toInt());
      image.dispose();
    } finally {
      picture.dispose();
    }
  } finally {
    shader.dispose();
  }
  return program;
}

/// How caustic backgrounds render in this app run.
@immutable
final class CausticRuntime {
  /// Creates the runtime settings.
  const CausticRuntime({this.program, this.animationAllowed = false});

  /// The loaded caustic program; `null` selects `CausticPainter`.
  final ui.FragmentProgram? program;

  /// Whether backgrounds may animate at all. `bootstrap()` turns it on; hosts
  /// that do not run bootstrap (widget tests) get still frames, which keeps
  /// `pumpAndSettle` and screenshots deterministic (DESIGN_SYSTEM.md 13).
  final bool animationAllowed;
}

/// The [CausticRuntime] of the app; `bootstrap()` overrides it with the
/// loaded program and animation allowed.
final causticRuntimeProvider = Provider<CausticRuntime>(
  (ref) => const CausticRuntime(),
);

/// The app's [RouteObserver]; the router registers it on the root navigator
/// so ambient animations stop while their route is covered.
final routeObserverProvider = Provider<RouteObserver<ModalRoute<Object?>>>(
  (ref) => RouteObserver<ModalRoute<Object?>>(),
);
