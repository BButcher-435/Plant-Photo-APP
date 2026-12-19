import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/token_store.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/media/camera_capture.dart';
import 'package:circuif/core/media/gallery_picker.dart';
import 'package:circuif/core/media/image_reencoder.dart';
import 'package:circuif/core/media/media_uploader.dart';
import 'package:circuif/core/media/temporary_files.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/core/models/upload.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/repositories/fake_auth_repository.dart';
import 'package:circuif/fake_api/repositories/fake_media_uploader.dart';
import 'package:circuif/fake_api/repositories/fake_observation_repository.dart';
import 'package:circuif/fake_api/repositories/fake_species_repository.dart';
import 'package:circuif/fake_api/settings/fake_settings_repository.dart';
import 'package:circuif/features/auth/auth_providers.dart';
import 'package:circuif/features/observations/domain/observation_repository.dart';
import 'package:circuif/features/observations/observations_providers.dart';
import 'package:circuif/features/observations/presentation/map_tiles.dart';
import 'package:circuif/features/settings/settings_providers.dart';
import 'package:circuif/features/species/domain/species_repository.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:circuif/features/upload/upload_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Password accepted by the fake backend.
const String testPassword = 'dogaseverim1';

/// Every call of the upload flow in order: `intent`, `storage`, `submit`.
final class CallLog {
  final List<String> calls = [];
  final List<Map<String, Object?>> submitBodies = [];
  final List<ObservationStatus?> mineStatuses = [];
  final List<String?> mineCursors = [];
  final List<String> gets = [];
  final List<String> deletes = [];
  final List<Map<String, Object?>> patches = [];
}

/// [MediaUploader] that records calls and delegates to the fake.
final class RecordingUploader implements MediaUploader {
  RecordingUploader(this._inner, this._log);

  final FakeMediaUploader _inner;
  final CallLog _log;

  @override
  Future<UploadResponse> requestUpload(UploadRequest request) {
    _log.calls.add('intent');
    return _inner.requestUpload(request);
  }

  @override
  Future<void> sendToStorage(
    PresignedForm form,
    UploadFile file, {
    UploadProgress? onProgress,
    CancelToken? cancelToken,
  }) {
    _log.calls.add('storage');
    return _inner.sendToStorage(form, file, onProgress: onProgress);
  }

  @override
  Future<String> upload(
    UploadFile file,
    UploadPurpose purpose, {
    UploadProgress? onProgress,
    CancelToken? cancelToken,
  }) => _inner.upload(file, purpose, onProgress: onProgress);
}

/// [ObservationRepository] that records calls and delegates to the fake.
final class RecordingObservations implements ObservationRepository {
  RecordingObservations(this._inner, this._log);

  final ObservationRepository _inner;
  final CallLog _log;

  @override
  Future<ObservationOut> submit(ObservationCreate body) {
    _log.calls.add('submit');
    _log.submitBodies.add(body.toJson());
    return _inner.submit(body);
  }

  @override
  Future<CursorPage<ObservationOut>> mine({
    ObservationStatus? status,
    String? cursor,
    int limit = 20,
  }) {
    _log.mineStatuses.add(status);
    _log.mineCursors.add(cursor);
    return _inner.mine(status: status, cursor: cursor, limit: limit);
  }

  @override
  Future<ObservationOut> get(String observationId) {
    _log.gets.add(observationId);
    return _inner.get(observationId);
  }

  @override
  Future<ObservationOut> updateVisibility(
    String observationId,
    ObservationVisibilityUpdate update,
  ) {
    _log.patches.add(update.toJson());
    return _inner.updateVisibility(observationId, update);
  }

  @override
  Future<void> delete(String observationId) {
    _log.deletes.add(observationId);
    return _inner.delete(observationId);
  }
}

/// [SpeciesRepository] that records `list` queries.
final class RecordingSpecies implements SpeciesRepository {
  RecordingSpecies(this._inner);

  final SpeciesRepository _inner;
  final List<({String? q, String? category, String? cursor, int limit})> lists =
      [];

  @override
  Future<List<CategoryOut>> categories() => _inner.categories();

