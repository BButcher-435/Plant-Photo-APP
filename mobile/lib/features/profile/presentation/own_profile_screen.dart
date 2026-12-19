/// S12 own profile (tab "Profil").
library;

import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/app/unread_badges.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/posts/presentation/saved_screen.dart';
import 'package:circuif/features/profile/presentation/inventory_tab.dart';
import 'package:circuif/features/profile/presentation/profile_header.dart';
import 'package:circuif/features/profile/presentation/profile_state.dart';
import 'package:circuif/features/profile/presentation/profile_tabs.dart';
import 'package:circuif/features/social_graph/presentation/social_state.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Own profile: header with counts and journal totals, "Gözlemlerim",
/// "Profili düzenle", "Uzman Paneli" (experts only), the menu and the tabs
/// posts, journal ("Ajanda"), inventory ("Envanter"), badges and saved
/// items.
///
/// Keys: `profile.screen`, `profile.menu`, `profile.menu.<entry>`,
/// `profile.logout`, `profile.notifications`, `profile.myObservations`,
/// `profile.edit`, `profile.reviewPanel`, `profile.tab.<posts|journal|
/// inventory|badges|saved>` and the header keys `profile.followers`,
/// `profile.following`, `profile.totals`.
class OwnProfileScreen extends ConsumerWidget {
  /// Creates the tab root.
  const OwnProfileScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final user = ref.watch(currentUserProvider);
    if (user == null) {
      return const Scaffold(
        key: ValueKey('profile.screen'),
        body: LoadingView(),
      );
    }
    ref.listen(currentUserProvider, (previous, next) {
      if (next != null) {
        ref.invalidate(userProfileProvider(next.id));
      }
    });
    final profile = ref.watch(userProfileProvider(user.id));
    final totals = ref.watch(journalSummaryProvider(null)).value?.totals;
    final unread = ref.watch(notificationsUnreadCountProvider);
    final roleLabel = switch (user.role) {
      UserRole.expert => l10n.coreRoleExpert,
      UserRole.moderator => l10n.coreRoleModerator,
      _ => null,
    };
    final tabs = [
      Tab(key: const ValueKey('profile.tab.posts'), text: l10n.socialTabPosts),
      Tab(
        key: const ValueKey('profile.tab.journal'),
        text: l10n.socialTabJournal,
      ),
      Tab(
        key: const ValueKey('profile.tab.inventory'),
        text: l10n.socialTabInventory,
      ),
      Tab(
        key: const ValueKey('profile.tab.badges'),
        text: l10n.socialTabBadges,
      ),
      Tab(key: const ValueKey('profile.tab.saved'), text: l10n.socialTabSaved),
    ];
    return DefaultTabController(
      length: tabs.length,
      child: Scaffold(
        key: const ValueKey('profile.screen'),
        appBar: AppBar(
          title: Text(l10n.commonProfileTitle),
          actions: [
            IconButton(
              key: const ValueKey('profile.notifications'),
              tooltip: l10n.socialMenuNotifications,
              onPressed: () => context.push(AppRoutes.notifications),
              icon: CountBadge(
                count: unread,
                child: const Icon(Icons.notifications_none_rounded),
              ),
            ),
            _ProfileMenu(
              isExpert: user.isExpert,
              isModerator: user.isModerator,
              unread: unread,
            ),
          ],
        ),
        body: NestedScrollView(
          headerSliverBuilder: (context, innerBoxIsScrolled) => [
            SliverToBoxAdapter(
              child: ProfileHeader(
                keyPrefix: 'profile',
                name: user.visibleName,
                username: user.username,
                avatarUrl: user.avatarUrl,
                profile: profile.value,
                roleLabel: roleLabel,
                totals: totals,
                actions: [
                  SecondaryButton(
                    key: const ValueKey('profile.myObservations'),
                    label: l10n.socialMyObservations,
                    icon: Icons.photo_library_outlined,
                    onPressed: () => context.push(AppRoutes.myObservations),
                  ),
                  SecondaryButton(
                    key: const ValueKey('profile.edit'),
                    label: l10n.socialEditProfile,
                    icon: Icons.edit_outlined,
                    onPressed: () => context.push(AppRoutes.accountEdit),
                  ),
                  if (user.isExpert)
                    PrimaryButton(
                      key: const ValueKey('profile.reviewPanel'),
                      label: l10n.socialMenuReviewPanel,
                      icon: Icons.fact_check_outlined,
                      onPressed: () => context.push(AppRoutes.review),
                    ),
                ],
              ),
            ),
            if (profile.hasError && !profile.hasValue)
              SliverToBoxAdapter(
                child: InlineErrorRow(
                  key: const ValueKey('profile.error'),
                  retryKey: const ValueKey('profile.error.retry'),
                  message: problemMessage(l10n, profile.error!),
                  onRetry: () => ref.invalidate(userProfileProvider(user.id)),
                ),
              ),
            SliverPersistentHeader(
              pinned: true,
              delegate: ProfileTabBarDelegate(
                TabBar(isScrollable: true, tabs: tabs),
              ),
            ),
          ],
          body: TabBarView(
            children: [
              ProfilePostsTab(userId: user.id),
              const JournalTab(userId: null),
              const InventoryTab(userId: null),
              const BadgesTab(userId: null),
              const SavedItemsList(),
            ],
          ),
        ),
      ),
    );
  }
}

