/// The list alternative of the map (SCREENS.md S06): what the current
/// viewport shows, from the already loaded layers, with no extra request
/// and no coordinates or place names.
library;

import 'package:circuif/app/routes.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/map/application/map_controller.dart';
import 'package:circuif/features/map/domain/map_models.dart';
import 'package:circuif/features/map/presentation/map_layers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// The list of points, clusters and the busiest heatmap cells.
class MapListView extends StatelessWidget {
  /// Creates the list.
  const MapListView({super.key, required this.state, required this.onCluster});

  /// The map state with the loaded layers.
  final MapViewState state;

  /// Shows the map zoomed onto a cluster.
  final ValueChanged<MapClusterOut> onCluster;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final split = splitObservations(state.observations);
    final points = [...split.exact, ...split.areas]
      ..sort((a, b) => b.observedAt.compareTo(a.observedAt));
    final heatmap = state.heatmap;
    final topCells = [...?heatmap?.cells]
      ..sort((a, b) => b.count.compareTo(a.count));
    if (points.isEmpty && split.clusters.isEmpty && topCells.isEmpty) {
      return EmptyView(
        key: const ValueKey('map.list'),
        icon: Icons.map_outlined,
        message: l10n.mapEmpty,
      );
    }
    Widget header(String text) => Padding(
      padding: const EdgeInsets.fromLTRB(
        CircuifSpacing.lg,
        CircuifSpacing.lg,
        CircuifSpacing.lg,
        CircuifSpacing.xs,
      ),
      child: Text(text, style: theme.textTheme.titleSmall),
    );
    return ListView(
      key: const ValueKey('map.list'),
      children: [
        if (heatmap != null && topCells.isNotEmpty)
          ListTile(
            key: const ValueKey('map.list.heatmapSummary'),
            leading: const Icon(Icons.blur_on_rounded),
            title: Text(
              l10n.mapListHeatmapSummary(
                heatmap.cells.length,
                heatmap.totalCount,
              ),
            ),
          ),
        if (points.isNotEmpty) ...[
          header(l10n.mapListPoints),
          for (final point in points)
            ListTile(
              key: ValueKey('map.list.point.${point.observationId}'),
              leading: RemoteImage(
                url: point.media.thumbUrl,
                width: 48,
                height: 48,
                borderRadius: CircuifRadii.smAll,
                categoryCode: point.species.categoryCode,
              ),
              title: Text(point.species.displayName),
              subtitle: Text(
                point.isArea
                    ? '${l10n.mapPointObservedOn(formatAbsoluteDate(point.observedAt))} · ${l10n.mapApproximateArea}'
                    : l10n.mapPointObservedOn(
                        formatAbsoluteDate(point.observedAt),
                      ),
              ),
              onTap: () => context.push(
                AppRoutes.observationDetail(point.observationId),
              ),
            ),
        ],
        if (split.clusters.isNotEmpty) ...[
          header(l10n.mapListClusters),
          for (final cluster in split.clusters)
            ListTile(
              key: ValueKey('map.list.cluster.${cluster.h3}'),
              leading: const Icon(Icons.bubble_chart_outlined),
              title: Text(l10n.mapListCount(cluster.count)),
              trailing: const Icon(Icons.zoom_in_rounded),
              onTap: () => onCluster(cluster),
            ),
        ],
        if (heatmap != null && topCells.isNotEmpty) ...[
          header(l10n.mapListCells),
          for (final cell in topCells.take(10))
            ListTile(
              dense: true,
              leading: const Icon(Icons.circle_outlined, size: 18),
              title: Text(l10n.mapListCount(cell.count)),
            ),
        ],
        const SizedBox(height: CircuifSpacing.xl),
      ],
    );
  }
}
