/// The in-memory observation draft of the capture flow (S07).
library;

import 'dart:io';

import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/location/raw_gps_fix.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';

/// Largest note length (`ObservationCreate.note`).
const int maxObservationNoteLength = 2000;

/// The draft. It holds the raw position: it lives only in memory, is never
/// logged or written to disk and is dropped when the flow ends.
final class CaptureDraft {
  /// Creates a draft.
  const CaptureDraft({
    required this.photo,
    required this.fromCamera,
    required this.observedAt,
    this.observedAtNeedsCheck = false,
    this.fix,
    this.source,
    this.locating = false,
    this.locationFailure,
    this.categoryCode,
    this.species,
    this.note = '',
    this.visibility = ContentVisibility.public,
    this.locationVisibility = LocationVisibility.generalized,
  });

  /// The photo file (temporary; deleted when the flow ends).
  final File photo;

  /// Whether the photo comes from the camera (else the gallery).
  final bool fromCamera;

  /// `observed_at` (UTC).
  final DateTime observedAt;

  /// Whether [observedAt] came from the file date (no EXIF capture time).
  final bool observedAtNeedsCheck;

  /// The raw position (PRIVATE DATA).
  final RawGpsFix? fix;

  /// Where [fix] comes from.
  final LocationSource? source;

  /// Whether the device position is still being requested.
  final bool locating;

  /// Why the device position is missing (camera path).
  final LocationFailure? locationFailure;

  /// `category_code`.
  final String? categoryCode;

  /// The suggested species.
  final SpeciesSummary? species;

  /// The note as typed.
  final String note;

  /// `visibility`.
  final ContentVisibility visibility;

  /// `location_visibility` (always sent).
  final LocationVisibility locationVisibility;

  /// Whether the draft has a location and can be submitted.
  bool get hasLocation => fix != null && source != null;

  /// A copy with the given fields replaced. `clear*` flags reset the
  /// optional fields.
  CaptureDraft copyWith({
    DateTime? observedAt,
    bool? observedAtNeedsCheck,
    RawGpsFix? fix,
    LocationSource? source,
    bool? locating,
    LocationFailure? locationFailure,
    bool clearLocationFailure = false,
    String? categoryCode,
    bool clearCategory = false,
    SpeciesSummary? species,
    bool clearSpecies = false,
    String? note,
    ContentVisibility? visibility,
    LocationVisibility? locationVisibility,
  }) => CaptureDraft(
    photo: photo,
    fromCamera: fromCamera,
    observedAt: observedAt ?? this.observedAt,
    observedAtNeedsCheck: observedAtNeedsCheck ?? this.observedAtNeedsCheck,
    fix: fix ?? this.fix,
    source: source ?? this.source,
    locating: locating ?? this.locating,
    locationFailure: clearLocationFailure
        ? null
        : (locationFailure ?? this.locationFailure),
    categoryCode: clearCategory ? null : (categoryCode ?? this.categoryCode),
    species: clearSpecies ? null : (species ?? this.species),
    note: note ?? this.note,
    visibility: visibility ?? this.visibility,
    locationVisibility: locationVisibility ?? this.locationVisibility,
  );

  /// The body of `POST /observations` for the uploaded [mediaId].
  ObservationCreate toCreate(String mediaId) {
    final position = fix;
    final from = source;
    if (position == null || from == null) {
      throw StateError('draft without location');
    }
    final trimmed = note.trim();
    return ObservationCreate(
      mediaId: mediaId,
      latitude: position.latitude,
      longitude: position.longitude,
      altitudeM: position.altitudeM,
      coordinateUncertaintyM: position.accuracyM,
      locationSource: from,
      observedAt: observedAt.toUtc(),
      categoryCode: categoryCode ?? species?.categoryCode,
      suggestedSpeciesId: species?.id,
      note: trimmed.isEmpty ? null : trimmed,
      visibility: visibility,
      locationVisibility: locationVisibility,
    );
  }

  @override
  String toString() => 'CaptureDraft(redacted)';
}
