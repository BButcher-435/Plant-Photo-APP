/// A user row of the social lists.
library;

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Avatar, name, `@username`, an optional [subtitle] and [trailing]
/// actions. A `null` [user] shows the neutral "Kullanıcı" and is not
/// tappable; otherwise a tap opens the profile.
class UserRow extends StatelessWidget {
  /// Creates the row.
  const UserRow({super.key, required this.user, this.subtitle, this.trailing});

  /// The user.
  final PublicUserOut? user;

  /// Text under the username.
  final String? subtitle;

  /// Actions at the end.
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final u = user;
    final lines = [if (u != null) '@${u.username}', ?subtitle];
    return ListTile(
      contentPadding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.lg),
      leading: UserAvatar(name: u?.visibleName, imageUrl: u?.avatarUrl),
      title: Text(
        u?.visibleName ?? l10n.coreDeletedUser,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
      ),
      subtitle: lines.isEmpty
          ? null
          : Text(
              lines.join(' · '),
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: theme.textTheme.bodySmall,
            ),
      trailing: trailing,
      onTap: u == null ? null : () => context.push(AppRoutes.userProfile(u.id)),
    );
  }
}
