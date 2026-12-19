/// Trailing app bar actions of the tab roots Akış (S05) and Harita (S06)
/// (SCREENS.md S04): the encyclopedia and the notification bell.
library;

import 'package:circuif/app/routes.dart';
import 'package:circuif/app/unread_badges.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Opens the species encyclopedia S10 (`nav.species`).
class NavSpeciesAction extends StatelessWidget {
  /// Creates the action.
  const NavSpeciesAction({super.key = const ValueKey('nav.species')});

  @override
  Widget build(BuildContext context) => IconButton(
    tooltip: AppLocalizations.of(context).commonNavSpecies,
    onPressed: () => context.push(AppRoutes.species),
    icon: const Icon(Icons.menu_book_rounded),
  );
}

/// Opens the notifications S22 (`nav.notifications`) with the unread badge
/// `nav.unreadBadge` (99+ above 99, hidden at 0).
class NavNotificationsAction extends ConsumerWidget {
  /// Creates the action.
  const NavNotificationsAction({
    super.key = const ValueKey('nav.notifications'),
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final unread = ref.watch(notificationsUnreadCountProvider);
    return IconButton(
      tooltip: AppLocalizations.of(context).commonNavNotifications,
      onPressed: () => context.push(AppRoutes.notifications),
      icon: CountBadge(
        count: unread,
        badgeKey: const ValueKey('nav.unreadBadge'),
        child: const Icon(Icons.notifications_none_rounded),
      ),
    );
  }
}
