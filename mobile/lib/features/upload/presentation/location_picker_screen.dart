/// S07a manual location picker.
library;

import 'package:circuif/core/location/raw_gps_fix.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/observations/presentation/map_tiles.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:go_router/go_router.dart';
import 'package:latlong2/latlong.dart';
import 'package:material_ui/material_ui.dart';

/// Zoom from which the map centre may be used (avoids nonsense precision).
const double locationPickerMinZoom = 12;

/// Full-screen map with a fixed centre pin. Pops with the centre as a
/// [RawGpsFix] (memory only, no uncertainty) or `null` when left. Shows no
/// coordinates and no own-position marker; the map moves only by the
/// user's gestures and the zoom buttons.
class LocationPickerScreen extends StatefulWidget {
  /// Creates the picker; the map starts over Turkey.
  const LocationPickerScreen({super.key, this.initialZoom = 5});

  /// Initial zoom level.
  final double initialZoom;

  @override
  State<LocationPickerScreen> createState() => _LocationPickerScreenState();
}

class _LocationPickerScreenState extends State<LocationPickerScreen> {
  static const LatLng _turkey = LatLng(39, 35);
  final MapController _map = MapController();
  late double _zoom = widget.initialZoom;

  @override
  void dispose() {
    _map.dispose();
    super.dispose();
  }

  void _zoomBy(double delta) {
    final camera = _map.camera;
    final next = (camera.zoom + delta).clamp(3, 18).toDouble();
    _map.move(camera.center, next);
    setState(() => _zoom = next);
  }

  void _confirm() {
    final center = _map.camera.center;
    context.pop(
      RawGpsFix(latitude: center.latitude, longitude: center.longitude),
    );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final canConfirm = _zoom >= locationPickerMinZoom;
    return Scaffold(
      key: const ValueKey('locationPicker.screen'),
      appBar: AppBar(title: Text(l10n.captureLocationPickerTitle)),
      body: Column(
        children: [
          Expanded(
            child: Stack(
              children: [
                FlutterMap(
                  mapController: _map,
                  options: MapOptions(
                    initialCenter: _turkey,
                    initialZoom: widget.initialZoom,
                    minZoom: 3,
                    maxZoom: 18,
                    interactionOptions: const InteractionOptions(
                      flags: InteractiveFlag.all & ~InteractiveFlag.rotate,
                    ),
                    onPositionChanged: (camera, hasGesture) {
                      if (camera.zoom != _zoom) {
                        setState(() => _zoom = camera.zoom);
                      }
                    },
                  ),
                  children: const [
                    ObservationTileLayer(),
                    MapAttributionLabel(),
                  ],
                ),
                IgnorePointer(
                  child: Center(
                    child: Padding(
                      padding: const EdgeInsets.only(bottom: 40),
                      child: Icon(
                        Icons.location_on_rounded,
                        key: const ValueKey('locationPicker.pin'),
                        size: 48,
                        color: scheme.primary,
                      ),
                    ),
                  ),
                ),
                Positioned(
                  right: CircuifSpacing.md,
                  top: CircuifSpacing.md,
                  child: Column(
                    children: [
                      IconButton.filledTonal(
                        key: const ValueKey('locationPicker.zoomIn'),
                        tooltip: l10n.captureZoomIn,
                        onPressed: () => _zoomBy(1),
                        icon: const Icon(Icons.add_rounded),
                      ),
                      const SizedBox(height: CircuifSpacing.sm),
                      IconButton.filledTonal(
                        key: const ValueKey('locationPicker.zoomOut'),
                        tooltip: l10n.captureZoomOut,
                        onPressed: () => _zoomBy(-1),
                        icon: const Icon(Icons.remove_rounded),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
          SafeArea(
            top: false,
            child: Padding(
              padding: const EdgeInsets.all(CircuifSpacing.lg),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    canConfirm
                        ? l10n.captureLocationPickerHelp
                        : l10n.captureLocationPickerZoomHint,
                    key: const ValueKey('locationPicker.hint'),
                    textAlign: TextAlign.center,
                  ),
                  const SizedBox(height: CircuifSpacing.md),
                  PrimaryButton(
                    key: const ValueKey('locationPicker.confirm'),
                    label: l10n.captureLocationPickerConfirm,
                    icon: Icons.check_rounded,
                    onPressed: canConfirm ? _confirm : null,
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}
