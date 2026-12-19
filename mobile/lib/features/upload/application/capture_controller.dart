/// State machine of the capture flow (SCREENS.md S07 steps A-C).
library;

import 'dart:async';
import 'dart:io';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/location/raw_gps_fix.dart';
import 'package:circuif/core/media/image_reencoder.dart';
import 'package:circuif/core/media/temporary_files.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/core/models/upload.dart';
import 'package:circuif/features/observations/observations_providers.dart';
import 'package:circuif/features/upload/domain/capture_draft.dart';
import 'package:circuif/features/upload/upload_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Visible step of the flow.
enum CaptureStep {
  /// Step A: camera preview and gallery.
  capture,

  /// Step B: review the draft.
  review,

  /// Step C: upload and submit (progress or error).
  submitting,
}

/// Sub-step of step C.
enum SubmitStage {
  /// Content type and size (re-encoding when needed).
  preparing,

  /// `POST /media/uploads`.
  requesting,

  /// The presigned storage POST.
  uploading,

  /// `POST /observations`.
  saving,
}

/// A field of step B the server rejected.
enum ReviewIssue {
  /// 422 `invalid_observed_at`.
  observedAtFuture,

  /// 422 `unknown_category`, `unknown_species`, `species_category_mismatch`.
  invalidSpecies,

  /// 422 `request_validation_failed`.
  invalidInput,
}

/// State of [CaptureController].
final class CaptureState {
  /// Creates a state.
  const CaptureState({
    this.step = CaptureStep.capture,
    this.draft,
    this.stage = SubmitStage.preparing,
    this.progress,
    this.error,
    this.fatal = false,
    this.retryAt,
    this.reviewIssue,
    this.picking = false,
    this.pickError,
    this.preselectedSpecies,
  });

  /// The visible step.
  final CaptureStep step;

  /// The draft (steps B and C).
  final CaptureDraft? draft;

  /// Current sub-step of step C.
  final SubmitStage stage;

  /// Upload progress 0..1 while [stage] is [SubmitStage.uploading].
  final double? progress;

  /// The failure of step C, if any (the flow waits for "Tekrar dene").
  final Object? error;

  /// Whether [error] cannot be retried (the photo is not accepted).
  final bool fatal;

  /// When a 429 allows the next try (wall clock, UTC).
  final DateTime? retryAt;

  /// The field of step B to fix.
  final ReviewIssue? reviewIssue;

  /// Whether a gallery pick or a shutter is running.
  final bool picking;

  /// Failure of the camera or gallery in step A.
  final Object? pickError;

  /// The species chosen before the photo (S11 "Bunu gözlemledim"); the next
  /// draft starts with it and its category.
  final SpeciesSummary? preselectedSpecies;

  /// Whether step C is waiting for the user after a failure.
  bool get hasError => error != null;

  /// A copy with the given fields replaced.
  CaptureState copyWith({
    CaptureStep? step,
    CaptureDraft? draft,
    SubmitStage? stage,
    double? progress,
    bool clearProgress = false,
    Object? error,
    bool clearError = false,
    bool? fatal,
    DateTime? retryAt,
    ReviewIssue? reviewIssue,
    bool clearReviewIssue = false,
    bool? picking,
    Object? pickError,
    bool clearPickError = false,
    SpeciesSummary? preselectedSpecies,
    bool clearPreselectedSpecies = false,
  }) => CaptureState(
    step: step ?? this.step,
    draft: draft ?? this.draft,
    stage: stage ?? this.stage,
    progress: clearProgress ? null : (progress ?? this.progress),
    error: clearError ? null : (error ?? this.error),
    fatal: clearError ? false : (fatal ?? this.fatal),
    retryAt: clearError ? null : (retryAt ?? this.retryAt),
    reviewIssue: clearReviewIssue ? null : (reviewIssue ?? this.reviewIssue),
    picking: picking ?? this.picking,
    pickError: clearPickError ? null : (pickError ?? this.pickError),
    preselectedSpecies: clearPreselectedSpecies
        ? null
        : (preselectedSpecies ?? this.preselectedSpecies),
  );
}

