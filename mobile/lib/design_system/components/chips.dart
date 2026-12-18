import 'package:circuif/design_system/tokens.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Informational chip with an optional icon (DESIGN_SYSTEM.md 7.8).
class InfoChip extends StatelessWidget {
  /// Creates an info chip.
  const InfoChip({
    super.key,
    required this.label,
    this.icon,
    this.foreground,
    this.background,
  });

  /// Chip text (from ARB).
  final String label;

  /// Optional leading icon.
  final IconData? icon;

  /// Text and icon colour; defaults to `textSecondary`.
  final Color? foreground;

  /// Fill colour; defaults to the foreground at 10 % opacity.
  final Color? background;

  @override
  Widget build(BuildContext context) {
    final colors = CircuifColors.of(context);
    final fg = foreground ?? colors.textSecondary;
    final bg = background ?? fg.withValues(alpha: 0.10);
    final style = Theme.of(context).textTheme.labelMedium?.copyWith(color: fg);
    return DecoratedBox(
      decoration: BoxDecoration(color: bg, borderRadius: CircuifRadii.pillAll),
      child: Padding(
        padding: const EdgeInsets.symmetric(
          horizontal: CircuifSpacing.md,
          vertical: CircuifSpacing.xs,
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            if (icon != null) ...[
              Icon(icon, size: 16, color: fg),
              const SizedBox(width: CircuifSpacing.xs),
            ],
            Flexible(
              child: Text(label, style: style, overflow: TextOverflow.ellipsis),
            ),
          ],
        ),
      ),
    );
  }
}

/// The "Endemik" chip for endemic species.
class EndemicChip extends StatelessWidget {
  /// Creates the endemic chip.
  const EndemicChip({super.key});

  @override
  Widget build(BuildContext context) {
    final colors = CircuifColors.of(context);
    final violet = colors.spectralStops.first;
    return InfoChip(
      label: AppLocalizations.of(context).commonEndemic,
      icon: Icons.auto_awesome_rounded,
      foreground: Theme.of(context).brightness == Brightness.dark
          ? violet
          : Theme.of(context).colorScheme.onSurface,
      background: violet.withValues(alpha: 0.14),
    );
  }
}

/// The "Koruma altında" chip for protected species.
class ProtectedChip extends StatelessWidget {
  /// Creates the protected chip.
  const ProtectedChip({super.key});

  @override
  Widget build(BuildContext context) {
    return InfoChip(
      label: AppLocalizations.of(context).commonProtected,
      icon: Icons.shield_rounded,
      foreground: CircuifColors.of(context).amberText,
    );
  }
}

/// Selectable filter chip with a 48 dp hit area (DESIGN_SYSTEM.md 7.8).
class SelectChip extends StatelessWidget {
  /// Creates a selectable chip.
  const SelectChip({
    super.key,
    required this.label,
    required this.selected,
    required this.onSelected,
    this.icon,
  });

  final String label;
  final bool selected;
  final ValueChanged<bool>? onSelected;
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    return FilterChip(
      label: Text(label),
      avatar: icon == null ? null : Icon(icon, size: 18),
      selected: selected,
      onSelected: onSelected,
      showCheckmark: icon == null,
      materialTapTargetSize: MaterialTapTargetSize.padded,
    );
  }
}
