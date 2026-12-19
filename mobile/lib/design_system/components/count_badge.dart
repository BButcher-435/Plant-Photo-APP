import 'package:circuif/design_system/tokens.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Text of a count badge: the number, or `99+` above 99.
String formatBadgeCount(int count) => count > 99 ? '99+' : '$count';

/// Amber count badge over [child]; hidden when [count] is 0 or less
/// (DESIGN_SYSTEM.md 7.10, SCREENS.md S04-1).
class CountBadge extends StatelessWidget {
  /// Creates a badge; [badgeKey] identifies the badge for tests.
  const CountBadge({
    super.key,
    required this.count,
    required this.child,
    this.badgeKey,
  });

  final int count;
  final Widget child;
  final Key? badgeKey;

  @override
  Widget build(BuildContext context) {
    if (count <= 0) {
      return child;
    }
    final colors = CircuifColors.of(context);
    return Semantics(
      label: AppLocalizations.of(context).commonUnreadBadgeSemantics(count),
      child: Badge(
        key: badgeKey,
        backgroundColor: colors.accentAmber,
        textColor: CircuifPalette.backgroundDark,
        label: Text(
          formatBadgeCount(count),
          style: const TextStyle(fontFeatures: [FontFeature.tabularFigures()]),
        ),
        child: child,
      ),
    );
  }
}
