import 'package:circuif/design_system/tokens.dart';
import 'package:material_ui/material_ui.dart';

/// Solid card with the card radius and padding (DESIGN_SYSTEM.md 7.2, 7.11).
///
/// With [iridescent] the card gets the 1.5 dp spectral border reserved for
/// endemic and protected species (DESIGN_SYSTEM.md 7.6).
class CircuifCard extends StatelessWidget {
  /// Creates a card.
  const CircuifCard({
    super.key,
    required this.child,
    this.onTap,
    this.padding = const EdgeInsets.all(CircuifSpacing.lg),
    this.iridescent = false,
  });

  /// Card content.
  final Widget child;

  /// Optional tap handler (ink ripple on the whole card).
  final VoidCallback? onTap;

  /// Inner padding; [EdgeInsets.zero] for photo-first cards.
  final EdgeInsetsGeometry padding;

  /// Draws the spectral border.
  final bool iridescent;

  @override
  Widget build(BuildContext context) {
    final card = Card(
      shape: iridescent
          ? const RoundedRectangleBorder(borderRadius: CircuifRadii.lgAll)
          : null,
      child: InkWell(
        onTap: onTap,
        child: Padding(padding: padding, child: child),
      ),
    );
    if (!iridescent) {
      return card;
    }
    return IridescentBorder(child: card);
  }
}

/// Spectral gradient border around [child] (DESIGN_SYSTEM.md 7.6).
class IridescentBorder extends StatelessWidget {
  /// Creates the border; [radius] should match the child's radius.
  const IridescentBorder({
    super.key,
    required this.child,
    this.radius = CircuifRadii.lg,
    this.width = 1.5,
  });

  final Widget child;
  final double radius;
  final double width;

  @override
  Widget build(BuildContext context) {
    final colors = CircuifColors.of(context);
    return DecoratedBox(
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(radius + width),
        gradient: SweepGradient(colors: colors.spectralStops),
      ),
      child: Padding(padding: EdgeInsets.all(width), child: child),
    );
  }
}
