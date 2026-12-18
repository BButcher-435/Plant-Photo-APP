/// Tab contents of the profile screens: posts, journal and badges.
library;

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/presentation/widgets/post_card.dart';
import 'package:circuif/features/profile/domain/profile_models.dart';
import 'package:circuif/features/profile/presentation/badge_widgets.dart';
import 'package:circuif/features/profile/presentation/profile_state.dart';
import 'package:circuif/features/social_graph/presentation/social_state.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:intl/intl.dart';
import 'package:material_ui/material_ui.dart';

/// Posts of [userId] with the reusable `PostCard`.
class ProfilePostsTab extends ConsumerWidget {
  /// Creates the tab.
  const ProfilePostsTab({super.key, required this.userId});

  /// Whose posts.
  final String userId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final provider = userPostsPagerProvider(userId);
    _reloadProfileWhenHidden(ref, provider, userId);
    return PagedListView<PostCardOut>(
      provider: provider,
      keyPrefix: 'profilePosts',
      padding: const EdgeInsets.all(CircuifSpacing.md),
      errorMessage: (context, error) => problemMessage(l10n, error),
      unavailable: (context, error) => isHiddenJournal(userId, error)
          ? EmptyView(
              key: const ValueKey('profilePosts.unavailable'),
              icon: Icons.lock_outline_rounded,
              message: l10n.socialPostsUnavailable,
            )
          : null,
      empty: EmptyView(
        key: const ValueKey('profilePosts.empty'),
        icon: Icons.article_outlined,
        message: l10n.socialPostsEmpty,
      ),
      itemBuilder: (context, card) => PostCard(
        card: card,
        keyPrefix: 'profilePosts',
        onDeleted: () =>
            ref.read(provider.notifier).removeWhere((c) => c.id == card.id),
      ),
    );
  }
}

/// The journal of [userId] (`null`: the caller), newest first with month
/// headers; a tap opens the observation.
///
/// Keys: `journal.entry.<observationId>`, `journal.first.<observationId>`,
/// `journal.month.<yyyy-mm>`, `journal.empty`.
class JournalTab extends ConsumerWidget {
  /// Creates the tab.
  const JournalTab({super.key, required this.userId});

  /// Whose journal.
  final String? userId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final provider = journalPagerProvider(userId);
    final items = ref.watch(provider).items;
    _reloadProfileWhenHidden(ref, provider, userId);
    return PagedListView<JournalEntryOut>(
      provider: provider,
      keyPrefix: 'journal',
      separator: const SizedBox(height: CircuifSpacing.sm),
      padding: const EdgeInsets.all(CircuifSpacing.md),
      errorMessage: (context, error) => isHiddenJournal(userId, error)
          ? l10n.socialJournalUnavailable
          : problemMessage(l10n, error),
      unavailable: (context, error) => isHiddenJournal(userId, error)
          ? EmptyView(
              key: const ValueKey('journal.unavailable'),
              icon: Icons.lock_outline_rounded,
              message: l10n.socialJournalUnavailable,
            )
          : null,
      empty: EmptyView(
        key: const ValueKey('journal.empty'),
        icon: Icons.menu_book_outlined,
        message: userId == null
            ? l10n.socialJournalEmpty
            : l10n.socialJournalEmptyOther,
      ),
      itemBuilder: (context, entry) {
        final index = items.indexOf(entry);
        final local = entry.observedAt.toLocal();
        final previous = index > 0
            ? items[index - 1].observedAt.toLocal()
            : null;
        final newMonth =
            previous == null ||
            previous.year != local.year ||
            previous.month != local.month;
        final row = _JournalRow(entry: entry);
        if (!newMonth) {
          return row;
        }
        final month = DateFormat('MMMM y', 'tr').format(local);
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Padding(
              padding: const EdgeInsets.only(
                top: CircuifSpacing.sm,
                bottom: CircuifSpacing.sm,
              ),
              child: Text(
                month,
                key: ValueKey(
                  'journal.month.${local.year}-${local.month.toString().padLeft(2, '0')}',
                ),
                style: theme.textTheme.titleSmall,
              ),
            ),
            row,
          ],
        );
      },
    );
  }
}

/// When a list of another user that was loaded turns into the API's 404
/// (the pager drops the items, see `CursorPager.isUnavailable`), the
/// profile is asked again: its visibility may have changed too (blocked,
/// made private), and S13 then shows what the API allows.
void _reloadProfileWhenHidden<T>(
  WidgetRef ref,
  NotifierProvider<CursorPager<T>, PagedState<T>> provider,
  String? userId,
) {
  if (userId == null) {
    return;
  }
  ref.listen<PagedState<T>>(provider, (previous, next) {
    if (previous != null &&
        previous.hasLoaded &&
        !next.hasLoaded &&
        isHiddenJournal(userId, next.firstError)) {
      ref.invalidate(userProfileProvider(userId));
    }
  });
}

class _JournalRow extends StatelessWidget {
  const _JournalRow({required this.entry});

