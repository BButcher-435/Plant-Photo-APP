import 'package:circuif/app/routes.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/hub_providers.dart';
import 'package:circuif/features/hub/presentation/hub_labels.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// S18 the caller's entries in a contest. Locations are never shown.
class ContestEntriesScreen extends StatelessWidget {
  /// Creates the screen for [slug].
  const ContestEntriesScreen({super.key, required this.slug});

  /// Contest slug.
  final String slug;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Scaffold(
      key: const ValueKey('entries.screen'),
      appBar: AppBar(title: Text(l10n.hubEntriesTitle)),
      body: PagedListView<ContestEntryOut>(
        provider: contestEntriesProvider(slug),
        keyPrefix: 'entries',
        padding: const EdgeInsets.all(CircuifSpacing.lg),
        errorMessage: (context, error) => hubErrorMessage(l10n, error),
        empty: EmptyView(
          icon: Icons.photo_library_outlined,
          message: l10n.hubEntriesEmpty,
        ),
        itemBuilder: (context, entry) => _EntryRow(entry: entry),
      ),
    );
  }
}

class _EntryRow extends StatelessWidget {
  const _EntryRow({required this.entry});

  final ContestEntryOut entry;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final observation = entry.observation;
    final scheme = theme.colorScheme;
    final statusColor = switch (entry.status) {
      EntryStatus.counted => scheme.primary,
      EntryStatus.disqualified => scheme.error,
      EntryStatus.pending || EntryStatus.unknown => null,
    };
    return CircuifCard(
      key: ValueKey('entries.item.${entry.observationId}'),
      onTap: observation == null
          ? null
          : () => context.push(AppRoutes.observationDetail(observation.id)),
      child: Row(
        children: [
          if (observation != null)
            RemoteImage(
              url: observation.media.thumbUrl,
              width: 64,
              height: 64,
              borderRadius: CircuifRadii.smAll,
              categoryCode: observation.categoryCode,
            )
          else
            const SizedBox(
              width: 64,
              height: 64,
              child: Icon(Icons.image_not_supported_outlined),
            ),
          const SizedBox(width: CircuifSpacing.md),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  observation == null
                      ? l10n.hubEntryGone
                      : (observation.species?.displayName ??
                            l10n.hubUnknownSpecies),
                  style: theme.textTheme.titleSmall,
                ),
                if (observation != null)
                  Text(
                    l10n.hubObservedOn(
                      formatAbsoluteDate(observation.observedAt.toLocal()),
                    ),
                    style: theme.textTheme.bodySmall,
                  ),
                const SizedBox(height: CircuifSpacing.xs),
                Wrap(
                  spacing: CircuifSpacing.sm,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    InfoChip(
                      key: ValueKey('entries.status.${entry.observationId}'),
                      label: entryStatusLabel(l10n, entry.status),
                      foreground: statusColor,
                    ),
                    if (entry.status == EntryStatus.counted)
                      Text(
                        l10n.hubEntryPoints(formatScore(entry.points)),
                        key: ValueKey('entries.points.${entry.observationId}'),
                        style: theme.textTheme.labelLarge,
                      ),
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
