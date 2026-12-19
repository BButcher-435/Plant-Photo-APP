/// Painters of `CausticBackground` (DESIGN_SYSTEM.md 7.1): the ambient
/// light, the fragment-shader caustics and the `CausticPainter` fallback.
library;

import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:circuif/design_system/tokens.dart';
import 'package:flutter/foundation.dart';
import 'package:material_ui/material_ui.dart';

/// `uTime` of the still frame.
const double causticStillTime = 12;

/// `uTime` for [elapsed] animation time: 0.35 per second, wrapped into
/// [0, 600) so the shader keeps float precision.
double causticTime(Duration elapsed) =>
    (elapsed.inMicroseconds / 1e6 * 0.35) % 600;

/// Shader colours (straight alpha) of one theme.
@immutable
final class CausticPalette {
  /// Creates a palette.
  const CausticPalette({
    required this.colorA,
    required this.colorB,
    required this.colorC,
    this.scale = 3.2,
  });

  /// Palette of [brightness] (DESIGN_SYSTEM.md 7.1 table).
  factory CausticPalette.of(Brightness brightness) =>
      brightness == Brightness.dark ? dark : light;

  /// Light theme palette.
  static final CausticPalette light = CausticPalette(
    colorA: CircuifPalette.accentCyan.withValues(alpha: 0.22),
    colorB: CircuifPalette.accentTeal.withValues(alpha: 0.20),
    colorC: CircuifPalette.accentAmber.withValues(alpha: 0.18),
  );

  /// Dark theme palette.
  static final CausticPalette dark = CausticPalette(
    colorA: CircuifPalette.accentCyan.withValues(alpha: 0.16),
    colorB: CircuifPalette.accentTeal.withValues(alpha: 0.14),
    colorC: CircuifPalette.accentAmber.withValues(alpha: 0.10),
  );

  /// Top colour of the ridges.
  final Color colorA;

  /// Bottom colour of the ridges.
  final Color colorB;

  /// Glint colour.
  final Color colorC;

  /// Pattern cells across the shorter side.
  final double scale;
}

/// Base fill and the two radial ambient lights; painted once and cached in
/// a `RepaintBoundary` by the background.
class CausticAmbientPainter extends CustomPainter {
  /// Creates the painter for [brightness] over [background].
  const CausticAmbientPainter({
    required this.brightness,
    required this.background,
  });

  /// Theme brightness; selects the light positions and colours.
  final Brightness brightness;

  /// Base fill.
  final Color background;

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    canvas.drawRect(rect, Paint()..color = background);
    final w = size.width;
    final h = size.height;
    if (brightness == Brightness.dark) {
      _light(canvas, rect, CircuifPalette.emerald, 0.35, Offset(0.1 * w, h), w);
      _light(
        canvas,
        rect,
        CircuifPalette.accentCyan,
        0.06,
        Offset(0.8 * w, 0),
        0.7 * w,
      );
    } else {
      _light(
        canvas,
        rect,
        CircuifPalette.accentAmber,
        0.10,
        Offset(0.85 * w, 0.05 * h),
        0.9 * w,
      );
      _light(
        canvas,
        rect,
        CircuifPalette.emerald,
        0.06,
        Offset(0.1 * w, h),
        0.8 * w,
      );
    }
  }

  void _light(
    Canvas canvas,
    Rect rect,
    Color color,
    double alpha,
    Offset center,
    double radius,
  ) {
    if (radius <= 0) {
      return;
    }
    canvas.drawRect(
      rect,
      Paint()
        ..shader = ui.Gradient.radial(center, radius, [
          color.withValues(alpha: alpha),
          color.withValues(alpha: 0),
        ]),
    );
  }

  @override
  bool shouldRepaint(CausticAmbientPainter oldDelegate) =>
      oldDelegate.brightness != brightness ||
      oldDelegate.background != background;
}