/// Problem codes of step 2 that no retry can fix.
const Set<String> _fatalUploadCodes = {
  'unsupported_content_type',
  'upload_too_large',
  'payload_too_large',
};

/// Drives the capture flow. The draft and the upload state live only in
/// memory; a new session (sign-in or sign-out) discards them.
class CaptureController extends Notifier<CaptureState> {
  UploadFile? _prepared;
  UploadResponse? _intent;
  bool _stored = false;
  ObservationCreate? _body;
  Future<DeviceLocationResult>? _pendingFix;
  DateTime? _pendingFixStartedAt;
  int _draftToken = 0;
  bool _running = false;
  File? _photoFile;
  late TemporaryFiles _temporaryFiles;

  @override
  CaptureState build() {
    ref.watch(sessionGenerationProvider);
    _temporaryFiles = ref.read(temporaryFilesProvider);
    ref.onDispose(_dropFiles);
    _resetUpload();
    dropLocationPrefetch();
    return const CaptureState();
  }

  /// How long a prefetched device fix may be used for a camera photo. An
  /// older request (or a failed one) is never reused: the device may have
  /// moved, or the user may have granted the permission meanwhile.
  static const Duration prefetchedFixMaxAge = Duration(seconds: 60);

  DateTime _now() => ref.read(clockProvider).now();

  /// `location_visibility` of a new draft: the user's location precision
  /// setting when the capture screen has loaded it, else `generalized`.
  LocationVisibility _defaultLocationVisibility() =>
      ref.read(newObservationLocationVisibilityProvider.exists)
      ? ref.read(newObservationLocationVisibilityProvider)
      : LocationVisibility.generalized;

  /// Starts the next draft with [species] (S11 "Bunu gözlemledim"). When a
  /// draft is already under review, the species is set on it; during step C
  /// nothing changes.
  void preselectSpecies(SpeciesSummary species) {
    switch (state.step) {
      case CaptureStep.capture:
        state = state.copyWith(preselectedSpecies: species);
      case CaptureStep.review:
        setSpecies(species);
      case CaptureStep.submitting:
        return;
    }
  }

  /// Drops the species chosen before the photo.
  void clearPreselectedSpecies() {
    state = state.copyWith(clearPreselectedSpecies: true);
  }

  /// Starts the one-shot device location request when step A is shown so
  /// it is ready when the shutter is pressed. A request younger than
  /// [prefetchedFixMaxAge] that has not failed is kept.
  void prefetchLocation() {
    if (_freshPendingFix() == null) {
      unawaited(_requestFix());
    }
  }

  /// Forgets a prefetched device fix (step A closed, app paused, draft
  /// dropped or a gallery photo chosen); the next camera photo asks again.
  void dropLocationPrefetch() {
    _pendingFix = null;
    _pendingFixStartedAt = null;
  }

  Future<DeviceLocationResult> _requestFix() {
    final request = ref.read(deviceLocationServiceProvider).currentFix();
    _pendingFix = request;
    _pendingFixStartedAt = _now();
    unawaited(
      request.then((result) {
        if (result is LocationFailed && identical(_pendingFix, request)) {
          dropLocationPrefetch();
        }
      }),
    );
    return request;
  }

  Future<DeviceLocationResult>? _freshPendingFix() {
    final pending = _pendingFix;
    final startedAt = _pendingFixStartedAt;
    if (pending == null ||
        startedAt == null ||
        _now().difference(startedAt) > prefetchedFixMaxAge) {
      dropLocationPrefetch();
      return null;
    }
    return pending;
  }

