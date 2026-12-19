import 'dart:async';

import 'package:circuif/app/nav_actions.dart';
import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/location/nearby.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/feed/application/feed_rate_limit.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/feed/feed_providers.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/presentation/widgets/post_card.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// S05 tab root "Akış": home ("Senin için") and explore ("Keşfet") feeds
/// with infinite scroll; app bar entries to saved items and a new post.
///
/// The tabs keep independent lists. A next page answering 410
/// `feed_expired` reloads page 1 and shows "Akış yenilendi"; 422
/// `invalid_cursor` reloads page 1 silently. `near` (a resolution-6 cell)
/// is sent only after the user turns "Yakınımda" on and grants location.
/// A 429 locks the whole page until `Retry-After` has passed: no tab sends
/// a request, the error texts count down and the retry buttons stay
/// disabled until the wait is over.
class FeedScreen extends StatelessWidget {
  /// Creates the tab root.
  const FeedScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return DefaultTabController(
      length: 2,
      child: Scaffold(
        key: const ValueKey('feed.screen'),
        appBar: AppBar(
          title: Text(l10n.commonFeedTitle),
          actions: [
            IconButton(
              key: const ValueKey('feed.saved'),
              tooltip: l10n.feedSavedTooltip,
              onPressed: () => context.push(AppRoutes.saved),
              icon: const Icon(Icons.bookmarks_outlined),
            ),
            IconButton(
              key: const ValueKey('feed.compose'),
              tooltip: l10n.feedComposeTooltip,
              onPressed: () => context.push(AppRoutes.postCompose),
              icon: const Icon(Icons.edit_square),
            ),
            const NavSpeciesAction(),
            const NavNotificationsAction(),
          ],
          bottom: TabBar(
            tabs: [
              Tab(key: const ValueKey('feed.tab.home'), text: l10n.feedTabHome),
              Tab(
                key: const ValueKey('feed.tab.explore'),
                text: l10n.feedTabExplore,
              ),
            ],
          ),
        ),
        body: const Column(
          children: [
            FeedNearbyBar(),
            Expanded(
              child: TabBarView(
                children: [
                  FeedList(tab: FeedTab.home),
                  FeedList(tab: FeedTab.explore),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// The "Yakınımda" option (`feed.near`): off by default; turning it on
/// explains the location use first when needed (P11) and ranks both feeds
/// by the user's resolution-6 cell. A refusal leaves the feeds as they are.
class FeedNearbyBar extends ConsumerWidget {
  /// Creates the bar.
  const FeedNearbyBar({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final state = ref.watch(nearbyProvider);
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.lg),
      child: Row(
        children: [
          SelectChip(
            key: const ValueKey('feed.near'),
            label: l10n.nearbyFeedChip,
            icon: Icons.near_me_outlined,
            selected: state.enabled,
            onSelected: state.busy
                ? null
                : (selected) {
                    if (selected) {
                      unawaited(
                        requestNearby(
                          context,
                          ref,
                          request: NearbyRequest.feed,
                        ),
                      );
                    } else {
                      ref.read(nearbyProvider.notifier).disable();
                    }
                  },
          ),
          if (state.enabled) ...[
            const SizedBox(width: CircuifSpacing.sm),
            Expanded(
              child: Text(
                l10n.nearbyFeedActive,
                key: const ValueKey('feed.near.active'),
                style: Theme.of(context).textTheme.bodySmall,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
              ),
            ),
          ],
        ],
      ),
    );
  }
}

/// The paged list of one feed tab.
class FeedList extends ConsumerStatefulWidget {
  /// Creates the list of [tab].
  const FeedList({super.key, required this.tab});

  /// Which feed.
  final FeedTab tab;

  @override
  ConsumerState<FeedList> createState() => _FeedListState();
}

class _FeedListState extends ConsumerState<FeedList>
    with AutomaticKeepAliveClientMixin {
  @override
  bool get wantKeepAlive => true;

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final l10n = AppLocalizations.of(context);
    final provider = feedPagerProvider(widget.tab);
    ref.listen(provider, (previous, next) {
      final error = next.moreError;
      if (error is ProblemException &&
          error.isStalePaging &&
          previous?.moreError != error) {
        unawaited(ref.read(provider.notifier).refresh());
        if (error.code == 'feed_expired') {
          ScaffoldMessenger.maybeOf(context)
            ?..hideCurrentSnackBar()
            ..showSnackBar(
              SnackBar(
                key: const ValueKey('feed.refreshedSnackbar'),
                content: Text(l10n.feedRefreshed),
              ),
            );
        }
        final scroll = PrimaryScrollController.maybeOf(context);
        if (scroll != null && scroll.hasClients) {
          scroll.jumpTo(0);
        }
      }
    });
    final state = ref.watch(provider);
    final home = widget.tab == FeedTab.home;
    final prefix = home ? 'feed.home' : 'feed.explore';
    // Page-level 429 lock: while the wait runs, the error texts count down
    // once per second and every retry button of the page is disabled.
    return CountdownBuilder(
      until: ref.watch(feedRateLimitProvider),
      now: ref.read(clockProvider).now,
      builder: (context, secondsLeft) {
        String messageFor(Object error) => !isRateLimited(error)
            ? problemMessage(l10n, error)
            : secondsLeft > 0
            ? rateLimitedMessage(l10n, secondsLeft)
            : l10n.feedRateLimitEnded;
        return _list(
          context,
          state: state,
          home: home,
          prefix: prefix,
          secondsLeft: secondsLeft,
          messageFor: messageFor,
        );
      },
    );
  }

  Widget _list(
    BuildContext context, {
    required PagedState<PostCardOut> state,
    required bool home,
    required String prefix,
    required int secondsLeft,
    required String Function(Object error) messageFor,
  }) {
    final l10n = AppLocalizations.of(context);
    final provider = feedPagerProvider(widget.tab);
    return PagedListView<PostCardOut>(
      key: ValueKey('$prefix.list'),
      provider: provider,
      keyPrefix: 'feed',
      errorMessage: (context, error) => messageFor(error),
      retryLocked: secondsLeft > 0,
      refreshErrorBanner: (context, error) => !isRateLimited(error)
          ? null
          : InlineErrorRow(
              key: const ValueKey('feed.rateLimited'),
              retryKey: const ValueKey('feed.rateLimited.retry'),
              message: messageFor(error),
              retryEnabled: secondsLeft <= 0,
              onRetry: () => unawaited(ref.read(provider.notifier).refresh()),
            ),
      empty: home
          ? EmptyView(
              key: const ValueKey('feed.empty'),
              title: l10n.feedEmptyHomeTitle,
              message: l10n.feedEmptyHome,
              actionLabel: l10n.feedEmptyHomeAction,
              onAction: () => context.go(AppRoutes.capture),
            )
          : EmptyView(
              key: const ValueKey('feed.empty'),
              title: l10n.feedEmptyExploreTitle,
              message: l10n.feedEmptyExplore,
            ),
      itemBuilder: (context, card) {
        final item = PostCard(card: card, keyPrefix: 'feed');
        final isLast = state.items.isNotEmpty && state.items.last.id == card.id;
        if (!isLast || state.hasMore) {
          return item;
        }
        return Column(
          children: [
            item,
            Padding(
              padding: const EdgeInsets.all(CircuifSpacing.lg),
              child: Text(
                l10n.commonEndOfList,
                key: const ValueKey('feed.listEnd'),
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ),
          ],
        );
      },
    );
  }
}
