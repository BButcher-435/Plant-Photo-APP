/// Provider overrides that run the core data layer on a [FakeBackend]
/// (widget and unit tests in "fake mode", whatever the define says).
library;

import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/token_store.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/media/camera_capture.dart';
import 'package:circuif/core/media/gallery_picker.dart';
import 'package:circuif/core/time/clock.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/repositories/fake_auth_repository.dart';
import 'package:circuif/fake_api/repositories/fake_media_uploader.dart';
import 'package:circuif/fake_api/repositories/fake_observation_repository.dart';
import 'package:circuif/fake_api/repositories/fake_species_repository.dart';
import 'package:circuif/features/auth/auth_providers.dart';
import 'package:circuif/features/observations/observations_providers.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

/// Overrides of every core provider with fake implementations on
/// [backend]. Feature units add their own repository overrides next to
/// these. Pass [tokenStore] to start with a stored refresh token.
///
/// ```dart
/// final backend = FakeBackend(clock: FakeClock());
/// final container = ProviderContainer(overrides: coreFakeOverrides(backend));
/// await container.read(sessionControllerProvider.notifier)
///     .signIn('demo@example.com', 'dogaseverim1');
/// ```
List<Override> coreFakeOverrides(
  FakeBackend backend, {
  TokenStore? tokenStore,
}) => [
  clockProvider.overrideWithValue(backend.clock),
  fakeBackendProvider.overrideWithValue(backend),
  tokenStoreProvider.overrideWithValue(tokenStore ?? InMemoryTokenStore()),
  authRepositoryProvider.overrideWith((ref) => FakeAuthRepository(backend)),
  speciesRepositoryProvider.overrideWith(
    (ref) => FakeSpeciesRepository(backend, ref.read(accessTokenGateProvider)),
  ),
  observationRepositoryProvider.overrideWith(
    (ref) =>
        FakeObservationRepository(backend, ref.read(accessTokenGateProvider)),
  ),
  mediaUploaderProvider.overrideWith(
    (ref) => FakeMediaUploader(backend, ref.read(accessTokenGateProvider)),
  ),
  galleryPickerProvider.overrideWithValue(FakeGalleryPicker()),
  cameraCaptureProvider.overrideWith((ref) => FakeCameraCapture()),
];

/// A zero-latency fake world on a fixed clock at `2026-04-12T07:30:00Z`.
FakeBackend newTestBackend() => FakeBackend(clock: FakeClock());
