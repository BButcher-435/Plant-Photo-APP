/// Blocked accounts with unblock.
library;

import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:circuif/features/social_graph/presentation/social_state.dart';
import 'package:circuif/features/social_graph/presentation/user_row.dart';
import 'package:circuif/features/social_graph/social_graph_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// `GET /me/blocks`; "Engeli kaldır" calls `DELETE /users/{user_id}/block`.
///
/// Keys: `blocked.item.<userId>`, `blocked.unblock.<userId>`,
/// `blocked.empty`.
class BlockedUsersScreen extends ConsumerWidget {
  /// Creates the screen.
  const BlockedUsersScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);

    Future<void> unblock(BlockedUserOut row) async {
      try {
        await ref.read(socialGraphRepositoryProvider).unblock(row.userId);
        ref
            .read(blockedUsersPagerProvider.notifier)
            .removeWhere((r) => r.userId == row.userId);
        ref
            .read(sessionBlockedUsersProvider.notifier)
            .set(row.userId, blocked: false);
        ref.invalidate(userProfileProvider(row.userId));
        if (context.mounted) {
          showAppSnackBar(context, l10n.socialUnblockedDone);
        }
      } on Object catch (error) {
        if (context.mounted) {
          showAppSnackBar(context, problemMessage(l10n, error), isError: true);
        }
      }
    }

    return Scaffold(
      key: const ValueKey('blocked.screen'),
      appBar: AppBar(title: Text(l10n.socialBlockedTitle)),
      body: PagedListView<BlockedUserOut>(
        provider: blockedUsersPagerProvider,
        keyPrefix: 'blocked',
        separator: const SizedBox.shrink(),
        errorMessage: (context, error) => problemMessage(l10n, error),
        empty: EmptyView(
          key: const ValueKey('blocked.empty'),
          icon: Icons.block_rounded,
          message: l10n.socialBlockedEmpty,
        ),
        itemBuilder: (context, row) => UserRow(
          key: ValueKey('blocked.item.${row.userId}'),
          user: row.user,
          subtitle: l10n.socialBlockedSince(formatAbsoluteDate(row.blockedAt)),
          trailing: TertiaryButton(
            key: ValueKey('blocked.unblock.${row.userId}'),
            label: l10n.socialUnblock,
            onPressed: () => unblock(row),
          ),
        ),
      ),
    );
  }
}
