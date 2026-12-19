/// `CausticBackground` and `CausticOrb` of the "Prism & Caustics" design
/// language (DESIGN_SYSTEM.md 7.1).
library;

import 'dart:ui' as ui;

import 'package:circuif/design_system/components/caustic_painter.dart';
import 'package:circuif/design_system/components/caustic_shader.dart';
import 'package:circuif/design_system/motion_policy.dart';
import 'package:circuif/design_system/tokens.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// Requested motion of a [CausticBackground].
enum CausticMotion {
  /// Animate when allowed (see [causticQuality]).
  auto,

  /// Always one still frame (scrolling screens, illustrations).
  still,
}

/// Rendering tier chosen per background.
enum CausticQuality {
  /// Moving light at 30 fps.
  animated,

  /// One frame at [causticStillTime], no ticker.
  still,
}

/// The tier for a background: animated only when [motion] is
/// [CausticMotion.auto], the app allows animation (bootstrap) and reduced
/// motion (platform flag or the in-app "Hareketi azalt", [MotionPolicy])
/// is off.
CausticQuality causticQuality({
  required CausticMotion motion,
  required bool animationAllowed,
  required bool reducedMotion,
}) => motion == CausticMotion.auto && animationAllowed && !reducedMotion
    ? CausticQuality.animated
    : CausticQuality.still;

/// Whether an animated background's ticker runs: only while the app is in
/// the foreground and its route is the top route.
bool causticTicks({
  required CausticQuality quality,
  required bool appResumed,
  required bool routeVisible,
}) => quality == CausticQuality.animated && appResumed && routeVisible;

/// Minimum time between two animated frames (30 fps).
const Duration causticFrameInterval = Duration(milliseconds: 33);

/// Test and screenshot switches for the [CausticBackground]s below it.
class CausticOverrides extends InheritedWidget {
  /// Creates the overrides.
  const CausticOverrides({
    super.key,
    this.forcePainter = false,
    this.forceStill = false,
    required super.child,
  });

  /// Use `CausticPainter` even when the shader is loaded.
  final bool forcePainter;

  /// Always draw the still frame.
  final bool forceStill;

  /// The nearest overrides, if any.
  static CausticOverrides? maybeOf(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<CausticOverrides>();

  @override
  bool updateShouldNotify(CausticOverrides oldWidget) =>
      oldWidget.forcePainter != forcePainter ||
      oldWidget.forceStill != forceStill;
}

/// Ground layer with caustic light: base fill, ambient light, then the
/// caustics from the shader (or `CausticPainter` when the shader is not
/// available), then [child].
///
/// Animates only on non-scrolling screens with [CausticMotion.auto], at
/// 30 fps; the ticker stops while the app is not resumed and while its route
/// is covered (the app `RouteObserver`). Under reduced motion, in hosts
/// without bootstrap and with [CausticMotion.still] it draws one still
/// frame. The decoration is excluded from semantics.
class CausticBackground extends ConsumerStatefulWidget {
  /// Creates the background.
  const CausticBackground({
    super.key,
    this.child,
    this.motion = CausticMotion.auto,
    this.intensity = 1.0,
  });

  /// Content above the light.
  final Widget? child;

  /// Requested motion.
  final CausticMotion motion;

  /// 0..1, scales the caustic alpha.
  final double intensity;

