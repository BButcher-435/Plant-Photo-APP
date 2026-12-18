/// S13 another user's profile.
library;

import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/feed/feed_providers.dart';
import 'package:circuif/features/profile/presentation/inventory_tab.dart';
import 'package:circuif/features/profile/presentation/own_profile_screen.dart';
import 'package:circuif/features/profile/presentation/profile_header.dart';
import 'package:circuif/features/profile/presentation/profile_state.dart';
import 'package:circuif/features/profile/presentation/profile_tabs.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:circuif/features/social_graph/presentation/report_sheet.dart';
import 'package:circuif/features/social_graph/presentation/social_state.dart';
import 'package:circuif/features/social_graph/social_graph_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Profile of [userId]: header with counts, follow (`pending` for private
/// profiles: "İstek gönderildi"), message, block and report; tabs posts,
/// journal, inventory and badges when `content_visible`. The session user's own id
/// shows the own profile.
///
/// Keys: `userProfile.screen`, `userProfile.follow`, `userProfile.message`,
/// `userProfile.menu`, `userProfile.block`, `userProfile.report`,
/// `userProfile.unblock`, `userProfile.private`, `userProfile.unavailable`,
/// `userProfile.blocked`, `userProfile.followsYou`,
/// `userProfile.tab.<posts|journal|inventory|badges>`.
class UserProfileScreen extends ConsumerWidget {
  /// Creates the screen.
  const UserProfileScreen({super.key, required this.userId});

  /// The profile owner.
  final String userId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    if (ref.watch(currentUserProvider)?.id == userId) {
      return const OwnProfileScreen();
    }
    if (ref.watch(sessionBlockedUsersProvider).contains(userId)) {
      return Scaffold(
        key: const ValueKey('userProfile.screen'),
        appBar: AppBar(),
        body: EmptyView(
          key: const ValueKey('userProfile.blocked'),
          icon: Icons.block_rounded,
          message: l10n.socialBlockedProfile,
          actionLabel: l10n.socialUnblock,
          onAction: () => _unblock(context, ref),
        ),
      );
    }
    final profile = ref.watch(userProfileProvider(userId));
    return switch (profile) {
      // Checked before the data: a reload answered with the 404 (blocked,
      // deactivated, no longer visible) replaces the profile loaded before,
      // which Riverpod keeps as the previous value of the error.
      AsyncError(:final error)
          when error is ProblemException && error.status == 404 =>
        Scaffold(
          key: const ValueKey('userProfile.screen'),
          appBar: AppBar(),
          body: EmptyView(
            key: const ValueKey('userProfile.unavailable'),
            icon: Icons.person_off_outlined,
            message: l10n.socialProfileUnavailable,
          ),
        ),
      AsyncValue(:final value?) => _Loaded(profile: value),
      AsyncError(:final error) => Scaffold(
        key: const ValueKey('userProfile.screen'),
        appBar: AppBar(),
        body: ErrorView(
          key: const ValueKey('userProfile.error'),
          retryKey: const ValueKey('userProfile.error.retry'),
          message: problemMessage(l10n, error),
          onRetry: () => ref.invalidate(userProfileProvider(userId)),
        ),
      ),
      _ => Scaffold(
        key: const ValueKey('userProfile.screen'),
        appBar: AppBar(),
        body: const LoadingView(key: ValueKey('userProfile.loading')),
      ),
    };
  }

  Future<void> _unblock(BuildContext context, WidgetRef ref) async {
    final l10n = AppLocalizations.of(context);
    try {
      await ref.read(socialGraphRepositoryProvider).unblock(userId);
      ref
          .read(sessionBlockedUsersProvider.notifier)
          .set(userId, blocked: false);
      ref
        ..invalidate(userProfileProvider(userId))
        ..invalidate(blockedUsersPagerProvider);
      if (context.mounted) {
        showAppSnackBar(context, l10n.socialUnblockedDone);
      }
    } on Object catch (error) {
      if (context.mounted) {
        showAppSnackBar(context, problemMessage(l10n, error), isError: true);
      }
    }
  }
}

class _Loaded extends ConsumerStatefulWidget {
  const _Loaded({required this.profile});

  final ProfileOut profile;

  @override
  ConsumerState<_Loaded> createState() => _LoadedState();
}

class _LoadedState extends ConsumerState<_Loaded> {
  bool _busy = false;

  ProfileOut get _p => widget.profile;

