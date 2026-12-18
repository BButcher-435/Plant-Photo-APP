import 'package:circuif/app/unread_badges.dart';
import 'package:circuif/core/connectivity/connectivity_providers.dart';
import 'package:circuif/core/connectivity/offline_banner_scope.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/messages/application/messages_sync.dart';
import 'package:circuif/features/notifications/application/notifications_badge.dart';
import 'package:circuif/features/upload/presentation/upload_tab_icon.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Index of each tab branch in the shell (order of the bottom navigation).
abstract final class ShellTab {
  static const int feed = 0;
  static const int map = 1;
  static const int capture = 2;
  static const int messages = 3;
  static const int profile = 4;
}

/// S04 home shell: the five tabs with a bottom navigation bar. Each tab
/// keeps its own navigation stack (`StatefulShellRoute.indexedStack`).
///
/// Back on the root of a non-feed tab switches to Akış; back on the Akış
/// root leaves the app.
class HomeShell extends ConsumerWidget {
  /// Creates the shell around [navigationShell].
  const HomeShell({super.key, required this.navigationShell});

  /// The go_router shell state.
  final StatefulNavigationShell navigationShell;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    // Unread badges from shell start: messages sync (w1-messages) and the
    // notifications count (w2-panel), both polling only in the foreground.
    ref
      ..watch(messagesShellSyncProvider)
      ..watch(notificationsShellSyncProvider);
    final messagesUnread = ref.watch(messagesUnreadCountProvider);
    final notificationsUnread = ref.watch(notificationsUnreadCountProvider);
    // The device-offline banner sits above the navigation bar (i-ux).
    final online = ref.watch(onlineProvider);
    final index = navigationShell.currentIndex;

    NavigationDestination destination({
      required String key,
      required IconData icon,
      required IconData selectedIcon,
      required String label,
      int badge = 0,
      String? tooltip,
      bool showsUpload = false,
    }) {
      Widget wrap(IconData data) {
        final icon = CountBadge(
          count: badge,
          badgeKey: badge > 0 ? ValueKey('$key.badge') : null,
          child: Icon(data),
        );
        return showsUpload ? UploadTabIcon(child: icon) : icon;
      }

      return NavigationDestination(
        key: ValueKey(key),
        icon: wrap(icon),
        selectedIcon: wrap(selectedIcon),
        label: label,
        tooltip: tooltip,
      );
    }

    return PopScope(
      canPop: index == ShellTab.feed,
      onPopInvokedWithResult: (didPop, result) {
        if (!didPop && index != ShellTab.feed) {
          navigationShell.goBranch(ShellTab.feed);
        }
      },
      child: Scaffold(
        body: OfflineBannerScope(showing: !online, child: navigationShell),
        bottomNavigationBar: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            if (!online)
              const OfflineBanner(key: ValueKey('shell.offlineBanner')),
            NavigationBar(
              key: const ValueKey('nav.bar'),
              // Reduced motion: the indicator switches instantly.
              animationDuration: MotionPolicy.of(context).reduced
                  ? Duration.zero
                  : null,
              selectedIndex: index,
              onDestinationSelected: (selected) => navigationShell.goBranch(
                selected,
                initialLocation: selected == index,
              ),
              destinations: [
                destination(
                  key: 'nav.feed',
                  icon: Icons.dynamic_feed_outlined,
                  selectedIcon: Icons.dynamic_feed_rounded,
                  label: l10n.commonTabFeed,
                ),
                destination(
                  key: 'nav.map',
                  icon: Icons.map_outlined,
                  selectedIcon: Icons.map_rounded,
                  label: l10n.commonTabMap,
                ),
                destination(
                  key: 'nav.capture',
                  icon: Icons.add_circle_outline_rounded,
                  selectedIcon: Icons.add_circle_rounded,
                  label: l10n.commonTabCapture,
                  tooltip: l10n.commonCaptureSemantics,
                  showsUpload: true,
                ),
                destination(
                  key: 'nav.messages',
                  icon: Icons.chat_bubble_outline_rounded,
                  selectedIcon: Icons.chat_bubble_rounded,
                  label: l10n.commonTabMessages,
                  badge: messagesUnread,
                ),
                destination(
                  key: 'nav.profile',
                  icon: Icons.person_outline_rounded,
                  selectedIcon: Icons.person_rounded,
                  label: l10n.commonTabProfile,
                  badge: notificationsUnread,
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
