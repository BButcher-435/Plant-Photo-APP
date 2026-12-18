/// Design tokens of the Circuif design system (DESIGN_SYSTEM.md 2-5).
///
/// Colour literals live only in this file. Screens read colours through
/// `Theme.of(context).colorScheme` or the [CircuifColors] theme extension
/// (`CircuifColors.of(context)`).
library;

import 'package:material_ui/material_ui.dart';

/// Spec palette (DESIGN_SYSTEM.md 2.1). Exact values, never altered.
abstract final class CircuifPalette {
  /// Light background "Gün ışığı taş beyazı".
  static const Color backgroundLight = Color(0xFFF6F8F5);

  /// Dark background "Derin orman gecesi".
  static const Color backgroundDark = Color(0xFF0B1512);

  /// Brand colour "Zümrüt Orman".
  static const Color emerald = Color(0xFF1B5E43);

  /// "Yosun".
  static const Color moss = Color(0xFF4E8C6F);

  /// "Toprak/Kayaç".
  static const Color earth = Color(0xFF7C6A58);

  /// Caustic cyan light.
  static const Color accentCyan = Color(0xFF38BDF8);

  /// Caustic teal light.
  static const Color accentTeal = Color(0xFF2DD4BF);

  /// Sun amber.
  static const Color accentAmber = Color(0xFFF59E0B);

  /// Iridescent start (light theme).
  static const Color spectralViolet = Color(0xFF8B5CF6);

  /// Iridescent start (dark theme).
  static const Color spectralVioletLight = Color(0xFFA78BFA);

  /// White, for text and icons on photos and filled buttons.
  static const Color white = Color(0xFFFFFFFF);

  /// Black photo scrim base (used with opacity).
  static const Color black = Color(0xFF000000);
}

/// Spacing tokens in logical pixels (DESIGN_SYSTEM.md 4).
abstract final class CircuifSpacing {
  static const double xxs = 2;
  static const double xs = 4;
  static const double sm = 8;
  static const double md = 12;
  static const double lg = 16;
  static const double xl = 20;
  static const double xxl = 24;
  static const double x3l = 32;
  static const double x4l = 40;
  static const double x5l = 48;
  static const double x6l = 64;

  /// Minimum touch target edge.
  static const double minTouchTarget = 48;

  /// Horizontal screen padding for a window of [width] logical pixels.
  static double screenPadding(double width) => width >= 600 ? xxl : lg;
}

/// Corner radii (DESIGN_SYSTEM.md 5).
abstract final class CircuifRadii {
  static const double xs = 6;
  static const double sm = 10;
  static const double md = 14;
  static const double lg = 20;
  static const double xl = 28;
  static const double pill = 999;

  static const BorderRadius xsAll = BorderRadius.all(Radius.circular(xs));
  static const BorderRadius smAll = BorderRadius.all(Radius.circular(sm));
  static const BorderRadius mdAll = BorderRadius.all(Radius.circular(md));
  static const BorderRadius lgAll = BorderRadius.all(Radius.circular(lg));
  static const BorderRadius xlAll = BorderRadius.all(Radius.circular(xl));
  static const BorderRadius pillAll = BorderRadius.all(Radius.circular(pill));
}

/// Semantic colours that `ColorScheme` does not carry (DESIGN_SYSTEM.md
/// 2.2-2.10). Read with [CircuifColors.of].
@immutable
final class CircuifColors extends ThemeExtension<CircuifColors> {
  /// Creates a token set; use [light] or [dark].
  const CircuifColors({
    required this.background,
    required this.textPrimary,
    required this.textSecondary,
    required this.textTertiary,
    required this.emerald,
    required this.moss,
    required this.earth,
    required this.accentCyan,
    required this.accentTeal,
    required this.accentAmber,
    required this.link,
    required this.amberText,
    required this.focus,
    required this.inverseAction,
    required this.spectralStops,
    required this.statusPending,
    required this.statusProcessing,
    required this.statusExpertReview,
    required this.statusVerified,
    required this.statusRejected,
    required this.heatmapFillStops,
    required this.heatmapStrokeStops,
    required this.heatmapAlphaMin,
    required this.heatmapAlphaMax,
    required this.markerRingOuter,
    required this.markerRingInner,
    required this.cellFill,
    required this.cellStroke,
    required this.tileOverlay,
    required this.badgeBronze,
    required this.badgeSilver,
    required this.badgeGold,
    required this.badgePlatinum,
    required this.brandGradient,
  });

  final Color background;
  final Color textPrimary;
  final Color textSecondary;
  final Color textTertiary;
  final Color emerald;
  final Color moss;
  final Color earth;
  final Color accentCyan;
  final Color accentTeal;
  final Color accentAmber;

  /// Links, info text, "processing" status.
  final Color link;

