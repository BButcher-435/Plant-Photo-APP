import 'dart:async';

import 'package:circuif/app/nav_actions.dart';
import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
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
/// `invalid_cursor` reloads page 1 silently. `near` is never sent.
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
        body: const TabBarView(
          children: [
            FeedList(tab: FeedTab.home),
            FeedList(tab: FeedTab.explore),
          ],
        ),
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
    return PagedListView<PostCardOut>(
      key: ValueKey('$prefix.list'),
      provider: provider,
      keyPrefix: 'feed',
      errorMessage: (context, error) => problemMessage(l10n, error),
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
