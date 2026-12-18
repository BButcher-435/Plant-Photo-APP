/// Entry point for other screens that open the map with a species filter
/// (S11 "Haritada göster").
library;

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/features/map/application/map_controller.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Switches to the "Harita" tab filtered to [species] and fitted to
/// Turkey. A location-sensitive, endemic or protected species is shown in
/// the heatmap only.
void showSpeciesOnMap(
  BuildContext context,
  WidgetRef ref,
  SpeciesSummary species,
) {
  ref
      .read(mapControllerProvider.notifier)
      .showSpecies(MapSpeciesFilter.fromSummary(species));
  context.go(AppRoutes.map);
}