  @override
  Future<CursorPage<SpeciesSummary>> list(
    SpeciesQuery query, {
    String? cursor,
    int limit = 20,
  }) {
    lists.add((
      q: query.q,
      category: query.category,
      cursor: cursor,
      limit: limit,
    ));
    return _inner.list(query, cursor: cursor, limit: limit);
  }

  @override
  Future<SpeciesDetail> detail(String speciesId) => _inner.detail(speciesId);

  @override
  Future<bool> isBookmarked(String speciesId) => _inner.isBookmarked(speciesId);

  @override
  Future<bool> bookmark(String speciesId) => _inner.bookmark(speciesId);

  @override
  Future<void> unbookmark(String speciesId) => _inner.unbookmark(speciesId);

  @override
  Future<CursorPage<ObservationCardOut>> observations(
    String speciesId, {
    String? cursor,
    int limit = 20,
  }) => _inner.observations(speciesId, cursor: cursor, limit: limit);
}

/// A signed-in fake world with recording repositories.
final class CaptureHarness {
  CaptureHarness._(
    this.backend,
    this.container,
    this.log,
    this.location,
    this.species,
  );

  /// Creates the harness and signs in [email].
  static Future<CaptureHarness> create({
    String email = 'demo@example.com',
    FakeBackend? backend,
    ObservationRepository Function(FakeBackend, CallLog, Ref)? observations,
    GalleryPicker? gallery,
    TemporaryFiles? temporaryFiles,
    MediaUploader Function(MediaUploader recording)? uploader,
    CameraCapture Function()? camera,
    List<Override> overrides = const [],
  }) async {
    final world = backend ?? newTestBackend();
    final log = CallLog();
    final location = FakeDeviceLocationService();
    late RecordingSpecies species;
    final container = ProviderContainer(
      overrides: [
        clockProvider.overrideWithValue(world.clock),
        fakeBackendProvider.overrideWithValue(world),
        tokenStoreProvider.overrideWithValue(InMemoryTokenStore()),
        authRepositoryProvider.overrideWith((ref) => FakeAuthRepository(world)),
        galleryPickerProvider.overrideWithValue(gallery ?? FakeGalleryPicker()),
        if (temporaryFiles != null)
          temporaryFilesProvider.overrideWithValue(temporaryFiles),
        cameraCaptureProvider.overrideWith(
          (ref) => camera?.call() ?? FakeCameraCapture(),
        ),
        observationRepositoryProvider.overrideWith(
          (ref) =>
              observations?.call(world, log, ref) ??
              RecordingObservations(
                FakeObservationRepository(
                  world,
                  ref.read(accessTokenGateProvider),
                ),
                log,
              ),
        ),
        mediaUploaderProvider.overrideWith((ref) {
          final recording = RecordingUploader(
            FakeMediaUploader(world, ref.read(accessTokenGateProvider)),
            log,
          );
          return uploader?.call(recording) ?? recording;
        }),
        speciesRepositoryProvider.overrideWith(
          (ref) => species = RecordingSpecies(
            FakeSpeciesRepository(world, ref.read(accessTokenGateProvider)),
          ),
        ),
        deviceLocationServiceProvider.overrideWithValue(location),
        observationMapTilesEnabledProvider.overrideWithValue(false),
        settingsRepositoryProvider.overrideWith(
          (ref) =>
              FakeSettingsRepository(world, ref.read(accessTokenGateProvider)),
        ),
        ...overrides,
      ],
    );
    await container
        .read(sessionControllerProvider.notifier)
        .signIn(email, testPassword);
    container.read(speciesRepositoryProvider);
    return CaptureHarness._(world, container, log, location, species);
  }

  final FakeBackend backend;
  final ProviderContainer container;
  final CallLog log;
  final FakeDeviceLocationService location;
  final RecordingSpecies species;

  /// The id of the signed-in user.
  String get userId => container.read(currentUserProvider)!.id;

  /// An app around [routes] starting at [initialLocation].
  Widget app(List<RouteBase> routes, {required String initialLocation}) {
    final router = GoRouter(initialLocation: initialLocation, routes: routes);
    return UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        theme: CircuifTheme.light(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        routerConfig: router,
      ),
    );
  }
}
