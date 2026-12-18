/// Explanations shown before a system permission prompt (TASK.md P11) and
/// the way to the app's system settings after a permanent denial.
library;

import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// What the location is asked for; each use explains itself (P11).
enum LocationPurpose {
  /// The capture flow: the precise point sent with the new observation.
  capture,

  /// The feed's "Yakınımda": the resolution-6 cell sent with the feed and
  /// map requests while the option is on.
  nearbyFeed,

  /// The map's "Konumuma git": the resolution-6 cell, used on the device to
  /// move the map.
  nearbyMap,
}

/// The "Neden konum?" sheet shown before the system location prompt;
/// `true` when the user continues to the prompt. The body explains
/// [purpose].
Future<bool> showLocationRationale(
  BuildContext context, {
  LocationPurpose purpose = LocationPurpose.capture,
}) async {
  final allowed = await showCircuifBottomSheet<bool>(
    context,
    builder: (context) {
      final l10n = AppLocalizations.of(context);
      final text = Theme.of(context).textTheme;
      return SafeArea(
        child: Padding(
          key: const ValueKey('capture.locationRationale'),
          padding: const EdgeInsets.symmetric(vertical: CircuifSpacing.lg),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Icon(
                    Icons.location_on_outlined,
                    color: Theme.of(context).colorScheme.primary,
                  ),
                  const SizedBox(width: CircuifSpacing.sm),
                  Expanded(
                    child: Text(
                      l10n.captureLocationRationaleTitle,
                      style: text.titleMedium,
                    ),
                  ),
                ],
              ),
              const SizedBox(height: CircuifSpacing.md),
              Text(
                switch (purpose) {
                  LocationPurpose.capture => l10n.captureLocationRationaleBody,
                  LocationPurpose.nearbyFeed => l10n.nearbyRationaleFeedBody,
                  LocationPurpose.nearbyMap => l10n.nearbyRationaleMapBody,
                },
                key: ValueKey('locationRationale.body.${purpose.name}'),
                style: text.bodyMedium,
              ),
              const SizedBox(height: CircuifSpacing.lg),
              PrimaryButton(
                key: const ValueKey('capture.locationRationale.continue'),
                label: l10n.captureLocationRationaleContinue,
                onPressed: () => Navigator.of(context).pop(true),
              ),
              const SizedBox(height: CircuifSpacing.sm),
              TertiaryButton(
                key: const ValueKey('capture.locationRationale.notNow'),
                label: l10n.captureLocationRationaleNotNow,
                onPressed: () => Navigator.of(context).pop(false),
              ),
            ],
          ),
        ),
      );
    },
  );
  return allowed ?? false;
}
