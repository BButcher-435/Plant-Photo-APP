/// S14 badge catalogue.
library;

import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/profile/presentation/badge_widgets.dart';
import 'package:circuif/features/profile/presentation/profile_state.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// All active badges in API order with their criteria; earned ones get a
/// check mark.
///
/// Keys: `badgeCatalogue.screen`, `badgeCatalogue.item.<code>`,
/// `badgeCatalogue.earned.<code>`, `badgeCatalogue.criterion.<code>`.
class BadgesScreen extends ConsumerWidget {
  /// Creates the screen.
  const BadgesScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final catalogue = ref.watch(badgeCatalogueProvider);
    final earned = {
      for (final item
          in ref.watch(badgeShowcaseProvider(null)).value ??
              const <BadgeShowcaseItem>[])
        if (item.earned) item.awards.first.badge.id,
    };
    final categories =
        ref.watch(speciesCategoriesProvider).value ?? const <CategoryOut>[];
    String categoryName(String code) {
      for (final c in categories) {
        if (c.code == code) {
          return c.nameTr;
        }
      }
      return code;
    }

    return Scaffold(
      key: const ValueKey('badgeCatalogue.screen'),
      appBar: AppBar(title: Text(l10n.socialBadgesTitle)),
      body: switch (catalogue) {
        AsyncData(:final value) => ListView.separated(
          padding: const EdgeInsets.all(CircuifSpacing.lg),
          itemCount: value.length,
          separatorBuilder: (context, index) =>
              const SizedBox(height: CircuifSpacing.sm),
          itemBuilder: (context, index) {
            final badge = value[index];
            final isEarned = earned.contains(badge.id);
            final text =
                badge.descriptionTr ??
                badgeCriterionText(l10n, badge.criterion, categoryName);
            return CircuifCard(
              key: ValueKey('badgeCatalogue.item.${badge.code}'),
              child: Row(
                children: [
                  BadgeMedallion(
                    tier: badge.tier,
                    iconUrl: badge.iconUrl,
                    earned: isEarned,
                  ),
                  const SizedBox(width: CircuifSpacing.md),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(badge.nameTr, style: theme.textTheme.titleSmall),
                        Text(
                          badgeTierLabel(l10n, badge.tier),
                          style: theme.textTheme.labelSmall,
                        ),
                        if (text != null)
                          Text(
                            text,
                            key: ValueKey(
                              'badgeCatalogue.criterion.${badge.code}',
                            ),
                            style: theme.textTheme.bodySmall,
                          ),
                      ],
                    ),
                  ),
                  if (isEarned)
                    Icon(
                      Icons.check_circle_rounded,
                      key: ValueKey('badgeCatalogue.earned.${badge.code}'),
                      semanticLabel: l10n.socialBadgeEarned,
                      color: CircuifColors.of(context).statusVerified,
                    ),
                ],
              ),
            );
          },
        ),
        AsyncError(:final error) => ErrorView(
          key: const ValueKey('badgeCatalogue.error'),
          message: problemMessage(l10n, error),
          onRetry: () => ref.invalidate(badgeCatalogueProvider),
        ),
        _ => const LoadingView(),
      },
    );
  }
}