  final JournalEntryOut entry;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final species = entry.species;
    final special = species.isEndemic || species.isProtected;
    final card = CircuifCard(
      key: ValueKey('journal.entry.${entry.observationId}'),
      padding: const EdgeInsets.all(CircuifSpacing.sm),
      onTap: () =>
          context.push(AppRoutes.observationDetail(entry.observationId)),
      child: Row(
        children: [
          RemoteImage(
            url: entry.media.thumbUrl,
            width: 64,
            height: 64,
            categoryCode: entry.categoryCode,
            borderRadius: BorderRadius.circular(CircuifRadii.sm),
          ),
          const SizedBox(width: CircuifSpacing.md),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  species.commonNameTr ?? species.scientificName,
                  style: theme.textTheme.titleSmall,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
                ScientificName(
                  species.scientificName,
                  style: theme.textTheme.bodySmall,
                ),
                Text(
                  formatAbsoluteDate(entry.observedAt),
                  style: theme.textTheme.bodySmall,
                ),
              ],
            ),
          ),
          if (entry.isFirstOfSpecies)
            InfoChip(
              key: ValueKey('journal.first.${entry.observationId}'),
              label: l10n.socialJournalFirst,
              icon: Icons.star_rounded,
              foreground: CircuifColors.of(context).accentAmber,
            ),
        ],
      ),
    );
    return special ? IridescentBorder(child: card) : card;
  }
}

/// The badge showcase of [userId] (`null`: the caller, with the badges
/// not earned yet greyed out).
///
/// Keys: `badges.item.<code>`, `badges.locked.<code>`, `badges.empty`.
class BadgesTab extends ConsumerWidget {
  /// Creates the tab.
  const BadgesTab({super.key, required this.userId});

  /// Whose badges.
  final String? userId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final provider = badgeShowcaseProvider(userId);
    final showcase = ref.watch(provider);
    return switch (showcase) {
      AsyncData(:final value)
          when value.every((i) => !i.earned) && userId != null =>
        EmptyView(
          key: const ValueKey('badges.empty'),
          icon: Icons.military_tech_outlined,
          message: l10n.socialBadgesEmptyOther,
        ),
      AsyncData(:final value) => _BadgeGrid(
        items: value,
        emptyHint: value.any((i) => i.earned) ? null : l10n.socialBadgesEmpty,
      ),
      AsyncError(:final error) => ErrorView(
        key: const ValueKey('badges.error'),
        retryKey: const ValueKey('badges.error.retry'),
        message: problemMessage(l10n, error),
        onRetry: () => ref.invalidate(provider),
      ),
      _ => const LoadingView(key: ValueKey('badges.loading')),
    };
  }
}

class _BadgeGrid extends ConsumerWidget {
  const _BadgeGrid({required this.items, this.emptyHint});

  final List<BadgeShowcaseItem> items;
  final String? emptyHint;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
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

    return CustomScrollView(
      slivers: [
        if (emptyHint != null)
          SliverToBoxAdapter(
            child: Padding(
              key: const ValueKey('badges.empty'),
              padding: const EdgeInsets.all(CircuifSpacing.lg),
              child: Text(emptyHint!, style: theme.textTheme.bodyMedium),
            ),
          ),
        SliverPadding(
          padding: const EdgeInsets.all(CircuifSpacing.md),
          sliver: SliverGrid.builder(
            gridDelegate: const SliverGridDelegateWithMaxCrossAxisExtent(
              maxCrossAxisExtent: 180,
              mainAxisExtent: 196,
              crossAxisSpacing: CircuifSpacing.sm,
              mainAxisSpacing: CircuifSpacing.sm,
            ),
            itemCount: items.length,
            itemBuilder: (context, index) {
              final item = items[index];
              final badge = item.badge;
              final brief = item.fallback;
              final code = badge?.code ?? brief?.code ?? '';
              final name = badge?.nameTr ?? brief?.nameTr ?? '';
              final tier = badge?.tier ?? brief?.tier ?? BadgeTier.unknown;
              final latest = item.earned ? item.awards.first : null;
              final contest = latest?.contest;
              final hint = item.earned
                  ? l10n.socialBadgeEarnedOn(
                      formatAbsoluteDate(latest!.awardedAt),
                    )
                  : (badge?.descriptionTr ??
                        (badge == null
                            ? null
                            : badgeCriterionText(
                                l10n,
                                badge.criterion,
                                categoryName,
                              )));
              return CircuifCard(
                key: ValueKey(
                  item.earned ? 'badges.item.$code' : 'badges.locked.$code',
                ),
                padding: const EdgeInsets.all(CircuifSpacing.sm),
                child: Column(
                  children: [
                    Stack(
                      clipBehavior: Clip.none,
                      children: [
                        BadgeMedallion(
                          tier: tier,
                          iconUrl: badge?.iconUrl ?? brief?.iconUrl,
                          earned: item.earned,
                        ),
                        if (item.awards.length > 1)
                          Positioned(
                            right: -10,
                            top: -4,
                            child: InfoChip(
                              label: l10n.socialBadgeRepeat(item.awards.length),
                            ),
                          ),
                      ],
                    ),
                    const SizedBox(height: CircuifSpacing.xs),
                    Text(
                      name,
                      textAlign: TextAlign.center,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.titleSmall,
                    ),
                    Text(
                      badgeTierLabel(l10n, tier),
                      style: theme.textTheme.labelSmall,
                    ),
                    if (hint != null)
                      Text(
                        hint,
                        textAlign: TextAlign.center,
                        maxLines: 3,
                        overflow: TextOverflow.ellipsis,
                        style: theme.textTheme.bodySmall,
                      ),
                    if (contest != null)
                      InkWell(
                        key: ValueKey('badges.contest.$code'),
                        onTap: () =>
                            context.push(AppRoutes.contestDetail(contest.slug)),
                        child: Text(
                          contest.title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: CircuifColors.of(context).link,
                          ),
                        ),
                      ),
                  ],
                ),
              );
            },
          ),
        ),
      ],
    );
  }
}
