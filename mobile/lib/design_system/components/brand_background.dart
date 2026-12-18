import 'package:circuif/design_system/tokens.dart';
import 'package:material_ui/material_ui.dart';

/// Static brand gradient in the caustic colours; replaces the animated
/// caustic shader (DEMO_MODE.md 3).
class BrandBackground extends StatelessWidget {
  /// Creates the background behind [child].
  const BrandBackground({super.key, required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) {
    final colors = CircuifColors.of(context);
    return DecoratedBox(
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: colors.brandGradient,
        ),
      ),
      child: DecoratedBox(
        decoration: BoxDecoration(
          gradient: RadialGradient(
            center: const Alignment(0.7, -0.8),
            radius: 1.1,
            colors: [
              colors.accentTeal.withValues(alpha: 0.18),
              colors.accentCyan.withValues(alpha: 0.06),
              colors.accentAmber.withValues(alpha: 0),
            ],
          ),
        ),
        child: child,
      ),
    );
  }
}