  /// A camera photo taken at [takenAt]: location from the device. With
  /// [requestLocation] `false` (the user chose "Şimdi değil" on the
  /// location explanation) the device is not asked and the draft waits for
  /// a manual location.
  void useCameraPhoto(
    File photo,
    DateTime takenAt, {
    bool requestLocation = true,
  }) {
    final token = ++_draftToken;
    _dropFiles();
    _resetUpload();
    _photoFile = photo;
    final preselected = state.preselectedSpecies;
    state = CaptureState(
      step: CaptureStep.review,
      draft: CaptureDraft(
        photo: photo,
        fromCamera: true,
        observedAt: takenAt.toUtc(),
        locating: requestLocation,
        locationFailure: requestLocation ? null : LocationFailure.denied,
        species: preselected,
        categoryCode: preselected?.categoryCode,
        locationVisibility: _defaultLocationVisibility(),
      ),
    );
    if (!requestLocation) {
      dropLocationPrefetch();
      return;
    }
    final pending = _freshPendingFix() ?? _requestFix();
    dropLocationPrefetch();
    unawaited(pending.then((result) => _applyDeviceFix(token, result)));
  }

  void _applyDeviceFix(int token, DeviceLocationResult result) {
    if (!ref.mounted || token != _draftToken) {
      return;
    }
    final draft = state.draft;
    if (draft == null || draft.source == LocationSource.manual) {
      return;
    }
    final next = switch (result) {
      LocationFixed(:final fix) => draft.copyWith(
        fix: fix,
        source: LocationSource.deviceGps,
        locating: false,
        clearLocationFailure: true,
      ),
      LocationFailed(:final reason) => draft.copyWith(
        locating: false,
        locationFailure: reason,
      ),
    };
    _setDraft(next);
  }

  /// Asks the device again for the location of a camera photo that has
  /// none yet (the user came back from the system settings, where the
  /// permission or the location service may have been switched on).
  void retryDeviceLocation() {
    final draft = state.draft;
    if (state.step != CaptureStep.review ||
        draft == null ||
        !draft.fromCamera ||
        draft.hasLocation ||
        draft.locating) {
      return;
    }
    final token = _draftToken;
    _setDraft(draft.copyWith(locating: true, clearLocationFailure: true));
    final pending = _requestFix();
    dropLocationPrefetch();
    unawaited(pending.then((result) => _applyDeviceFix(token, result)));
  }

  /// Records a shutter or camera failure of step A.
  void reportPickError(Object error) {
    state = state.copyWith(picking: false, pickError: error);
  }

  /// Marks step A as busy (shutter pressed).
  void setPicking(bool picking) {
    state = state.copyWith(picking: picking, clearPickError: true);
  }

  /// Step A gallery path: EXIF position and capture time.
  Future<void> pickFromGallery() async {
    if (state.picking) {
      return;
    }
    state = state.copyWith(picking: true, clearPickError: true);
    dropLocationPrefetch();
    final temporaryFiles = _temporaryFiles;
    File? picked;
    try {
      final file = picked = await ref.read(galleryPickerProvider).pick();
      if (!ref.mounted) {
        unawaited(temporaryFiles.delete([file]));
        return;
      }
      if (file == null) {
        state = state.copyWith(picking: false);
        return;
      }
      final meta = await ref.read(exifReaderProvider).read(file);
      final fileTime = meta.takenAt == null
          ? file.lastModifiedSync().toUtc()
          : null;
      if (!ref.mounted) {
        unawaited(temporaryFiles.delete([file]));
        return;
      }
      final now = _now();
      var observedAt = meta.takenAt ?? fileTime ?? now;
      if (observedAt.isAfter(now)) {
        observedAt = now;
      }
      final gps = meta.gps;
      ++_draftToken;
      _dropFiles();
      _resetUpload();
      _photoFile = file;
      picked = null;
      final preselected = state.preselectedSpecies;
      state = CaptureState(
        step: CaptureStep.review,
        draft: CaptureDraft(
          photo: file,
          fromCamera: false,
          observedAt: observedAt,
          observedAtNeedsCheck: meta.takenAt == null,
          fix: gps,
          source: gps == null ? null : LocationSource.exif,
          species: preselected,
          categoryCode: preselected?.categoryCode,
          locationVisibility: _defaultLocationVisibility(),
        ),
      );
    } on Exception catch (e) {
      // A copy that could not become a draft is not kept.
      unawaited(temporaryFiles.delete([picked]));
      if (ref.mounted) {
        state = state.copyWith(picking: false, pickError: e);
      }
    }
  }

  void _setDraft(CaptureDraft draft) {
    _body = null;
    state = state.copyWith(draft: draft);
  }