/// Pinned tab bar of the profile screens.
class ProfileTabBarDelegate extends SliverPersistentHeaderDelegate {
  /// Creates the delegate for [tabBar].
  ProfileTabBarDelegate(this.tabBar);

  /// The tab bar.
  final TabBar tabBar;

  @override
  double get minExtent => tabBar.preferredSize.height;

  @override
  double get maxExtent => tabBar.preferredSize.height;

  @override
  Widget build(
    BuildContext context,
    double shrinkOffset,
    bool overlapsContent,
  ) =>
      Material(color: Theme.of(context).scaffoldBackgroundColor, child: tabBar);

  @override
  bool shouldRebuild(ProfileTabBarDelegate oldDelegate) =>
      oldDelegate.tabBar != tabBar;
}

enum _MenuEntry {
  settings,
  appSettings,
  notifications,
  followRequests,
  blocked,
  reports,
  species,
  badges,
  hub,
  reviewPanel,
  moderationPanel,
  help,
  support,
  logout,
}

class _ProfileMenu extends ConsumerWidget {
  const _ProfileMenu({
    required this.isExpert,
    required this.isModerator,
    required this.unread,
  });

  final bool isExpert;
  final bool isModerator;
  final int unread;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    PopupMenuItem<_MenuEntry> item(
      _MenuEntry entry,
      IconData icon,
      String label, {
      Key? key,
      int count = 0,
    }) => PopupMenuItem<_MenuEntry>(
      key: key ?? ValueKey('profile.menu.${entry.name}'),
      value: entry,
      child: Row(
        children: [
          CountBadge(count: count, child: Icon(icon)),
          const SizedBox(width: CircuifSpacing.md),
          Expanded(child: Text(label)),
        ],
      ),
    );

    void open(_MenuEntry entry) {
      final route = switch (entry) {
        _MenuEntry.settings => AppRoutes.settings,
        _MenuEntry.appSettings => AppRoutes.appSettings,
        _MenuEntry.notifications => AppRoutes.notifications,
        _MenuEntry.followRequests => AppRoutes.followRequests,
        _MenuEntry.blocked => AppRoutes.blockedUsers,
        _MenuEntry.reports => AppRoutes.myReports,
        _MenuEntry.species => AppRoutes.species,
        _MenuEntry.badges => AppRoutes.badges,
        _MenuEntry.hub => AppRoutes.hub,
        _MenuEntry.reviewPanel => AppRoutes.review,
        _MenuEntry.moderationPanel => AppRoutes.moderation,
        _MenuEntry.help => AppRoutes.help,
        _MenuEntry.support => AppRoutes.support,
        _MenuEntry.logout => null,
      };
      if (route == null) {
        unawaited(ref.read(sessionControllerProvider.notifier).signOut());
      } else {
        unawaited(context.push(route));
      }
    }

    return PopupMenuButton<_MenuEntry>(
      key: const ValueKey('profile.menu'),
      tooltip: l10n.socialMenuTooltip,
      icon: const Icon(Icons.more_vert_rounded),
      onSelected: open,
      itemBuilder: (context) => [
        item(
          _MenuEntry.settings,
          Icons.settings_outlined,
          l10n.socialMenuSettings,
        ),
        item(
          _MenuEntry.appSettings,
          Icons.tune_rounded,
          l10n.socialMenuAppSettings,
        ),
        item(
          _MenuEntry.notifications,
          Icons.notifications_none_rounded,
          l10n.socialMenuNotifications,
          count: unread,
        ),
        item(
          _MenuEntry.followRequests,
          Icons.person_add_alt_outlined,
          l10n.socialMenuFollowRequests,
        ),
        item(_MenuEntry.blocked, Icons.block_rounded, l10n.socialMenuBlocked),
        item(_MenuEntry.reports, Icons.flag_outlined, l10n.socialMenuReports),
        item(
          _MenuEntry.species,
          Icons.local_florist_outlined,
          l10n.socialMenuSpecies,
        ),
        item(
          _MenuEntry.badges,
          Icons.military_tech_outlined,
          l10n.socialMenuBadges,
        ),
        item(_MenuEntry.hub, Icons.event_outlined, l10n.socialMenuHub),
        if (isExpert)
          item(
            _MenuEntry.reviewPanel,
            Icons.fact_check_outlined,
            l10n.socialMenuReviewPanel,
          ),
        if (isModerator)
          item(
            _MenuEntry.moderationPanel,
            Icons.shield_outlined,
            l10n.moderationMenuEntry,
          ),
        item(_MenuEntry.help, Icons.help_outline_rounded, l10n.socialMenuHelp),
        item(
          _MenuEntry.support,
          Icons.support_agent_rounded,
          l10n.socialMenuSupport,
        ),
        item(
          _MenuEntry.logout,
          Icons.logout_rounded,
          l10n.commonSignOut,
          key: const ValueKey('profile.logout'),
        ),
      ],
    );
  }
}
