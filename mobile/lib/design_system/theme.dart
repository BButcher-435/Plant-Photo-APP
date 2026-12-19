/// `ThemeData` builders for the light and dark Circuif themes
/// (DESIGN_SYSTEM.md 2, 3 and 12).
library;

import 'package:circuif/design_system/tokens.dart';
import 'package:material_ui/material_ui.dart';

/// Font family bundled in `assets/fonts/` (SIL OFL 1.1).
const String kCircuifFontFamily = 'Inter';

/// Fallback families when Inter cannot be used.
const List<String> kCircuifFontFallback = ['Roboto', 'Noto Sans'];

/// Builds the Circuif themes.
abstract final class CircuifTheme {
  /// The light theme.
  static ThemeData light() => _build(
    brightness: Brightness.light,
    colors: CircuifColors.light,
    scheme: const ColorScheme(
      brightness: Brightness.light,
      primary: Color(0xFF1B5E43),
      onPrimary: Color(0xFFFFFFFF),
      primaryContainer: Color(0xFFCDE9DA),
      onPrimaryContainer: Color(0xFF0B3324),
      secondary: Color(0xFF3A6E55),
      onSecondary: Color(0xFFFFFFFF),
      secondaryContainer: Color(0xFFDCEBE3),
      onSecondaryContainer: Color(0xFF10201A),
      tertiary: Color(0xFF6B5A49),
      onTertiary: Color(0xFFFFFFFF),
      tertiaryContainer: Color(0xFFEFE6DC),
      onTertiaryContainer: Color(0xFF2E241A),
      error: Color(0xFFB3261E),
      onError: Color(0xFFFFFFFF),
      errorContainer: Color(0xFFF9DEDC),
      onErrorContainer: Color(0xFF8C1D18),
      surface: Color(0xFFFFFFFF),
      onSurface: Color(0xFF10201A),
      onSurfaceVariant: Color(0xFF43564D),
      surfaceContainerLowest: Color(0xFFFFFFFF),
      surfaceContainerLow: Color(0xFFFBFCFA),
      surfaceContainer: Color(0xFFEEF2EF),
      surfaceContainerHigh: Color(0xFFE7EDE9),
      surfaceContainerHighest: Color(0xFFDFE6E2),
      outline: Color(0xFF7A8C83),
      outlineVariant: Color(0xFFD3DCD6),
      inverseSurface: Color(0xFF10201A),
      onInverseSurface: Color(0xFFE6F0EA),
      inversePrimary: Color(0xFF6FCF9F),
      shadow: Color(0xFF000000),
      scrim: Color(0xFF000000),
      surfaceTint: Color(0x00000000),
    ),
  );

  /// The dark theme.
  static ThemeData dark() => _build(
    brightness: Brightness.dark,
    colors: CircuifColors.dark,
    scheme: const ColorScheme(
      brightness: Brightness.dark,
      primary: Color(0xFF6FCF9F),
      onPrimary: Color(0xFF05281B),
      primaryContainer: Color(0xFF174A36),
      onPrimaryContainer: Color(0xFFCDE9DA),
      secondary: Color(0xFF8CC4A8),
      onSecondary: Color(0xFF05281B),
      secondaryContainer: Color(0xFF24382F),
      onSecondaryContainer: Color(0xFFE6F0EA),
      tertiary: Color(0xFFC7B39E),
      onTertiary: Color(0xFF2E241A),
      tertiaryContainer: Color(0xFF3A2F24),
      onTertiaryContainer: Color(0xFFEFE6DC),
      error: Color(0xFFF2B8B5),
      onError: Color(0xFF601410),
      errorContainer: Color(0xFF8C1D18),
      onErrorContainer: Color(0xFFF9DEDC),
      surface: Color(0xFF13221C),
      onSurface: Color(0xFFE6F0EA),
      onSurfaceVariant: Color(0xFFA6BAB0),
      surfaceContainerLowest: Color(0xFF0B1512),
      surfaceContainerLow: Color(0xFF0F1B17),
      surfaceContainer: Color(0xFF13221C),
      surfaceContainerHigh: Color(0xFF1B2D26),
      surfaceContainerHighest: Color(0xFF233830),
      outline: Color(0xFF6E8379),
      outlineVariant: Color(0xFF24362F),
      inverseSurface: Color(0xFFE6F0EA),
      onInverseSurface: Color(0xFF10201A),
      inversePrimary: Color(0xFF1B5E43),
      shadow: Color(0xFF000000),
      scrim: Color(0xFF000000),
      surfaceTint: Color(0x00000000),
    ),
  );

  /// The type scale of DESIGN_SYSTEM.md 3.2 in [color].
  static TextTheme textTheme(Color color) {
    TextStyle style(
      double size,
      double lineHeight,
      FontWeight weight,
      double spacing,
    ) => TextStyle(
      fontFamily: kCircuifFontFamily,
      fontFamilyFallback: kCircuifFontFallback,
      fontSize: size,
      height: lineHeight / size,
      fontWeight: weight,
      letterSpacing: spacing,
      color: color,
    );
    return TextTheme(
      displaySmall: style(34, 40, FontWeight.w700, -0.6),
      headlineMedium: style(28, 34, FontWeight.w700, -0.4),
      headlineSmall: style(24, 30, FontWeight.w600, -0.2),
      titleLarge: style(20, 26, FontWeight.w600, -0.1),
      titleMedium: style(17, 24, FontWeight.w600, 0),
      titleSmall: style(15, 20, FontWeight.w600, 0),
      bodyLarge: style(16, 24, FontWeight.w400, 0),
      bodyMedium: style(15, 22, FontWeight.w400, 0),
      bodySmall: style(13, 18, FontWeight.w400, 0.1),
      labelLarge: style(15, 20, FontWeight.w600, 0.1),
      labelMedium: style(13, 16, FontWeight.w600, 0.2),
      labelSmall: style(12, 16, FontWeight.w600, 0.3),
    );
  }