  /// Warning text, "expert review" status.
  final Color amberText;

  /// Focus ring colour.
  final Color focus;

  /// Snackbar action label.
  final Color inverseAction;

  /// Iridescent sweep (endemic and protected species borders).
  final List<Color> spectralStops;

  /// Observation status foregrounds (DESIGN_SYSTEM.md 2.5).
  final Color statusPending;
  final Color statusProcessing;
  final Color statusExpertReview;
  final Color statusVerified;
  final Color statusRejected;

  /// Heatmap fill stops at t = 0, 0.5, 1 (DESIGN_SYSTEM.md 2.8).
  final List<Color> heatmapFillStops;

  /// Heatmap stroke stops at t = 0, 0.5, 1.
  final List<Color> heatmapStrokeStops;
  final double heatmapAlphaMin;
  final double heatmapAlphaMax;

  /// Map point marker rings (DESIGN_SYSTEM.md 2.10).
  final Color markerRingOuter;
  final Color markerRingInner;

  /// Generalised cell hexagon fill (with its opacity applied).
  final Color cellFill;

  /// Generalised cell hexagon stroke (with its opacity applied).
  final Color cellStroke;

  /// Overlay drawn over map tiles (transparent in light mode).
  final Color tileOverlay;

  /// Badge tier rings (DESIGN_SYSTEM.md 2.7).
  final Color badgeBronze;
  final Color badgeSilver;
  final Color badgeGold;
  final Color badgePlatinum;

  /// Static brand gradient (replaces the caustic shader).
  final List<Color> brandGradient;

  /// Light theme tokens.
  static const CircuifColors light = CircuifColors(
    background: CircuifPalette.backgroundLight,
    textPrimary: Color(0xFF10201A),
    textSecondary: Color(0xFF43564D),
    textTertiary: Color(0xFF55675E),
    emerald: CircuifPalette.emerald,
    moss: CircuifPalette.moss,
    earth: CircuifPalette.earth,
    accentCyan: CircuifPalette.accentCyan,
    accentTeal: CircuifPalette.accentTeal,
    accentAmber: CircuifPalette.accentAmber,
    link: Color(0xFF095E79),
    amberText: Color(0xFF7A4900),
    focus: Color(0xFF095E79),
    inverseAction: CircuifPalette.accentCyan,
    spectralStops: [
      Color(0xFF8B5CF6),
      Color(0xFF38BDF8),
      Color(0xFF2DD4BF),
      Color(0xFFA78BFA),
      Color(0xFF8B5CF6),
    ],
    statusPending: Color(0xFF4F6158),
    statusProcessing: Color(0xFF095E79),
    statusExpertReview: Color(0xFF7A4900),
    statusVerified: Color(0xFF1B5E43),
    statusRejected: Color(0xFF6B5A49),
    heatmapFillStops: [Color(0xFF1B5E43), Color(0xFF2DD4BF), Color(0xFFF59E0B)],
    heatmapStrokeStops: [
      Color(0xFF0F3D2B),
      Color(0xFF0F766E),
      Color(0xFFB45309),
    ],
    heatmapAlphaMin: 0.28,
    heatmapAlphaMax: 0.85,
    markerRingOuter: Color(0xFFFFFFFF),
    markerRingInner: Color(0xFF1B5E43),
    cellFill: Color(0x291B5E43),
    cellStroke: Color(0xE61B5E43),
    tileOverlay: Color(0x00000000),
    badgeBronze: Color(0xFF9A5B2A),
    badgeSilver: Color(0xFF6F7E88),
    badgeGold: Color(0xFFA87A00),
    badgePlatinum: Color(0xFF3F7F7A),
    brandGradient: [Color(0xFFF6F8F5), Color(0xFFDCEBE3), Color(0xFFD6F1FC)],
  );

