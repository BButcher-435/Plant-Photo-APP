/// Providers of the capture and upload feature (S07, S07a, S26).
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/features/settings/settings_providers.dart';
import 'package:circuif/features/upload/application/capture_controller.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The one-shot precise device location (fake: a fixed position).
final deviceLocationServiceProvider = Provider<DeviceLocationService>((ref) {
  if (Env.useFakeApi) {
    return FakeDeviceLocationService();
  }
  return const GeolocatorLocationService();
});

/// The capture flow of the "Ekle" tab.
final captureControllerProvider =
    NotifierProvider<CaptureController, CaptureState>(CaptureController.new);

/// Default `location_visibility` of a new observation: the user's
/// `location_precision` setting (`GET /settings`) once it is loaded;
/// `generalized` while it loads or when it cannot be read. The capture
/// screen keeps it alive; the controller reads it for each new draft.
final newObservationLocationVisibilityProvider =
    Provider.autoDispose<LocationVisibility>((ref) {
      final precision = ref
          .watch(settingsControllerProvider)
          .value
          ?.locationPrecision;
      return switch (precision) {
        null || LocationVisibility.unknown => LocationVisibility.generalized,
        final value => value,
      };
    });