  static ThemeData _build({
    required Brightness brightness,
    required CircuifColors colors,
    required ColorScheme scheme,
  }) {
    final text = textTheme(colors.textPrimary);
    const pill = StadiumBorder();
    const buttonSize = Size(64, CircuifSpacing.minTouchTarget);
    const buttonPadding = EdgeInsets.symmetric(horizontal: CircuifSpacing.xl);
    return ThemeData(
      useMaterial3: true,
      brightness: brightness,
      colorScheme: scheme,
      scaffoldBackgroundColor: colors.background,
      canvasColor: colors.background,
      fontFamily: kCircuifFontFamily,
      fontFamilyFallback: kCircuifFontFallback,
      textTheme: text,
      extensions: [colors],
      appBarTheme: AppBarThemeData(
        backgroundColor: colors.background,
        foregroundColor: colors.textPrimary,
        elevation: 0,
        scrolledUnderElevation: 0,
        centerTitle: false,
        titleTextStyle: text.titleLarge,
      ),
      cardTheme: CardThemeData(
        color: scheme.surface,
        elevation: 0,
        margin: EdgeInsets.zero,
        shape: RoundedRectangleBorder(
          borderRadius: CircuifRadii.lgAll,
          side: BorderSide(color: scheme.outlineVariant),
        ),
        clipBehavior: Clip.antiAlias,
      ),
      inputDecorationTheme: InputDecorationThemeData(
        filled: true,
        fillColor: scheme.surfaceContainer,
        contentPadding: const EdgeInsets.symmetric(
          horizontal: CircuifSpacing.lg,
          vertical: CircuifSpacing.md,
        ),
        border: OutlineInputBorder(
          borderRadius: CircuifRadii.mdAll,
          borderSide: BorderSide(color: scheme.outline),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: CircuifRadii.mdAll,
          borderSide: BorderSide(color: scheme.outline),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: CircuifRadii.mdAll,
          borderSide: BorderSide(color: colors.focus, width: 2),
        ),
        errorBorder: OutlineInputBorder(
          borderRadius: CircuifRadii.mdAll,
          borderSide: BorderSide(color: scheme.error),
        ),
        hintStyle: text.bodyMedium?.copyWith(color: colors.textTertiary),
      ),
      filledButtonTheme: FilledButtonThemeData(
        style: FilledButton.styleFrom(
          minimumSize: buttonSize,
          padding: buttonPadding,
          shape: pill,
          textStyle: text.labelLarge,
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
          minimumSize: buttonSize,
          padding: buttonPadding,
          shape: pill,
          side: BorderSide(color: scheme.outline),
          textStyle: text.labelLarge,
        ),
      ),
      textButtonTheme: TextButtonThemeData(
        style: TextButton.styleFrom(
          minimumSize: buttonSize,
          shape: pill,
          textStyle: text.labelLarge,
        ),
      ),
      chipTheme: ChipThemeData(
        shape: const StadiumBorder(),
        labelStyle: text.labelMedium,
        side: BorderSide(color: scheme.outlineVariant),
        backgroundColor: scheme.surfaceContainer,
        selectedColor: scheme.primaryContainer,
      ),
      navigationBarTheme: NavigationBarThemeData(
        backgroundColor: scheme.surfaceContainerLow,
        indicatorColor: scheme.primaryContainer,
        elevation: 0,
        labelTextStyle: WidgetStatePropertyAll(text.labelSmall),
      ),
      snackBarTheme: SnackBarThemeData(
        behavior: SnackBarBehavior.floating,
        backgroundColor: scheme.inverseSurface,
        contentTextStyle: text.bodyMedium?.copyWith(
          color: scheme.onInverseSurface,
        ),
        actionTextColor: colors.inverseAction,
        shape: const RoundedRectangleBorder(borderRadius: CircuifRadii.mdAll),
      ),
      dialogTheme: DialogThemeData(
        backgroundColor: scheme.surface,
        elevation: 0,
        shape: const RoundedRectangleBorder(borderRadius: CircuifRadii.xlAll),
        titleTextStyle: text.titleLarge,
        contentTextStyle: text.bodyMedium,
      ),
      bottomSheetTheme: BottomSheetThemeData(
        backgroundColor: scheme.surface,
        elevation: 0,
        showDragHandle: true,
        shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(
            top: Radius.circular(CircuifRadii.xl),
          ),
        ),
      ),
      dividerTheme: DividerThemeData(
        color: scheme.outlineVariant,
        thickness: 1,
        space: 1,
      ),
      listTileTheme: ListTileThemeData(
        iconColor: colors.textSecondary,
        titleTextStyle: text.titleSmall,
        subtitleTextStyle: text.bodySmall?.copyWith(
          color: colors.textSecondary,
        ),
      ),
      tabBarTheme: TabBarThemeData(
        labelColor: scheme.primary,
        unselectedLabelColor: colors.textSecondary,
        indicatorColor: scheme.primary,
        labelStyle: text.labelMedium,
        unselectedLabelStyle: text.labelMedium,
      ),
      progressIndicatorTheme: ProgressIndicatorThemeData(
        color: scheme.primary,
        linearTrackColor: scheme.surfaceContainerHighest,
      ),
    );
  }
}
