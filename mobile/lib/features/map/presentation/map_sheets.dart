/// Bottom sheets of the discovery map: the point card and the legend.
library;

import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/map/domain/map_models.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Shows the card of a tapped point: photo, species, date and "Detay"
/// (opens S09). No location text.
Future<void> showMapPointCard(BuildContext context, MapPointOut point) =>
    showCircuifBottomSheet<void>(
      context,
      builder: (sheetContext) => MapPointCard(
        point: point,
        onDetail: () {
          Navigator.of(sheetContext).pop();
          unawaited(
            context.push(AppRoutes.observationDetail(point.observationId)),
          );
        },
      ),
    );

/// The body of the point card.
class MapPointCard extends StatelessWidget {
  /// Creates the card.
  const MapPointCard({super.key, required this.point, required this.onDetail});

  /// The tapped point.
  final MapPointOut point;

  /// Opens the observation detail.
  final VoidCallback onDetail;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final species = point.species;
    return SafeArea(
      top: false,
      child: Padding(
        key: const ValueKey('map.pointCard'),
        padding: const EdgeInsets.only(
          top: CircuifSpacing.lg,
          bottom: CircuifSpacing.lg,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            RemoteImage(
              url: point.media.displayUrl ?? point.media.thumbUrl,
              height: 180,
              borderRadius: CircuifRadii.mdAll,
              categoryCode: species.categoryCode,
              semanticLabel: species.displayName,
            ),
            const SizedBox(height: CircuifSpacing.md),
            Text(species.displayName, style: theme.textTheme.titleMedium),
            if (species.commonNameTr != null)
              ScientificName(
                species.scientificName,
                style: theme.textTheme.bodyMedium,
              ),
            const SizedBox(height: CircuifSpacing.xs),
            Text(
              l10n.mapPointObservedOn(formatAbsoluteDate(point.observedAt)),
              style: theme.textTheme.bodySmall,
            ),
            if (point.isArea) ...[
              const SizedBox(height: CircuifSpacing.xs),
              Row(
                children: [
                  Icon(
                    Icons.blur_circular_rounded,
                    size: 18,
                    color: theme.colorScheme.primary,
                  ),
                  const SizedBox(width: CircuifSpacing.xs),
                  Text(
                    l10n.mapApproximateArea,
                    style: theme.textTheme.bodySmall,
                  ),
                ],
              ),
            ],
            const SizedBox(height: CircuifSpacing.lg),
            PrimaryButton(
              key: const ValueKey('map.pointCard.detail'),
              label: l10n.mapPointDetail,
              onPressed: onDetail,
              expand: true,
            ),
          ],
        ),
      ),
    );
  }
}

/// Shows the legend of the map layers.
Future<void> showMapLegend(BuildContext context) =>
    showCircuifBottomSheet<void>(
      context,
      builder: (context) => const MapLegend(),
    );

/// The legend: heatmap gradient, point, area and cluster symbols, and the
/// sensitive-species rule.
class MapLegend extends StatelessWidget {
  /// Creates the legend.
  const MapLegend({super.key});

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final colors = CircuifColors.of(context);
    Widget row(Widget symbol, String text) => Padding(
      padding: const EdgeInsets.symmetric(vertical: CircuifSpacing.xs),
      child: Row(
        children: [
          SizedBox(width: 40, child: Center(child: symbol)),
          const SizedBox(width: CircuifSpacing.md),
          Expanded(child: Text(text, style: theme.textTheme.bodyMedium)),
        ],
      ),
    );
    return SafeArea(
      top: false,
      child: SingleChildScrollView(
        key: const ValueKey('map.legend'),
        padding: const EdgeInsets.symmetric(vertical: CircuifSpacing.lg),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(l10n.mapLegendTitle, style: theme.textTheme.titleMedium),
            const SizedBox(height: CircuifSpacing.md),
            Text(l10n.mapLegendHeatmap, style: theme.textTheme.bodyMedium),
            const SizedBox(height: CircuifSpacing.xs),
            Container(
              height: 14,
              decoration: BoxDecoration(
                borderRadius: CircuifRadii.pillAll,
                gradient: LinearGradient(
                  colors: [
                    colors.heatmapFill(0),
                    colors.heatmapFill(0.5),
                    colors.heatmapFill(1),
                  ],
                ),
              ),
            ),
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Text(l10n.mapLegendLow, style: theme.textTheme.labelSmall),
                Text(l10n.mapLegendHigh, style: theme.textTheme.labelSmall),
              ],
            ),
            const SizedBox(height: CircuifSpacing.sm),
            row(
              Container(
                width: 28,
                height: 28,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: colors.markerRingInner,
                  border: Border.all(color: colors.markerRingOuter, width: 3),
                ),
              ),
              l10n.mapLegendPoint,
            ),
            row(
              Container(
                width: 30,
                height: 30,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: colors.cellFill,
                  border: Border.all(color: colors.cellStroke, width: 1.5),
                ),
              ),
              l10n.mapLegendArea,
            ),
            row(
              Container(
                width: 30,
                height: 30,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: theme.colorScheme.primary,
                ),
                child: Text(
                  '12',
                  style: theme.textTheme.labelSmall?.copyWith(
                    color: theme.colorScheme.onPrimary,
                  ),
                ),
              ),
              l10n.mapLegendCluster,
            ),
            const SizedBox(height: CircuifSpacing.sm),
            row(
              Icon(Icons.shield_outlined, color: theme.colorScheme.primary),
              l10n.mapLegendSensitive,
            ),
            row(
              Icon(Icons.hexagon_outlined, color: theme.colorScheme.primary),
              l10n.mapLegendCells,
            ),
          ],
        ),
      ),
    );
  }
}