  @override
  ConsumerState<CausticBackground> createState() => _CausticBackgroundState();
}

class _CausticBackgroundState extends ConsumerState<CausticBackground>
    with SingleTickerProviderStateMixin
    implements RouteAware {
  static final Duration _stillElapsed = Duration(
    microseconds: (causticStillTime / 0.35 * 1e6).round(),
  );

  late final Ticker _ticker;
  late final AppLifecycleListener _lifecycle;
  final ValueNotifier<double> _time = ValueNotifier<double>(causticStillTime);

  bool _appResumed = true;
  bool _routeVisible = true;
  CausticQuality _quality = CausticQuality.still;

  RouteObserver<ModalRoute<Object?>>? _observer;
  ModalRoute<Object?>? _route;

  ui.FragmentProgram? _program;
  ui.FragmentShader? _shader;

  /// Animation time of earlier ticker runs; the light continues from the
  /// still frame and from where it paused.
  late Duration _carried = _stillElapsed;
  Duration _lastElapsed = Duration.zero;
  Duration? _lastFrame;

  @override
  void initState() {
    super.initState();
    _ticker = createTicker(_onTick);
    final state = WidgetsBinding.instance.lifecycleState;
    _appResumed = state == null || state == AppLifecycleState.resumed;
    _lifecycle = AppLifecycleListener(onStateChange: _onLifecycle);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final observer = ref.read(routeObserverProvider);
    final route = ModalRoute.of(context);
    if (observer != _observer || route != _route) {
      _observer?.unsubscribe(this);
      _observer = observer;
      _route = route;
      if (route != null) {
        observer.subscribe(this, route);
      }
    }
  }

  @override
  void dispose() {
    _observer?.unsubscribe(this);
    _lifecycle.dispose();
    _ticker.dispose();
    _shader?.dispose();
    _time.dispose();
    super.dispose();
  }

  void _onLifecycle(AppLifecycleState state) {
    _appResumed = state == AppLifecycleState.resumed;
    _updateTicker();
  }

  @override
  void didPush() => _setRouteVisible(true);

  @override
  void didPopNext() => _setRouteVisible(true);

  @override
  void didPushNext() => _setRouteVisible(false);

  @override
  void didPop() => _setRouteVisible(false);

  void _setRouteVisible(bool visible) {
    _routeVisible = visible;
    _updateTicker();
  }

  void _onTick(Duration elapsed) {
    _lastElapsed = elapsed;
    final last = _lastFrame;
    if (last != null && elapsed - last < causticFrameInterval) {
      return;
    }
    _lastFrame = elapsed;
    _time.value = causticTime(_carried + elapsed);
  }

  void _updateTicker() {
    if (!mounted) {
      return;
    }
    final run = causticTicks(
      quality: _quality,
      appResumed: _appResumed,
      routeVisible: _routeVisible,
    );
    if (run && !_ticker.isActive) {
      _lastFrame = null;
      _ticker.start();
    } else if (!run && _ticker.isActive) {
      _ticker.stop();
      _carried += _lastElapsed;
      _lastElapsed = Duration.zero;
    }
    if (_quality == CausticQuality.still) {
      _carried = _stillElapsed;
      _time.value = causticStillTime;
    }
  }

  void _useProgram(ui.FragmentProgram? program) {
    if (program == _program) {
      return;
    }
    _shader?.dispose();
    _program = program;
    _shader = program?.fragmentShader();
  }

  @override
  Widget build(BuildContext context) {
    final runtime = ref.watch(causticRuntimeProvider);
    final overrides = CausticOverrides.maybeOf(context);
    _quality = causticQuality(
      motion: (overrides?.forceStill ?? false)
          ? CausticMotion.still
          : widget.motion,
      animationAllowed: runtime.animationAllowed,
      reducedMotion: MotionPolicy.of(context).reduced,
    );
    _useProgram((overrides?.forcePainter ?? false) ? null : runtime.program);
    _updateTicker();

    final brightness = Theme.of(context).brightness;
    final palette = CausticPalette.of(brightness);
    final shader = _shader;
    final CustomPainter light = shader != null
        ? CausticShaderPainter(
            shader: shader,
            time: _time,
            palette: palette,
            intensity: widget.intensity,
          )
        : CausticPainter(
            time: _time,
            palette: palette,
            intensity: widget.intensity,
          );
    return Stack(
      fit: StackFit.passthrough,
      children: [
        Positioned.fill(
          child: ExcludeSemantics(
            child: RepaintBoundary(
              child: CustomPaint(
                painter: CausticAmbientPainter(
                  brightness: brightness,
                  background: CircuifColors.of(context).background,
                ),
              ),
            ),
          ),
        ),
        Positioned.fill(
          child: ExcludeSemantics(
            child: RepaintBoundary(
              child: CustomPaint(
                key: const ValueKey('caustic.light'),
                painter: light,
              ),
            ),
          ),
        ),
        ?widget.child,
      ],
    );
  }
}

/// A circular crop of a still [CausticBackground] with [icon] (40 dp,
/// `primary`) in the centre; the illustration of empty and error states.
class CausticOrb extends StatelessWidget {
  /// Creates the orb.
  const CausticOrb({super.key, required this.icon, this.size = 120});

  /// The feature or category icon.
  final IconData icon;

  /// Diameter in logical pixels.
  final double size;

  @override
  Widget build(BuildContext context) {
    return SizedBox.square(
      dimension: size,
      child: ClipOval(
        child: CausticBackground(
          motion: CausticMotion.still,
          child: Center(
            child: Icon(
              icon,
              size: size / 3,
              color: Theme.of(context).colorScheme.primary,
            ),
          ),
        ),
      ),
    );
  }
}