  /// A location chosen on the map (S07a).
  void setManualLocation(RawGpsFix fix) {
    final draft = state.draft;
    if (draft == null) {
      return;
    }
    _setDraft(
      draft.copyWith(
        fix: fix,
        source: LocationSource.manual,
        locating: false,
        clearLocationFailure: true,
      ),
    );
  }

  /// A new observation time; refused when it is in the future.
  bool setObservedAt(DateTime value) {
    final draft = state.draft;
    if (draft == null || value.toUtc().isAfter(_now())) {
      return false;
    }
    _setDraft(
      draft.copyWith(observedAt: value.toUtc(), observedAtNeedsCheck: false),
    );
    if (state.reviewIssue == ReviewIssue.observedAtFuture) {
      state = state.copyWith(clearReviewIssue: true);
    }
    return true;
  }

  /// Selects [code] (or clears it with `null`); a species of another
  /// category is removed.
  void setCategory(String? code) {
    final draft = state.draft;
    if (draft == null) {
      return;
    }
    final keepSpecies = code == null || draft.species?.categoryCode == code;
    _setDraft(
      draft.copyWith(
        categoryCode: code,
        clearCategory: code == null,
        clearSpecies: !keepSpecies,
      ),
    );
    _clearSpeciesIssue();
  }

  /// Selects the suggested species (its category follows) or clears it.
  void setSpecies(SpeciesSummary? species) {
    final draft = state.draft;
    if (draft == null) {
      return;
    }
    _setDraft(
      species == null
          ? draft.copyWith(clearSpecies: true)
          : draft.copyWith(
              species: species,
              categoryCode: species.categoryCode,
            ),
    );
    _clearSpeciesIssue();
  }

  void _clearSpeciesIssue() {
    if (state.reviewIssue == ReviewIssue.invalidSpecies) {
      state = state.copyWith(clearReviewIssue: true);
    }
  }

  /// The note as typed.
  void setNote(String note) {
    final draft = state.draft;
    if (draft != null) {
      _setDraft(draft.copyWith(note: note));
    }
  }

  /// `visibility`.
  void setVisibility(ContentVisibility value) {
    final draft = state.draft;
    if (draft != null) {
      _setDraft(draft.copyWith(visibility: value));
    }
  }

  /// `location_visibility`.
  void setLocationVisibility(LocationVisibility value) {
    final draft = state.draft;
    if (draft != null) {
      _setDraft(draft.copyWith(locationVisibility: value));
    }
  }

  /// Leaves step C after a failure and returns to step B.
  void backToReview() {
    if (_running) {
      return;
    }
    state = state.copyWith(step: CaptureStep.review, clearError: true);
  }

  /// Drops the draft and every temporary file; back to step A.
  void discard() {
    if (_running) {
      return;
    }
    ++_draftToken;
    _dropFiles();
    _resetUpload();
    dropLocationPrefetch();
    state = const CaptureState();
  }

  /// Step C. Returns the created observation, or `null` when the flow
  /// stopped at an error or went back to step B.
  Future<ObservationOut?> submit() async {
    final draft = state.draft;
    if (_running || draft == null || !draft.hasLocation) {
      return null;
    }
    final retryAt = state.retryAt;
    if (state.fatal || (retryAt != null && _now().isBefore(retryAt))) {
      return null;
    }
    _running = true;
    final token = _draftToken;
    state = state.copyWith(
      step: CaptureStep.submitting,
      stage: SubmitStage.preparing,
      clearProgress: true,
      clearError: true,
      clearReviewIssue: true,
    );
    try {
      return await _run(draft, token);
    } finally {
      _running = false;
    }
  }

  void _stage(SubmitStage stage, {double? progress}) {
    state = state.copyWith(
      stage: stage,
      progress: progress,
      clearProgress: progress == null,
    );
  }

  bool _formValid(UploadResponse intent) =>
      intent.upload.expiresAt.isAfter(_now().add(const Duration(seconds: 10)));