  Future<void> _toggleFollow() async {
    final l10n = AppLocalizations.of(context);
    final repo = ref.read(socialGraphRepositoryProvider);
    final status = _p.viewerFollowStatus;
    if (status == FollowStatus.accepted) {
      final confirmed = await showConfirmDialog(
        context,
        message: l10n.socialUnfollowConfirm(_p.visibleName),
        confirmLabel: l10n.socialUnfollow,
      );
      if (!confirmed || !mounted) {
        return;
      }
    }
    setState(() => _busy = true);
    try {
      if (status == null) {
        await repo.follow(_p.id);
      } else {
        await repo.unfollow(_p.id);
      }
      ref
        ..invalidate(userProfileProvider(_p.id))
        ..invalidate(followListPagerProvider);
      final me = ref.read(currentUserProvider)?.id;
      if (me != null) {
        ref.invalidate(userProfileProvider(me));
      }
    } on Object catch (error) {
      if (mounted) {
        showAppSnackBar(context, problemMessage(l10n, error), isError: true);
      }
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  Future<void> _block() async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await showConfirmDialog(
      context,
      message: l10n.socialBlockConfirm(_p.visibleName),
      confirmLabel: l10n.socialBlock,
      destructive: true,
    );
    if (!confirmed || !mounted) {
      return;
    }
    try {
      await ref.read(socialGraphRepositoryProvider).block(_p.id);
      ref.read(sessionBlockedUsersProvider.notifier).set(_p.id, blocked: true);
      ref
        ..invalidate(feedPagerProvider)
        ..invalidate(blockedUsersPagerProvider)
        ..invalidate(followListPagerProvider);
      if (mounted) {
        showAppSnackBar(context, l10n.socialBlockedDone);
      }
    } on Object catch (error) {
      if (mounted) {
        showAppSnackBar(context, problemMessage(l10n, error), isError: true);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final p = _p;
    final summary = p.contentVisible
        ? ref.watch(journalSummaryProvider(p.id))
        : null;
    // A 404 on a reload hides the totals loaded before, like the inventory.
    final totals = summary == null || isHiddenJournal(p.id, summary.error)
        ? null
        : summary.value?.totals;
    final status = p.viewerFollowStatus;
    final followButton = switch (status) {
      null => PrimaryButton(
        key: const ValueKey('userProfile.follow'),
        label: l10n.socialFollow,
        icon: Icons.person_add_alt_1_rounded,
        isLoading: _busy,
        onPressed: _busy ? null : _toggleFollow,
      ),
      FollowStatus.pending => SecondaryButton(
        key: const ValueKey('userProfile.follow'),
        label: l10n.socialRequested,
        icon: Icons.schedule_rounded,
        isLoading: _busy,
        onPressed: _busy ? null : _toggleFollow,
      ),
      _ => SecondaryButton(
        key: const ValueKey('userProfile.follow'),
        label: l10n.socialFollowingState,
        icon: Icons.check_rounded,
        isLoading: _busy,
        onPressed: _busy ? null : _toggleFollow,
      ),
    };
    final header = ProfileHeader(
      keyPrefix: 'userProfile',
      name: p.visibleName,
      username: p.username,
      avatarUrl: p.avatarUrl,
      profile: p,
      totals: totals,
      listsOpen: p.contentVisible,
      actions: [
        followButton,
        SecondaryButton(
          key: const ValueKey('userProfile.message'),
          label: l10n.socialMessage,
          icon: Icons.chat_bubble_outline_rounded,
          onPressed: () => context.push(AppRoutes.conversationWithUser(p.id)),
        ),
        if (p.followsViewer)
          InfoChip(
            key: const ValueKey('userProfile.followsYou'),
            label: l10n.socialFollowsYou,
          ),
      ],
    );
    final menu = PopupMenuButton<String>(
      key: const ValueKey('userProfile.menu'),
      tooltip: l10n.socialMenuTooltip,
      onSelected: (value) {
        if (value == 'block') {
          unawaited(_block());
        } else {
          unawaited(showReportSheet(context, ReportTarget.user(p.id)));
        }
      },
      itemBuilder: (context) => [
        PopupMenuItem(
          key: const ValueKey('userProfile.block'),
          value: 'block',
          child: Text(l10n.socialBlock),
        ),
        PopupMenuItem(
          key: const ValueKey('userProfile.report'),
          value: 'report',
          child: Text(l10n.socialReport),
        ),
      ],
    );
    final appBar = AppBar(title: Text('@${p.username}'), actions: [menu]);
    if (!p.contentVisible) {
      return Scaffold(
        key: const ValueKey('userProfile.screen'),
        appBar: appBar,
        body: ListView(
          children: [
            header,
            Padding(
              key: const ValueKey('userProfile.private'),
              padding: const EdgeInsets.all(CircuifSpacing.lg),
              child: Row(
                children: [
                  const Icon(Icons.lock_outline_rounded),
                  const SizedBox(width: CircuifSpacing.md),
                  Expanded(child: Text(l10n.socialPrivateProfile)),
                ],
              ),
            ),
          ],
        ),
      );
    }
    final tabs = [
      Tab(
        key: const ValueKey('userProfile.tab.posts'),
        text: l10n.socialTabPosts,
      ),
      Tab(
        key: const ValueKey('userProfile.tab.journal'),
        text: l10n.socialTabJournal,
      ),
      Tab(
        key: const ValueKey('userProfile.tab.inventory'),
        text: l10n.socialTabInventory,
      ),
      Tab(
        key: const ValueKey('userProfile.tab.badges'),
        text: l10n.socialTabBadges,
      ),
    ];
    return DefaultTabController(
      length: tabs.length,
      child: Scaffold(
        key: const ValueKey('userProfile.screen'),
        appBar: appBar,
        body: NestedScrollView(
          headerSliverBuilder: (context, innerBoxIsScrolled) => [
            SliverToBoxAdapter(child: header),
            SliverPersistentHeader(
              pinned: true,
              delegate: ProfileTabBarDelegate(
                TabBar(isScrollable: true, tabs: tabs),
              ),
            ),
          ],
          body: TabBarView(
            children: [
              ProfilePostsTab(userId: p.id),
              JournalTab(userId: p.id),
              InventoryTab(userId: p.id),
              BadgesTab(userId: p.id),
            ],
          ),
        ),
      ),
    );
  }
}
