/// Raster tiles and attribution for the small maps of the capture and
/// observation screens.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

/// Whether map tiles are loaded. Tests override it with `false` so no
/// tile request leaves the test.
final observationMapTilesEnabledProvider = Provider<bool>((ref) => true);

/// The tile layer of `MAP_TILE_URL`, or nothing when tiles are disabled.
class ObservationTileLayer extends ConsumerWidget {
  /// Creates the layer.
  const ObservationTileLayer({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (!ref.watch(observationMapTilesEnabledProvider)) {
      return const SizedBox.shrink();
    }
    return TileLayer(
      urlTemplate: Env.mapTileUrl,
      userAgentPackageName: 'org.circuif.circuif',
    );
  }
}

/// Tile attribution in the bottom-right corner; tapping opens
/// `MAP_TILE_ATTRIBUTION_URL`.
class MapAttributionLabel extends StatelessWidget {
  /// Creates the label.
  const MapAttributionLabel({super.key});

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final text = Env.mapTileAttribution.isEmpty
        ? l10n.captureMapAttribution
        : Env.mapTileAttribution;
    final scheme = Theme.of(context).colorScheme;
    return Align(
      alignment: Alignment.bottomRight,
      child: Material(
        color: scheme.surface.withValues(alpha: 0.85),
        borderRadius: const BorderRadius.only(
          topLeft: Radius.circular(CircuifRadii.xs),
        ),
        child: InkWell(
          onTap: Env.mapTileAttributionUrl.isEmpty
              ? null
              : () => launchUrl(
                  Uri.parse(Env.mapTileAttributionUrl),
                  mode: LaunchMode.externalApplication,
                ),
          child: Padding(
            padding: const EdgeInsets.symmetric(
              horizontal: CircuifSpacing.xs,
              vertical: CircuifSpacing.xxs,
            ),
            child: Text(text, style: Theme.of(context).textTheme.labelSmall),
          ),
        ),
      ),
    );
  }
}