  Future<ObservationOut?> _run(CaptureDraft draft, int token) async {
    final uploader = ref.read(mediaUploaderProvider);
    var repairs = 0;
    while (true) {
      try {
        final file = _prepared ??= await ref
            .read(imageReencoderProvider)
            .prepare(draft.photo);
        final current = _intent;
        if (current == null || (!_stored && !_formValid(current))) {
          _stage(SubmitStage.requesting);
          _intent = await uploader.requestUpload(
            UploadRequest(
              purpose: UploadPurpose.observation,
              contentType: file.contentType,
              byteSize: file.byteSize,
            ),
          );
          _stored = false;
          _body = null;
        }
        final intent = _intent!;
        if (!_stored) {
          _stage(SubmitStage.uploading, progress: 0);
          await uploader.sendToStorage(
            intent.upload,
            file,
            onProgress: (sent, total) {
              if (ref.mounted && total > 0 && token == _draftToken) {
                state = state.copyWith(progress: sent / total);
              }
            },
          );
          _stored = true;
        }
        _stage(SubmitStage.saving);
        final body = _body ??= draft.toCreate(intent.mediaId);
        final created = await ref
            .read(observationRepositoryProvider)
            .submit(body);
        if (!ref.mounted || token != _draftToken) {
          return null;
        }
        ++_draftToken;
        _dropFiles();
        _resetUpload();
        state = const CaptureState();
        return created;
      } on StorageUploadException catch (e) {
        if (e.status == 403 && repairs < 1) {
          repairs++;
          _intent = null;
          continue;
        }
        return _fail(e, token);
      } on ProblemException catch (e) {
        if (state.stage == SubmitStage.saving) {
          switch (e.code) {
            case 'upload_missing' when repairs < 1:
              repairs++;
              _stored = false;
              continue;
            case 'upload_invalid' ||
                    'upload_changed' ||
                    'media_not_found' ||
                    'media_already_used'
                when repairs < 1:
              repairs++;
              _intent = null;
              _stored = false;
              _body = null;
              continue;
            case 'invalid_observed_at':
              return _backToReview(token, ReviewIssue.observedAtFuture);
            case 'unknown_category' ||
                'unknown_species' ||
                'species_category_mismatch':
              final current = state.draft;
              if (current != null && token == _draftToken) {
                _setDraft(
                  current.copyWith(clearCategory: true, clearSpecies: true),
                );
              }
              return _backToReview(token, ReviewIssue.invalidSpecies);
            case 'request_validation_failed':
              return _backToReview(token, ReviewIssue.invalidInput);
          }
        }
        return _fail(e, token);
      } on ApiException catch (e) {
        return _fail(e, token);
      } on FormatException catch (e) {
        return _fail(e, token, fatal: true);
      } on FileSystemException catch (e) {
        return _fail(e, token, fatal: true);
      }
    }
  }

  ObservationOut? _backToReview(int token, ReviewIssue issue) {
    if (ref.mounted && token == _draftToken) {
      _body = null;
      state = state.copyWith(
        step: CaptureStep.review,
        clearError: true,
        reviewIssue: issue,
      );
    }
    return null;
  }

  ObservationOut? _fail(Object error, int token, {bool fatal = false}) {
    if (!ref.mounted || token != _draftToken) {
      return null;
    }
    DateTime? retryAt;
    var isFatal = fatal;
    if (error is ProblemException) {
      if (error.status == 429) {
        retryAt = _now().add(error.retryAfter ?? const Duration(seconds: 30));
      }
      isFatal = isFatal || _fatalUploadCodes.contains(error.code);
    }
    state = state.copyWith(error: error, fatal: isFatal, retryAt: retryAt);
    return null;
  }

  void _resetUpload() {
    _prepared = null;
    _intent = null;
    _stored = false;
    _body = null;
  }

  /// Deletes the draft's photo and its re-encoded copy (both temporary
  /// copies owned by the app; see [TemporaryFiles]).
  void _dropFiles() {
    final photo = _photoFile;
    final prepared = _prepared?.file;
    _photoFile = null;
    if (photo != null || prepared != null) {
      unawaited(_temporaryFiles.delete([photo, prepared]));
    }
  }
}
