/// Filters of the discovery map: layer toggles, species, month and
/// category chips.
library;

import 'dart:async';

import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/map/application/map_controller.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:circuif/features/upload/presentation/species_picker_sheet.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:intl/intl.dart';
import 'package:material_ui/material_ui.dart';

/// The Turkish month name of [month] (1-12).
String mapMonthName(int month) =>
    DateFormat.MMMM('tr').format(DateTime.utc(2026, month));

/// The filter bar above the map.
class MapFilterBar extends ConsumerWidget {
  /// Creates the bar.
  const MapFilterBar({super.key, required this.state});

  /// The current map state.
  final MapViewState state;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final controller = ref.read(mapControllerProvider.notifier);
    final categories =
        ref.watch(speciesCategoriesProvider).asData?.value ?? const [];
    final species = state.species;
    const gap = SizedBox(width: CircuifSpacing.sm);
    return Column(
      key: const ValueKey('map.filters'),
      children: [
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          padding: const EdgeInsets.fromLTRB(
            CircuifSpacing.lg,
            CircuifSpacing.xs,
            CircuifSpacing.lg,
            0,
          ),
          child: Row(
            children: [
              SelectChip(
                key: const ValueKey('map.layer.points'),
                label: l10n.mapLayerPoints,
                icon: Icons.place_outlined,
                selected: state.showPoints,
                onSelected: controller.setShowPoints,
              ),
              gap,
              SelectChip(
                key: const ValueKey('map.layer.heatmap'),
                label: l10n.mapLayerHeatmap,
                icon: Icons.blur_on_rounded,
                selected: state.showHeatmap,
                onSelected: controller.setShowHeatmap,
              ),
              gap,
              _MonthFilter(
                key: const ValueKey('map.filter.month'),
                month: state.month,
                onChanged: controller.setMonth,
              ),
              gap,
              if (species == null)
                ActionChip(
                  key: const ValueKey('map.filter.speciesPick'),
                  avatar: const Icon(Icons.search_rounded, size: 18),
                  label: Text(l10n.mapFilterSpecies),
                  onPressed: () => unawaited(_pickSpecies(context, ref)),
                )
              else
                InputChip(
                  key: const ValueKey('map.filter.species'),
                  avatar: const Icon(Icons.local_florist_outlined, size: 18),
                  label: Text(species.name),
                  selected: true,
                  showCheckmark: false,
                  deleteIcon: const Icon(
                    Icons.close_rounded,
                    key: ValueKey('map.filter.species.clear'),
                    size: 18,
                  ),
                  deleteButtonTooltipMessage: l10n.mapFilterSpeciesClear,
                  onDeleted: () => controller.setSpecies(null),
                  onPressed: () => unawaited(_pickSpecies(context, ref)),
                ),
            ],
          ),
        ),
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.lg),
          child: Row(
            children: [
              SelectChip(
                key: const ValueKey('map.filter.category.all'),
                label: l10n.mapFilterAllCategories,
                selected: state.category == null,
                onSelected: (_) => controller.setCategory(null),
              ),
              for (final category in categories) ...[
                gap,
                SelectChip(
                  key: ValueKey('map.filter.category.${category.code}'),
                  label: category.nameTr,
                  icon: CircuifColors.categoryIcon(category.code),
                  selected: state.category == category.code,
                  onSelected: (selected) =>
                      controller.setCategory(selected ? category.code : null),
                ),
              ],
            ],
          ),
        ),
      ],
    );
  }

  Future<void> _pickSpecies(BuildContext context, WidgetRef ref) async {
    final picked = await showSpeciesPicker(context);
    if (picked == null) {
      return;
    }
    ref
        .read(mapControllerProvider.notifier)
        .setSpecies(MapSpeciesFilter.fromSummary(picked));
  }
}

/// The month chip; a tap opens the menu of "Tüm aylar" and the 12 months.
class _MonthFilter extends StatefulWidget {
  const _MonthFilter({super.key, required this.month, required this.onChanged});

  final int? month;
  final ValueChanged<int?> onChanged;

  @override
  State<_MonthFilter> createState() => _MonthFilterState();
}

class _MonthFilterState extends State<_MonthFilter> {
  final _menu = GlobalKey<PopupMenuButtonState<int>>();

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final month = widget.month;
    return PopupMenuButton<int>(
      key: _menu,
      tooltip: l10n.mapFilterAllMonths,
      initialValue: month ?? 0,
      onSelected: (value) => widget.onChanged(value == 0 ? null : value),
      itemBuilder: (context) => [
        PopupMenuItem(
          key: const ValueKey('map.filter.month.0'),
          value: 0,
          child: Text(l10n.mapFilterAllMonths),
        ),
        for (var m = 1; m <= 12; m++)
          PopupMenuItem(
            key: ValueKey('map.filter.month.$m'),
            value: m,
            child: Text(mapMonthName(m)),
          ),
      ],
      child: SelectChip(
        label: month == null
            ? l10n.mapFilterAllMonths
            : l10n.mapFilterMonthLabel(mapMonthName(month)),
        icon: Icons.calendar_month_outlined,
        selected: month != null,
        onSelected: (_) => _menu.currentState?.showButtonMenu(),
      ),
    );
  }
}
