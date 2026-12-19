/// Header of the own and other users' profiles.
library;

import 'package:circuif/app/routes.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/profile/domain/profile_models.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Avatar, names, role chip, bio, location label, post/follower/following
/// counts (follower and following open their lists when [listsOpen]) and
/// the journal totals.
///
/// Keys: `<keyPrefix>.header`, `<keyPrefix>.followers`,
/// `<keyPrefix>.following`, `<keyPrefix>.totals`.
class ProfileHeader extends StatelessWidget {
  /// Creates the header.
  const ProfileHeader({
    super.key,
    required this.keyPrefix,
    required this.name,
    required this.username,
    this.avatarUrl,
    this.profile,
    this.roleLabel,
    this.totals,
    this.listsOpen = true,
    this.actions = const [],
  });

  /// Screen prefix of the widget keys.
  final String keyPrefix;

  /// Display name (or username).
  final String name;

  /// Username without `@`.
  final String username;

  /// Avatar URL.
  final String? avatarUrl;

  /// The loaded profile (counts, bio); `null` while loading.
  final ProfileOut? profile;

  /// "Uzman" or "Moderatör".
  final String? roleLabel;

  /// Journal totals, when visible.
  final JournalTotalsOut? totals;

  /// Whether follower and following counts open the lists.
  final bool listsOpen;

  /// Buttons under the header.
  final List<Widget> actions;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final p = profile;
    final bio = p?.bio;
    final location = p?.locationLabel;
    Widget count(String key, int? value, String label, String? route) {
      final child = Padding(
        padding: const EdgeInsets.symmetric(
          horizontal: CircuifSpacing.md,
          vertical: CircuifSpacing.xs,
        ),
        child: Column(
          children: [
            Text(value?.toString() ?? '-', style: theme.textTheme.titleMedium),
            Text(label, style: theme.textTheme.bodySmall),
          ],
        ),
      );
      return InkWell(
        key: ValueKey('$keyPrefix.$key'),
        borderRadius: BorderRadius.circular(CircuifRadii.md),
        onTap: route == null || !listsOpen ? null : () => context.push(route),
        child: child,
      );
    }

    final t = totals;
    return Padding(
      key: ValueKey('$keyPrefix.header'),
      padding: const EdgeInsets.all(CircuifSpacing.lg),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              UserAvatar(name: name, imageUrl: avatarUrl, size: 72),
              const SizedBox(width: CircuifSpacing.lg),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(name, style: theme.textTheme.titleLarge),
                    Text('@$username', style: theme.textTheme.bodyMedium),
                    if (roleLabel != null) ...[
                      const SizedBox(height: CircuifSpacing.xs),
                      InfoChip(
                        label: roleLabel!,
                        icon: Icons.verified_rounded,
                        foreground: CircuifColors.of(context).emerald,
                      ),
                    ],
                  ],
                ),
              ),
            ],
          ),
          if (bio != null && bio.trim().isNotEmpty) ...[
            const SizedBox(height: CircuifSpacing.md),
            Text(bio, style: theme.textTheme.bodyMedium),
          ],
          if (location != null && location.trim().isNotEmpty) ...[
            const SizedBox(height: CircuifSpacing.xs),
            Row(
              children: [
                const Icon(Icons.place_outlined, size: 16),
                const SizedBox(width: CircuifSpacing.xs),
                Expanded(
                  child: Text(location, style: theme.textTheme.bodySmall),
                ),
              ],
            ),
          ],
          const SizedBox(height: CircuifSpacing.md),
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceAround,
            children: [
              count('posts', p?.postCount, l10n.socialProfilePosts, null),
              count(
                'followers',
                p?.followerCount,
                l10n.socialProfileFollowers,
                p == null ? null : AppRoutes.followers(p.id),
              ),
              count(
                'following',
                p?.followingCount,
                l10n.socialProfileFollowing,
                p == null ? null : AppRoutes.following(p.id),
              ),
            ],
          ),
          if (t != null) ...[
            const SizedBox(height: CircuifSpacing.sm),
            Wrap(
              key: ValueKey('$keyPrefix.totals'),
              spacing: CircuifSpacing.sm,
              runSpacing: CircuifSpacing.xs,
              children: [
                InfoChip(label: l10n.socialTotalsObservations(t.observations)),
                InfoChip(label: l10n.socialTotalsSpecies(t.uniqueSpecies)),
                InfoChip(label: l10n.socialTotalsFirst(t.firstSightings)),
                InfoChip(label: l10n.socialTotalsEndemic(t.endemicSpecies)),
              ],
            ),
          ],
          if (actions.isNotEmpty) ...[
            const SizedBox(height: CircuifSpacing.md),
            Wrap(
              spacing: CircuifSpacing.sm,
              runSpacing: CircuifSpacing.sm,
              children: actions,
            ),
          ],
        ],
      ),
    );
  }
}
