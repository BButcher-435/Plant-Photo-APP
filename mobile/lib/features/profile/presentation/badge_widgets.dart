/// Badge medallion, tier labels and criterion texts.
library;

import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/profile/domain/profile_models.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Turkish label of a tier.
String badgeTierLabel(AppLocalizations l10n, BadgeTier tier) => switch (tier) {
  BadgeTier.bronze => l10n.socialTierBronze,
  BadgeTier.silver => l10n.socialTierSilver,
  BadgeTier.gold => l10n.socialTierGold,
  BadgeTier.platinum => l10n.socialTierPlatinum,
  BadgeTier.special || BadgeTier.unknown => l10n.socialTierSpecial,
};

/// The criterion text of SCREENS.md S14 when `description_tr` is null;
/// `null` for unknown rule types. [categoryName] resolves category codes.
String? badgeCriterionText(
  AppLocalizations l10n,
  BadgeCriterionOut criterion,
  String Function(String code) categoryName,
) {
  final threshold = criterion.intParam('threshold');
  final category = criterion.params['category_code'];
  switch (criterion.ruleType) {
    case 'unique_species_count' when threshold != null:
      return category is String
          ? l10n.socialCriterionUniqueSpeciesCategory(
              categoryName(category),
              threshold,
            )
          : l10n.socialCriterionUniqueSpecies(threshold);
    case 'endemic_species_count' when threshold != null:
      return l10n.socialCriterionEndemic(threshold);
    case 'verified_observation_count' when threshold != null:
      return l10n.socialCriterionVerified(threshold);
    case 'contest_winner':
      final rank = criterion.intParam('max_rank') ?? 1;
      return rank <= 1
          ? l10n.socialCriterionContestWinner
          : l10n.socialCriterionContestTop(rank);
    case 'contest_wins_count' when threshold != null:
      return l10n.socialCriterionContestWins(threshold);
  }
  return null;
}

/// A round badge with a tier-coloured ring; greyed out when not earned.
class BadgeMedallion extends StatelessWidget {
  /// Creates the medallion.
  const BadgeMedallion({
    super.key,
    required this.tier,
    required this.iconUrl,
    this.earned = true,
    this.size = 56,
  });

  /// Tier (ring colour).
  final BadgeTier tier;

  /// `icon_url`; a tier icon when `null`.
  final String? iconUrl;

  /// Full colour when earned.
  final bool earned;

  /// Diameter.
  final double size;

  @override
  Widget build(BuildContext context) {
    final colors = CircuifColors.of(context);
    final ring = switch (tier) {
      BadgeTier.bronze => colors.badgeBronze,
      BadgeTier.silver => colors.badgeSilver,
      BadgeTier.gold => colors.badgeGold,
      BadgeTier.platinum => colors.badgePlatinum,
      BadgeTier.special || BadgeTier.unknown => colors.emerald,
    };
    final colour = earned ? ring : colors.textTertiary.withValues(alpha: 0.5);
    final url = iconUrl;
    return Container(
      width: size,
      height: size,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        border: Border.all(color: colour, width: 3),
        color: colour.withValues(alpha: 0.12),
      ),
      clipBehavior: Clip.antiAlias,
      child: url != null
          ? Opacity(
              opacity: earned ? 1 : 0.4,
              child: RemoteImage(url: url, width: size, height: size),
            )
          : Icon(
              tier == BadgeTier.special
                  ? Icons.emoji_events_rounded
                  : Icons.military_tech_rounded,
              color: colour,
              size: size * 0.5,
            ),
    );
  }
}
