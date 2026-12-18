/// Cards and rows shared by the hub screens.
library;

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/presentation/hub_labels.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// A cover image of a contest or event; nothing when [url] is `null`.
class HubCover extends StatelessWidget {
  /// Creates the cover.
  const HubCover({super.key, required this.url, this.height = 140});

  /// `cover_url`.
  final String? url;

  /// Height of the image.
  final double height;

  @override
  Widget build(BuildContext context) {
    if (url == null) {
      return const SizedBox.shrink();
    }
    return Padding(
      padding: const EdgeInsets.only(bottom: CircuifSpacing.md),
      child: RemoteImage(
        url: url,
        height: height,
        width: double.infinity,
        borderRadius: CircuifRadii.mdAll,
      ),
    );
  }
}

/// The status chip of a contest.
class ContestStatusChip extends StatelessWidget {
  /// Creates the chip.
  const ContestStatusChip({super.key, required this.status});

  /// The status.
  final ContestStatus status;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final active = status == ContestStatus.active;
    return InfoChip(
      label: contestStatusLabel(l10n, status),
      icon: active ? Icons.play_circle_outline_rounded : null,
      foreground: active ? scheme.primary : null,
    );
  }
}

/// A contest card of S15 (`hub.contest.<slug>`).
class ContestCard extends ConsumerWidget {
  /// Creates the card.
  const ContestCard({super.key, required this.contest});

  /// The contest.
  final ContestOut contest;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final now = ref.watch(clockProvider).now();
    final prize = contest.prizeBadge;
    return CircuifCard(
      key: ValueKey('hub.contest.${contest.slug}'),
      onTap: () => context.push(AppRoutes.contestDetail(contest.slug)),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          HubCover(url: contest.coverUrl),
          Row(
            children: [
              Expanded(
                child: Text(contest.title, style: theme.textTheme.titleMedium),
              ),
              if (prize != null)
                Padding(
                  padding: const EdgeInsets.only(left: CircuifSpacing.sm),
                  child: Icon(
                    Icons.emoji_events_rounded,
                    color: theme.colorScheme.tertiary,
                    semanticLabel: prize.nameTr,
                  ),
                ),
            ],
          ),
          const SizedBox(height: CircuifSpacing.sm),
          Wrap(
            spacing: CircuifSpacing.sm,
            runSpacing: CircuifSpacing.xs,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              ContestStatusChip(status: contest.status),
              Text(
                contestTimePhrase(l10n, contest, now, formatAbsoluteDate),
                style: theme.textTheme.bodySmall,
              ),
            ],
          ),
          const SizedBox(height: CircuifSpacing.sm),
          Text(
            [
              l10n.hubParticipants(contest.participantCount),
              ?contest.regionName,
            ].join(' · '),
            style: theme.textTheme.bodySmall,
          ),
          if (contest.endemicOnly) ...[
            const SizedBox(height: CircuifSpacing.xs),
            Text(l10n.hubEndemicOnly, style: theme.textTheme.bodySmall),
          ],
        ],
      ),
    );
  }
}

/// An event card of S15 (`hub.event.<slug>`).
class EventCard extends StatelessWidget {
  /// Creates the card.
  const EventCard({super.key, required this.event});

  /// The event.
  final EventOut event;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final cancelled = event.status == EventStatus.cancelled;
    return CircuifCard(
      key: ValueKey('hub.event.${event.slug}'),
      onTap: () => context.push(AppRoutes.eventDetail(event.slug)),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          HubCover(url: event.coverUrl),
          Text(
            event.title,
            style: theme.textTheme.titleMedium?.copyWith(
              decoration: cancelled ? TextDecoration.lineThrough : null,
            ),
          ),
          const SizedBox(height: CircuifSpacing.sm),
          Wrap(
            spacing: CircuifSpacing.sm,
            runSpacing: CircuifSpacing.xs,
            children: [
              InfoChip(label: eventKindLabel(l10n, event.kind)),
              EventStatusChip(status: event.status),
            ],
          ),
          const SizedBox(height: CircuifSpacing.sm),
          Text(eventDateRange(l10n, event), style: theme.textTheme.bodySmall),
          if (event.locationName != null) ...[
            const SizedBox(height: CircuifSpacing.xs),
            Row(
              children: [
                const Icon(Icons.place_outlined, size: 16),
                const SizedBox(width: CircuifSpacing.xs),
                Expanded(
                  child: Text(
                    event.locationName!,
                    style: theme.textTheme.bodySmall,
                  ),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

/// The date range of an event in local time.
String eventDateRange(AppLocalizations l10n, EventOut event) =>
    l10n.hubDateRange(
      formatAbsoluteDateTime(event.startsAt.toLocal()),
      formatAbsoluteDateTime(event.endsAt.toLocal()),
    );

/// The status chip of an event (`cancelled` struck through).
class EventStatusChip extends StatelessWidget {
  /// Creates the chip.
  const EventStatusChip({super.key, required this.status});

  /// The status.
  final EventStatus status;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    return InfoChip(
      label: eventStatusLabel(l10n, status),
      foreground: status == EventStatus.cancelled ? scheme.error : null,
    );
  }
}

/// An announcement row of S15 (`hub.announcement.<id>`).
class AnnouncementTile extends StatelessWidget {
  /// Creates the row.
  const AnnouncementTile({super.key, required this.announcement});

  /// The announcement.
  final AnnouncementOut announcement;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final a = announcement;
    return CircuifCard(
      key: ValueKey('hub.announcement.${a.id}'),
      onTap: () => context.push(AppRoutes.announcementDetail(a.id), extra: a),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              if (a.isPinned)
                Padding(
                  padding: const EdgeInsets.only(right: CircuifSpacing.sm),
                  child: Icon(
                    Icons.push_pin_rounded,
                    key: ValueKey('hub.announcement.pin.${a.id}'),
                    size: 18,
                    color: theme.colorScheme.primary,
                    semanticLabel: l10n.hubPinned,
                  ),
                ),
              InfoChip(label: announcementKindLabel(l10n, a.kind)),
              const Spacer(),
              Text(
                formatAbsoluteDate(a.publishedAt.toLocal()),
                style: theme.textTheme.bodySmall,
              ),
            ],
          ),
          const SizedBox(height: CircuifSpacing.sm),
          Text(a.title, style: theme.textTheme.titleMedium),
          const SizedBox(height: CircuifSpacing.xs),
          Text(
            a.body,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: theme.textTheme.bodyMedium,
          ),
        ],
      ),
    );
  }
}

/// A participant: avatar and name opening the profile; `null` shows the
/// neutral "Gizli katılımcı" and is not tappable.
class HubUserChip extends StatelessWidget {
  /// Creates the chip.
  const HubUserChip({super.key, required this.user});

  /// The participant.
  final PublicUserOut? user;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final u = user;
    final name = u?.visibleName ?? l10n.hubHiddenParticipant;
    final row = Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        UserAvatar(name: u?.visibleName, imageUrl: u?.avatarUrl, size: 32),
        const SizedBox(width: CircuifSpacing.sm),
        Flexible(child: Text(name, overflow: TextOverflow.ellipsis)),
      ],
    );
    if (u == null) {
      return row;
    }
    return InkWell(
      onTap: () => context.push(AppRoutes.userProfile(u.id)),
      borderRadius: CircuifRadii.smAll,
      child: row,
    );
  }
}