  /// Dark theme tokens.
  static const CircuifColors dark = CircuifColors(
    background: CircuifPalette.backgroundDark,
    textPrimary: Color(0xFFE6F0EA),
    textSecondary: Color(0xFFA6BAB0),
    textTertiary: Color(0xFF8FA398),
    emerald: CircuifPalette.emerald,
    moss: CircuifPalette.moss,
    earth: CircuifPalette.earth,
    accentCyan: CircuifPalette.accentCyan,
    accentTeal: CircuifPalette.accentTeal,
    accentAmber: CircuifPalette.accentAmber,
    link: Color(0xFF38BDF8),
    amberText: Color(0xFFF59E0B),
    focus: Color(0xFF38BDF8),
    inverseAction: Color(0xFF095E79),
    spectralStops: [
      Color(0xFFA78BFA),
      Color(0xFF38BDF8),
      Color(0xFF2DD4BF),
      Color(0xFFC4B5FD),
      Color(0xFFA78BFA),
    ],
    statusPending: Color(0xFFA6BAB0),
    statusProcessing: Color(0xFF38BDF8),
    statusExpertReview: Color(0xFFF59E0B),
    statusVerified: Color(0xFF6FCF9F),
    statusRejected: Color(0xFFC7B39E),
    heatmapFillStops: [Color(0xFF3FAF83), Color(0xFF2DD4BF), Color(0xFFF59E0B)],
    heatmapStrokeStops: [
      Color(0xFF7AD9B0),
      Color(0xFF99F6E4),
      Color(0xFFFCD34D),
    ],
    heatmapAlphaMin: 0.35,
    heatmapAlphaMax: 0.90,
    markerRingOuter: Color(0xFF0B1512),
    markerRingInner: Color(0xFF6FCF9F),
    cellFill: Color(0x2E6FCF9F),
    cellStroke: Color(0xE66FCF9F),
    tileOverlay: Color(0x400B1512),
    badgeBronze: Color(0xFFD39A6A),
    badgeSilver: Color(0xFFC5D0D8),
    badgeGold: Color(0xFFF2C14E),
    badgePlatinum: Color(0xFFA7E0DA),
    brandGradient: [Color(0xFF0B1512), Color(0xFF13221C), Color(0xFF0E2A33)],
  );

  /// The tokens of the current theme (falls back to [light]).
  static CircuifColors of(BuildContext context) =>
      Theme.of(context).extension<CircuifColors>() ?? light;

  /// Accent colour of a species category code (DESIGN_SYSTEM.md 2.9).
  Color categoryAccent(String? code) {
    final isDark = background.computeLuminance() < 0.5;
    switch (code) {
      case 'plant':
        return isDark ? const Color(0xFF8CC4A8) : const Color(0xFF3A6E55);
      case 'flower':
        return isDark ? const Color(0xFFA78BFA) : const Color(0xFF8B5CF6);
      case 'tree':
        return isDark ? const Color(0xFF6FCF9F) : const Color(0xFF1B5E43);
      case 'animal':
        return isDark ? const Color(0xFFF59E0B) : const Color(0xFF7A4900);
      case 'insect':
        return isDark ? const Color(0xFF38BDF8) : const Color(0xFF095E79);
      case 'rock':
        return isDark ? const Color(0xFFC7B39E) : const Color(0xFF6B5A49);
      default:
        return isDark ? const Color(0xFFA6BAB0) : const Color(0xFF43564D);
    }
  }

  /// Placeholder gradient (top to bottom) of a category code.
  static List<Color> categoryPlaceholder(String? code) {
    switch (code) {
      case 'plant':
        return const [Color(0xFFCDE9DA), Color(0xFF4E8C6F)];
      case 'flower':
        return const [Color(0xFFEDE9FE), Color(0xFF8B5CF6)];
      case 'tree':
        return const [Color(0xFFCDE9DA), Color(0xFF1B5E43)];
      case 'animal':
        return const [Color(0xFFFDE7C2), Color(0xFFB45309)];
      case 'insect':
        return const [Color(0xFFD6F1FC), Color(0xFF0B6B8A)];
      case 'rock':
        return const [Color(0xFFEFE6DC), Color(0xFF7C6A58)];
      default:
        return const [Color(0xFFDFE6E2), Color(0xFF43564D)];
    }
  }

  /// Icon of a species category code (DESIGN_SYSTEM.md 2.9).
  static IconData categoryIcon(String? code) {
    switch (code) {
      case 'plant':
        return Icons.eco_rounded;
      case 'flower':
        return Icons.local_florist_rounded;
      case 'tree':
        return Icons.park_rounded;
      case 'animal':
        return Icons.pets_rounded;
      case 'insect':
        return Icons.bug_report_rounded;
      case 'rock':
        return Icons.terrain_rounded;
      case 'mountain':
        return Icons.landscape_rounded;
      default:
        return Icons.category_rounded;
    }
  }

  /// Heatmap colour for intensity [t] in 0..1, opacity included
  /// (DESIGN_SYSTEM.md 2.8).
  Color heatmapFill(double t) {
    final clamped = t.clamp(0.0, 1.0);
    final base = clamped <= 0.5
        ? Color.lerp(heatmapFillStops[0], heatmapFillStops[1], clamped * 2)!
        : Color.lerp(
            heatmapFillStops[1],
            heatmapFillStops[2],
            (clamped - 0.5) * 2,
          )!;
    final alpha =
        heatmapAlphaMin + (heatmapAlphaMax - heatmapAlphaMin) * clamped;
    return base.withValues(alpha: alpha);
  }

  @override
  CircuifColors copyWith() => this;

  @override
  CircuifColors lerp(covariant CircuifColors? other, double t) {
    if (other == null) {
      return this;
    }
    return t < 0.5 ? this : other;
  }
}
