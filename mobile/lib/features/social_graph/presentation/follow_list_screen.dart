/// Followers and following lists.
library;

import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:circuif/features/social_graph/presentation/social_state.dart';
import 'package:circuif/features/social_graph/presentation/user_row.dart';
import 'package:circuif/features/social_graph/social_graph_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// Followers ([followers] true) or followed accounts of [userId]. On the
/// caller's own followers list every row offers "Çıkar"
/// (`DELETE /me/followers/{user_id}`, confirmed).
///
/// Keys: `follows.<item>.<userId>`, `follows.remove.<userId>`.
class FollowListScreen extends ConsumerWidget {
  /// Creates the screen.
  const FollowListScreen({
    super.key,
    required this.userId,
    required this.followers,
  });

  /// Whose list.
  final String userId;

  /// Followers (true) or following (false).
  final bool followers;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final provider = followListPagerProvider((
      userId: userId,
      followers: followers,
    ));
    final own = ref.watch(currentUserProvider)?.id == userId;

    Future<void> remove(FollowUserOut row) async {
      final confirmed = await showConfirmDialog(
        context,
        message: l10n.socialRemoveFollowerConfirm(row.user.visibleName),
        confirmLabel: l10n.socialRemoveFollower,
        destructive: true,
      );
      if (!confirmed || !context.mounted) {
        return;
      }
      try {
        await ref
            .read(socialGraphRepositoryProvider)
            .removeFollower(row.user.id);
        ref
            .read(provider.notifier)
            .removeWhere((r) => r.user.id == row.user.id);
        ref.invalidate(userProfileProvider(userId));
        if (context.mounted) {
          showAppSnackBar(context, l10n.socialFollowerRemoved);
        }
      } on Object catch (error) {
        if (context.mounted) {
          showAppSnackBar(context, problemMessage(l10n, error), isError: true);
        }
      }
    }

    return Scaffold(
      key: ValueKey(followers ? 'followers.screen' : 'following.screen'),
      appBar: AppBar(
        title: Text(
          followers ? l10n.socialFollowersTitle : l10n.socialFollowingTitle,
        ),
      ),
      body: PagedListView<FollowUserOut>(
        provider: provider,
        keyPrefix: 'follows',
        separator: const SizedBox.shrink(),
        errorMessage: (context, error) => problemMessage(l10n, error),
        empty: EmptyView(
          key: const ValueKey('follows.empty'),
          icon: Icons.people_outline_rounded,
          message: followers
              ? l10n.socialFollowersEmpty
              : l10n.socialFollowingEmpty,
        ),
        itemBuilder: (context, row) => UserRow(
          key: ValueKey('follows.item.${row.user.id}'),
          user: row.user,
          trailing: own && followers
              ? TertiaryButton(
                  key: ValueKey('follows.remove.${row.user.id}'),
                  label: l10n.socialRemoveFollower,
                  onPressed: () => remove(row),
                )
              : null,
        ),
      ),
    );
  }
}
