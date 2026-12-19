import 'package:circuif/app/photo_viewer_screen.dart';
import 'package:circuif/app/routes.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/hub_providers.dart';
import 'package:circuif/features/hub/presentation/hub_labels.dart';
import 'package:circuif/features/hub/presentation/widgets/hub_widgets.dart';
import 'package:circuif/features/observations/presentation/map_tiles.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:latlong2/latlong.dart';
import 'package:material_ui/material_ui.dart';

/// S20 community event detail: dates, place name, description, linked
/// contest, winners and the archive gallery. The meeting point is never
/// shown as numbers; only `location_name` is shown as text.
class EventDetailScreen extends ConsumerWidget {
  /// Creates the screen for [slug].
  const EventDetailScreen({super.key, required this.slug});

  /// Event slug.
  final String slug;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final async = ref.watch(eventDetailProvider(slug));
    return Scaffold(
      key: const ValueKey('event.screen'),
      appBar: AppBar(
        title: Text(async.value?.event.title ?? l10n.hubEventTitle),
      ),
      body: async.when(
        data: (detail) => _EventBody(detail: detail),
        loading: () => const LoadingView(key: ValueKey('event.loading')),
        error: (error, _) => ErrorView(
          key: const ValueKey('event.error'),
          retryKey: const ValueKey('event.error.retry'),
          message: hubErrorMessage(l10n, error),
          onRetry: () => ref.invalidate(eventDetailProvider(slug)),
        ),
      ),
    );
  }
}

class _EventBody extends StatelessWidget {
  const _EventBody({required this.detail});

  final EventDetailOut detail;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final event = detail.event;
    final contest = event.contest;
    final winners = detail.winnersSummary;
    final gallery = detail.gallery;
    final cancelled = event.status == EventStatus.cancelled;
    return ListView(
      key: const ValueKey('event.list'),
      padding: const EdgeInsets.all(CircuifSpacing.lg),
      children: [
        HubCover(url: event.coverUrl, height: 180),
        Text(
          event.title,
          style: theme.textTheme.titleLarge?.copyWith(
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
        Text(eventDateRange(l10n, event)),
        if (event.locationName != null) ...[
          const SizedBox(height: CircuifSpacing.xs),
          Row(
            key: const ValueKey('event.place'),
            children: [
              const Icon(Icons.place_outlined, size: 18),
              const SizedBox(width: CircuifSpacing.xs),
              Expanded(child: Text(event.locationName!)),
            ],
          ),
        ],
        if (event.meetingPoint != null) ...[
          const SizedBox(height: CircuifSpacing.sm),
          _MeetingPointMap(point: event.meetingPoint!),
        ],
        if (detail.description != null) ...[
          const SizedBox(height: CircuifSpacing.lg),
          Text(detail.description!),
        ],
        if (contest != null) ...[
          const SizedBox(height: CircuifSpacing.lg),
          CircuifCard(
            key: const ValueKey('event.contest'),
            onTap: () => context.push(AppRoutes.contestDetail(contest.slug)),
            child: Row(
              children: [
                const Icon(Icons.emoji_events_outlined),
                const SizedBox(width: CircuifSpacing.md),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        l10n.hubLinkedContest,
                        style: theme.textTheme.labelMedium,
                      ),
                      Text(contest.title, style: theme.textTheme.titleMedium),
                    ],
                  ),
                ),
                ContestStatusChip(status: contest.status),
              ],
            ),
          ),
        ],
        if (winners != null) ...[
          const SizedBox(height: CircuifSpacing.lg),
          Column(
            key: const ValueKey('event.winners'),
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(l10n.hubWinnersTitle, style: theme.textTheme.titleMedium),
              const SizedBox(height: CircuifSpacing.sm),
              for (final w in winners.winners)
                Padding(
                  padding: const EdgeInsets.only(bottom: CircuifSpacing.sm),
                  child: Row(
                    children: [
                      SizedBox(
                        width: 32,
                        child: Text(
                          '${w.rank}',
                          style: theme.textTheme.titleMedium,
                        ),
                      ),
                      Expanded(child: HubUserChip(user: w.user)),
                      Text(l10n.hubPoints(formatScore(w.score))),
                    ],
                  ),
                ),
            ],
          ),
        ],
        if (gallery.isNotEmpty) ...[
          const SizedBox(height: CircuifSpacing.lg),
          Text(l10n.hubGalleryTitle, style: theme.textTheme.titleMedium),
          const SizedBox(height: CircuifSpacing.sm),
          GridView.count(
            key: const ValueKey('event.gallery'),
            crossAxisCount: 3,
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            mainAxisSpacing: CircuifSpacing.xs,
            crossAxisSpacing: CircuifSpacing.xs,
            children: [
              for (var i = 0; i < gallery.length; i++)
                GestureDetector(
                  key: ValueKey('event.gallery.$i'),
                  onTap: () => context.push(
                    AppRoutes.photo,
                    extra: PhotoViewerArgs(
                      urls: [for (final g in gallery) g.media.displayUrl],
                      initialIndex: i,
                    ),
                  ),
                  child: RemoteImage(
                    url: gallery[i].media.thumbUrl,
                    borderRadius: CircuifRadii.smAll,
                    semanticLabel: gallery[i].caption,
                  ),
                ),
            ],
          ),
        ],
      ],
    );
  }
}

/// A small non-interactive map at zoom 13 with a marker at the organisers'
/// meeting point (a public place, not an observation). No coordinates as
/// text and no directions action (TASK.md P8).
class _MeetingPointMap extends StatelessWidget {
  const _MeetingPointMap({required this.point});

  final MeetingPointOut point;

  @override
  Widget build(BuildContext context) {
    final center = LatLng(point.latitude, point.longitude);
    final color = Theme.of(context).colorScheme.primary;
    return ClipRRect(
      key: const ValueKey('event.meetingPoint'),
      borderRadius: CircuifRadii.mdAll,
      child: SizedBox(
        height: 160,
        child: Stack(
          children: [
            FlutterMap(
              options: MapOptions(
                initialCenter: center,
                initialZoom: 13,
                interactionOptions: const InteractionOptions(
                  flags: InteractiveFlag.none,
                ),
              ),
              children: [
                const ObservationTileLayer(),
                MarkerLayer(
                  markers: [
                    Marker(
                      point: center,
                      width: 36,
                      height: 36,
                      alignment: Alignment.topCenter,
                      child: Icon(
                        Icons.location_on_rounded,
                        color: color,
                        size: 36,
                      ),
                    ),
                  ],
                ),
              ],
            ),
            const MapAttributionLabel(),
          ],
        ),
      ),
    );
  }
}
