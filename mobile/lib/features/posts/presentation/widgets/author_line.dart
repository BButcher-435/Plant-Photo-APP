/// Author avatar and name of posts, comments and observation cards.
library;

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Avatar, name and an optional [subtitle]. A `null` [user] (deleted,
/// frozen, banned or blocked account) shows a neutral "Kullanıcı" and is
/// not tappable; otherwise a tap opens the user's profile.
class AuthorLine extends StatelessWidget {
  /// Creates the line.
  const AuthorLine({
    super.key,
    required this.user,
    required this.keyPrefix,
    this.subtitle,
    this.avatarSize = 36,
    this.trailing,
  });

  /// The author.
  final PublicUserOut? user;

  /// Screen prefix of the widget keys.
  final String keyPrefix;

  /// Second line (time, labels).
  final String? subtitle;

  /// Avatar diameter.
  final double avatarSize;

  /// Widget at the end of the row.
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final author = user;
    final name = author?.visibleName ?? l10n.coreDeletedUser;
    final row = Row(
      children: [
        UserAvatar(
          name: author?.visibleName,
          imageUrl: author?.avatarUrl,
          size: avatarSize,
        ),
        const SizedBox(width: CircuifSpacing.sm),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                name,
                style: theme.textTheme.titleSmall,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
              if (subtitle != null)
                Text(
                  subtitle!,
                  style: theme.textTheme.bodySmall,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
            ],
          ),
        ),
        ?trailing,
      ],
    );
    if (author == null) {
      return KeyedSubtree(key: ValueKey('$keyPrefix.author.none'), child: row);
    }
    return InkWell(
      key: ValueKey('$keyPrefix.author.${author.id}'),
      onTap: () => context.push(AppRoutes.userProfile(author.id)),
      child: row,
    );
  }
}
