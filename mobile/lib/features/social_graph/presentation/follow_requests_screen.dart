/// Incoming follow requests.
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

/// `GET /me/follow-requests` with accept and decline per row.
///
/// Keys: `requests.item.<userId>`, `requests.accept.<userId>`,
/// `requests.decline.<userId>`, `requests.empty`.
class FollowRequestsScreen extends ConsumerWidget {
  /// Creates the screen.
  const FollowRequestsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);

    Future<void> answer(FollowRequestOut row, {required bool accept}) async {
      final repo = ref.read(socialGraphRepositoryProvider);
      try {
        if (accept) {
          await repo.acceptRequest(row.user.id);
        } else {
          await repo.declineRequest(row.user.id);
        }
        ref
            .read(followRequestsPagerProvider.notifier)
            .removeWhere((r) => r.user.id == row.user.id);
        final me = ref.read(currentUserProvider)?.id;
        if (me != null) {
          ref.invalidate(userProfileProvider(me));
        }
        if (context.mounted) {
          showAppSnackBar(
            context,
            accept ? l10n.socialRequestAccepted : l10n.socialRequestDeclined,
          );
        }
      } on Object catch (error) {
        if (context.mounted) {
          showAppSnackBar(context, problemMessage(l10n, error), isError: true);
        }
      }
    }

    return Scaffold(
      key: const ValueKey('requests.screen'),
      appBar: AppBar(title: Text(l10n.socialRequestsTitle)),
      body: PagedListView<FollowRequestOut>(
        provider: followRequestsPagerProvider,
        keyPrefix: 'requests',
        separator: const SizedBox.shrink(),
        errorMessage: (context, error) => problemMessage(l10n, error),
        empty: EmptyView(
          key: const ValueKey('requests.empty'),
          icon: Icons.person_add_alt_outlined,
          message: l10n.socialRequestsEmpty,
        ),
        itemBuilder: (context, row) => UserRow(
          key: ValueKey('requests.item.${row.user.id}'),
          user: row.user,
          trailing: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              TertiaryButton(
                key: ValueKey('requests.decline.${row.user.id}'),
                label: l10n.socialDecline,
                onPressed: () => answer(row, accept: false),
              ),
              const SizedBox(width: CircuifSpacing.xs),
              FilledButton(
                key: ValueKey('requests.accept.${row.user.id}'),
                onPressed: () => answer(row, accept: true),
                child: Text(l10n.socialAccept),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