/// Caustic light drawn by the fragment program (shaders/caustics.frag).
///
/// Repaints when [time] changes; the uniforms are set in [paint] on the one
/// [shader] of the background, with one reused [Paint].
class CausticShaderPainter extends CustomPainter {
  /// Creates the painter.
  CausticShaderPainter({
    required this.shader,
    required this.time,
    required this.palette,
    required this.intensity,
  }) : super(repaint: time);

  /// The background's shader; owned and disposed by the background.
  final ui.FragmentShader shader;

  /// Current `uTime`.
  final ValueListenable<double> time;

  /// Colours of the theme.
  final CausticPalette palette;

  /// 0..1, scales the caustic alpha.
  final double intensity;

  final Paint _paint = Paint();

  @override
  void paint(Canvas canvas, Size size) {
    if (size.isEmpty) {
      return;
    }
    var i = 0;
    void put(double value) => shader.setFloat(i++, value);
    void color(Color c) {
      put(c.r);
      put(c.g);
      put(c.b);
      put(c.a);
    }

    put(size.width);
    put(size.height);
    put(time.value);
    put(palette.scale);
    put(intensity.clamp(0, 1).toDouble());
    color(palette.colorA);
    color(palette.colorB);
    color(palette.colorC);
    _paint.shader = shader;
    canvas.drawRect(Offset.zero & size, _paint);
  }

  @override
  bool shouldRepaint(CausticShaderPainter oldDelegate) =>
      oldDelegate.shader != shader ||
      oldDelegate.time != time ||
      oldDelegate.palette != palette ||
      oldDelegate.intensity != intensity;
}

/// Fallback caustic light used when the shader is unavailable: nine light
/// rings and two glints moving with [time] (DESIGN_SYSTEM.md 7.1).
class CausticPainter extends CustomPainter {
  /// Creates the painter.
  CausticPainter({
    required this.time,
    required this.palette,
    required this.intensity,
  }) : super(repaint: time);

  /// Current `uTime`.
  final ValueListenable<double> time;

  /// Colours of the theme.
  final CausticPalette palette;

  /// 0..1, scales the caustic alpha.
  final double intensity;

  /// Number of light rings.
  static const int ringCount = 9;

  final Paint _stroke = Paint()
    ..style = PaintingStyle.stroke
    ..strokeWidth = 1.5;
  final Paint _fill = Paint();
  final Paint _glint = Paint();

  /// Centre of ring [i] at [t] in a [size] canvas.
  static Offset ringCentre(int i, double t, Size size) => Offset(
    size.width * (0.5 + 0.42 * math.sin(t * 0.11 * (i + 1) + i * 1.7)),
    size.height * (0.5 + 0.42 * math.cos(t * 0.09 * (i + 2) + i * 0.9)),
  );

  @override
  void paint(Canvas canvas, Size size) {
    if (size.isEmpty) {
      return;
    }
    final t = time.value;
    final k = intensity.clamp(0, 1).toDouble();
    final minSide = size.shortestSide;
    for (var i = 0; i < ringCount; i++) {
      final base = i.isEven ? palette.colorA : palette.colorB;
      final colour = base.withValues(alpha: base.a * k);
      final centre = ringCentre(i, t, size);
      final radius = minSide * (0.18 + 0.07 * math.sin(t * 0.2 + i));
      _fill.shader = ui.Gradient.radial(
        centre,
        radius,
        [
          colour.withValues(alpha: 0),
          colour.withValues(alpha: colour.a / 2),
          colour.withValues(alpha: 0),
        ],
        const [0.80, 0.97, 1.0],
      );
      canvas.drawCircle(centre, radius, _fill);
      _stroke.color = colour;
      canvas.drawCircle(centre, radius, _stroke);
    }
    for (final ring in const [2, 5]) {
      final alpha =
          palette.colorC.a * k * (0.5 + 0.5 * math.sin(t * 1.3 + ring));
      _glint.color = palette.colorC.withValues(alpha: alpha);
      canvas.drawCircle(ringCentre(ring, t, size), 3, _glint);
    }
  }

  @override
  bool shouldRepaint(CausticPainter oldDelegate) =>
      oldDelegate.time != time ||
      oldDelegate.palette != palette ||
      oldDelegate.intensity != intensity;
}
