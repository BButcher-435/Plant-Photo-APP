/// The "Envanter" tab of the profile screens: the taxonomic inventory of a
/// journal (`GET /journal/summary`, `GET /users/{user_id}/journal/summary`).
library;

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/profile/domain/profile_models.dart';
import 'package:circuif/features/profile/presentation/profile_state.dart';
import 'package:circuif/features/social_graph/presentation/social_state.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// The inventory of [userId] (`null`: the caller): one expandable section
/// per category in the API's display order ("Çiçek", "2 tür · 3 gözlem";
/// the first one open), each listing its species with their observation
/// count and first observation date, earliest first; a tap opens the
/// species page (S11). Shows only what the API returns: another user's
/// inventory covers the entries the viewer may see, and its 404
/// `user_not_found` shows a neutral "not available" state without guessing
/// the reason.
///
/// Keys: `inventory.list`, `inventory.category.<code>`,
/// `inventory.category.<code>.counts`, `inventory.category.<code>.more`,
/// `inventory.species.<code>.<speciesId>`, `inventory.loading`,
/// `inventory.empty`, `inventory.unavailable`, `inventory.error`,
/// `inventory.error.retry`.
class InventoryTab extends ConsumerWidget {
  /// Creates the tab.
  const InventoryTab({super.key, required this.userId});

  /// Whose inventory (`null`: the caller).
  final String? userId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final provider = journalSummaryProvider(userId);
    final summary = ref.watch(provider);

    Future<void> refresh() async {
      ref.invalidate(provider);
      try {
        await ref.read(provider.future);
      } on Object catch (error) {
        if (!context.mounted) {
          return;
        }
        if (isHiddenJournal(userId, error)) {
          // The API no longer shows this inventory: the tab turns to the
          // neutral state (no reason told) and the profile is asked again,
          // as its visibility may have changed too.
          ref.invalidate(userProfileProvider(userId!));
          return;
        }
        showAppSnackBar(context, problemMessage(l10n, error), isError: true);
      }
    }

    // Pull to refresh works in every loaded state, the empty one included.
    Widget refreshable(Widget child) => RefreshIndicator(
      onRefresh: refresh,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        children: [child],
      ),
    );

    return switch (summary) {
      // Checked before the data: a reload answered with the 404 replaces
      // the inventory loaded before (Riverpod keeps it as the previous
      // value of the error).
      AsyncValue(:final error?) when isHiddenJournal(userId, error) =>
        refreshable(
          EmptyView(
            key: const ValueKey('inventory.unavailable'),
            icon: Icons.lock_outline_rounded,
            message: l10n.socialInventoryUnavailable,
          ),
        ),
      AsyncValue(:final value?) when value.categories.isEmpty => refreshable(
        EmptyView(
          key: const ValueKey('inventory.empty'),
          icon: Icons.inventory_2_outlined,
          message: userId == null
              ? l10n.socialInventoryEmpty
              : l10n.socialInventoryEmptyOther,
        ),
      ),
      AsyncValue(:final value?) => RefreshIndicator(
        onRefresh: refresh,
        child: ListView.separated(
          key: const ValueKey('inventory.list'),
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.all(CircuifSpacing.md),
          itemCount: value.categories.length,
          separatorBuilder: (_, _) => const SizedBox(height: CircuifSpacing.sm),
          itemBuilder: (context, index) => _CategorySection(
            category: value.categories[index],
            initiallyExpanded: index == 0,
          ),
        ),
      ),
      AsyncValue(:final error?) => ErrorView(
        key: const ValueKey('inventory.error'),
        retryKey: const ValueKey('inventory.error.retry'),
        message: problemMessage(l10n, error),
        onRetry: () => ref.invalidate(provider),
      ),
      _ => const LoadingView(key: ValueKey('inventory.loading')),
    };
  }
}

class _CategorySection extends StatelessWidget {
  const _CategorySection({
    required this.category,
    required this.initiallyExpanded,
  });

  final JournalCategoryOut category;
  final bool initiallyExpanded;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final colors = CircuifColors.of(context);
    final code = category.categoryCode;
    final accent = colors.categoryAccent(code);
    final unlisted = category.uniqueSpecies - category.species.length;
    return CircuifCard(
      padding: EdgeInsets.zero,
      child: ExpansionTile(
        key: ValueKey('inventory.category.$code'),
        initiallyExpanded: initiallyExpanded,
        shape: const Border(),
        collapsedShape: const Border(),
        leading: CircleAvatar(
          backgroundColor: accent.withValues(alpha: 0.14),
          foregroundColor: accent,
          child: Icon(CircuifColors.categoryIcon(code)),
        ),
        title: Text(
          category.nameTr ?? l10n.socialInventoryCategoryOther,
          style: theme.textTheme.titleMedium,
        ),
        subtitle: Text(
          l10n.socialInventoryCategoryCounts(
            category.uniqueSpecies,
            category.observations,
          ),
          key: ValueKey('inventory.category.$code.counts'),
          style: theme.textTheme.bodySmall,
        ),
        childrenPadding: const EdgeInsets.only(bottom: CircuifSpacing.sm),
        children: [
          for (final tally in category.species)
            _SpeciesRow(categoryCode: code, tally: tally),
          if (unlisted > 0)
            Padding(
              key: ValueKey('inventory.category.$code.more'),
              padding: const EdgeInsets.symmetric(
                horizontal: CircuifSpacing.lg,
                vertical: CircuifSpacing.sm,
              ),
              child: Text(
                l10n.socialInventoryMore(unlisted),
                style: theme.textTheme.bodySmall,
              ),
            ),
        ],
      ),
    );
  }
}

class _SpeciesRow extends StatelessWidget {
  const _SpeciesRow({required this.categoryCode, required this.tally});

  final String categoryCode;
  final JournalSpeciesTallyOut tally;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final species = tally.species;
    return ListTile(
      key: ValueKey('inventory.species.$categoryCode.${species.id}'),
      onTap: () => context.push(AppRoutes.speciesDetail(species.id)),
      title: Text(
        species.displayName,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: theme.textTheme.titleSmall,
      ),
      subtitle: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          ScientificName(
            species.scientificName,
            style: theme.textTheme.bodySmall,
          ),
          Text(
            l10n.socialInventoryFirstSeen(
              formatAbsoluteDate(tally.firstObservedAt),
            ),
            style: theme.textTheme.bodySmall,
          ),
          if (species.isEndemic || species.isProtected)
            Padding(
              padding: const EdgeInsets.only(top: CircuifSpacing.xs),
              child: Wrap(
                spacing: CircuifSpacing.xs,
                runSpacing: CircuifSpacing.xs,
                children: [
                  if (species.isEndemic) const EndemicChip(),
                  if (species.isProtected) const ProtectedChip(),
                ],
              ),
            ),
        ],
      ),
      trailing: Text(
        l10n.socialInventorySpeciesCount(tally.observations),
        style: theme.textTheme.labelMedium,
      ),
    );
  }
}
