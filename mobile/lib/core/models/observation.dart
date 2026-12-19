/// Observation DTOs shared by capture, feed, map, profile and messages.
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/user.dart';

/// `H3CellOut`: an H3 cell as the API returns it. Never log it.
final class H3CellOut {
  /// Creates a cell.
  const H3CellOut({required this.h3, required this.resolution});

  /// Parses a `H3CellOut` document.
  factory H3CellOut.fromJson(Map<String, Object?> json) =>
      H3CellOut(h3: json.str('h3'), resolution: json.integer('resolution'));

  /// Lowercase hexadecimal H3 index.
  final String h3;

  /// H3 resolution.
  final int resolution;

  /// The JSON document.
  Map<String, Object?> toJson() => {'h3': h3, 'resolution': resolution};
}

/// `ObservationLocationOut`: the location as the viewer may see it.
///
/// Render by [visibility] (TASK.md section 9, SCREENS.md 0.5): `hidden` shows
/// nothing but "Konum gizli"; `generalized` shows the cell, never a pin;
/// sensitive or endemic species only cells or heatmaps. Coordinates are for
/// drawing only and are never shown as numbers.
final class ObservationLocationOut {
  /// Creates a location.
  const ObservationLocationOut({
    required this.visibility,
    required this.latitude,
    required this.longitude,
    required this.publicAltitudeM,
    required this.cell,
  });

  /// Parses an `ObservationLocationOut` document.
  factory ObservationLocationOut.fromJson(Map<String, Object?> json) =>
      ObservationLocationOut(
        visibility: LocationVisibility.fromWire(json.strOrNull('visibility')),
        latitude: json.dblOrNull('latitude'),
        longitude: json.dblOrNull('longitude'),
        publicAltitudeM: json.dblOrNull('public_altitude_m'),
        cell: json['cell'] == null
            ? null
            : H3CellOut.fromJson(json.obj('cell')),
      );

  /// A hidden location.
  const ObservationLocationOut.hidden()
    : visibility = LocationVisibility.hidden,
      latitude = null,
      longitude = null,
      publicAltitudeM = null,
      cell = null;

  /// `visibility` applied by the server.
  final LocationVisibility visibility;

  /// `latitude`: the exact point or the cell centre; `null` when hidden.
  final double? latitude;

  /// `longitude`: the exact point or the cell centre; `null` when hidden.
  final double? longitude;

  /// `public_altitude_m`.
  final double? publicAltitudeM;

  /// `cell`.
  final H3CellOut? cell;

  /// Whether a point may be drawn as an exact pin.
  bool get hasExactPoint =>
      visibility == LocationVisibility.exact &&
      latitude != null &&
      longitude != null;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'visibility': visibility.wire,
    'latitude': latitude,
    'longitude': longitude,
    'public_altitude_m': publicAltitudeM,
    'cell': cell?.toJson(),
  };
}

/// `ObservationMediaOut`.
final class ObservationMediaOut {
  /// Creates media.
  const ObservationMediaOut({required this.thumbUrl, required this.displayUrl});

  /// Parses an `ObservationMediaOut` document.
  factory ObservationMediaOut.fromJson(Map<String, Object?> json) =>
      ObservationMediaOut(
        thumbUrl: json.strOrNull('thumb_url'),
        displayUrl: json.strOrNull('display_url'),
      );

  /// `thumb_url` (`null` while processing).
  final String? thumbUrl;

  /// `display_url` (`null` while processing).
  final String? displayUrl;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'thumb_url': thumbUrl,
    'display_url': displayUrl,
  };
}

/// `ObservationSpeciesOut`: the species brief inside observations.
final class ObservationSpeciesOut {
  /// Creates a species brief.
  const ObservationSpeciesOut({
    required this.id,
    required this.scientificName,
    required this.commonNameTr,
    required this.commonNameEn,
    required this.categoryCode,
    required this.isEndemic,
    required this.isProtected,
    required this.isLocationSensitive,
  });

  /// Parses an `ObservationSpeciesOut` document.
  factory ObservationSpeciesOut.fromJson(Map<String, Object?> json) =>
      ObservationSpeciesOut(
        id: json.str('id'),
        scientificName: json.str('scientific_name'),
        commonNameTr: json.strOrNull('common_name_tr'),
        commonNameEn: json.strOrNull('common_name_en'),
        categoryCode: json.str('category_code'),
        isEndemic: json.boolean('is_endemic'),
        isProtected: json.boolean('is_protected'),
        isLocationSensitive: json.boolean('is_location_sensitive'),
      );

  /// `id`.
  final String id;

  /// `scientific_name`.
  final String scientificName;

  /// `common_name_tr`.
  final String? commonNameTr;

  /// `common_name_en`.
  final String? commonNameEn;

  /// `category_code`.
  final String categoryCode;

  /// `is_endemic`.
  final bool isEndemic;

  /// `is_protected`.
  final bool isProtected;

  /// `is_location_sensitive`.
  final bool isLocationSensitive;

  /// Turkish name, else the scientific name.
  String get displayName => commonNameTr ?? scientificName;

  /// Whether the map may only show cells or heatmaps for this species.
  bool get cellsOnly => isEndemic || isLocationSensitive || isProtected;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'id': id,
    'scientific_name': scientificName,
    'common_name_tr': commonNameTr,
    'common_name_en': commonNameEn,
    'category_code': categoryCode,
    'is_endemic': isEndemic,
    'is_protected': isProtected,
    'is_location_sensitive': isLocationSensitive,
  };
}

/// `ObservationOut`: an observation (owner view has every status).
final class ObservationOut {
  /// Creates an observation.
  const ObservationOut({
    required this.id,
    required this.user,
    required this.status,
    required this.categoryCode,
    required this.species,
    required this.suggestedSpecies,
    required this.confidenceScore,
    required this.rejectionReason,
    required this.verificationMethod,
    required this.verifiedAt,
    required this.observedAt,
    required this.createdAt,
    required this.visibility,
    required this.note,
    required this.media,
    required this.location,
    required this.requestedLocationVisibility,
  });

  /// Parses an `ObservationOut` document.
  factory ObservationOut.fromJson(Map<String, Object?> json) => ObservationOut(
    id: json.str('id'),
    user: PublicUserOut.fromJsonOrNull(json['user']),
    status: ObservationStatus.fromWire(json.strOrNull('status')),
    categoryCode: json.strOrNull('category_code'),
    species: json['species'] == null
        ? null
        : ObservationSpeciesOut.fromJson(json.obj('species')),
    suggestedSpecies: json['suggested_species'] == null
        ? null
        : ObservationSpeciesOut.fromJson(json.obj('suggested_species')),
    confidenceScore: json.dblOrNull('confidence_score'),
    rejectionReason: json['rejection_reason'] == null
        ? null
        : RejectionReason.fromWire(json.strOrNull('rejection_reason')),
    verificationMethod: json['verification_method'] == null
        ? null
        : VerificationMethod.fromWire(json.strOrNull('verification_method')),
    verifiedAt: json.timeOrNull('verified_at'),
    observedAt: json.time('observed_at'),
    createdAt: json.time('created_at'),
    visibility: ContentVisibility.fromWire(json.strOrNull('visibility')),
    note: json.strOrNull('note'),
    media: ObservationMediaOut.fromJson(json.obj('media')),
    location: ObservationLocationOut.fromJson(json.obj('location')),
    requestedLocationVisibility: json['requested_location_visibility'] == null
        ? null
        : LocationVisibility.fromWire(
            json.strOrNull('requested_location_visibility'),
          ),
  );

  /// `id`.
  final String id;

  /// `user`: the observer (`null` when not visible).
  final PublicUserOut? user;

  /// `status`.
  final ObservationStatus status;

  /// `category_code`.
  final String? categoryCode;

  /// `species`: the confirmed species.
  final ObservationSpeciesOut? species;

  /// `suggested_species`: the observer's suggestion.
  final ObservationSpeciesOut? suggestedSpecies;

  /// `confidence_score`.
  final double? confidenceScore;

  /// `rejection_reason`.
  final RejectionReason? rejectionReason;

  /// `verification_method`.
  final VerificationMethod? verificationMethod;

  /// `verified_at`.
  final DateTime? verifiedAt;

  /// `observed_at`.
  final DateTime observedAt;

  /// `created_at`.
  final DateTime createdAt;

  /// `visibility`.
  final ContentVisibility visibility;

  /// `note`.
  final String? note;

  /// `media`.
  final ObservationMediaOut media;

  /// `location`.
  final ObservationLocationOut location;

  /// `requested_location_visibility` (owner only).
  final LocationVisibility? requestedLocationVisibility;

  /// The species to show: confirmed, else suggested.
  ObservationSpeciesOut? get shownSpecies => species ?? suggestedSpecies;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'id': id,
    'user': user?.toJson(),
    'status': status.wire,
    'category_code': categoryCode,
    'species': species?.toJson(),
    'suggested_species': suggestedSpecies?.toJson(),
    'confidence_score': confidenceScore,
    'rejection_reason': rejectionReason?.wire,
    'verification_method': verificationMethod?.wire,
    'verified_at': verifiedAt == null ? null : utcIso(verifiedAt!),
    'observed_at': utcIso(observedAt),
    'created_at': utcIso(createdAt),
    'visibility': visibility.wire,
    'note': note,
    'media': media.toJson(),
    'location': location.toJson(),
    'requested_location_visibility': requestedLocationVisibility?.wire,
  };
}

/// `ObservationCardOut`: a public observation card
/// (`GET /species/{species_id}/observations`).
final class ObservationCardOut {
  /// Creates a card.
  const ObservationCardOut({
    required this.id,
    required this.species,
    required this.observedAt,
    required this.verifiedAt,
    required this.media,
    required this.observer,
    required this.location,
  });

  /// Parses an `ObservationCardOut` document.
  factory ObservationCardOut.fromJson(Map<String, Object?> json) =>
      ObservationCardOut(
        id: json.str('id'),
        species: ObservationSpeciesOut.fromJson(json.obj('species')),
        observedAt: json.time('observed_at'),
        verifiedAt: json.timeOrNull('verified_at'),
        media: ObservationMediaOut.fromJson(json.obj('media')),
        observer: PublicUserOut.fromJsonOrNull(json['observer']),
        location: json['location'] == null
            ? null
            : ObservationLocationOut.fromJson(json.obj('location')),
      );

  /// `id`.
  final String id;

  /// `species`.
  final ObservationSpeciesOut species;

  /// `observed_at`.
  final DateTime observedAt;

  /// `verified_at`.
  final DateTime? verifiedAt;

  /// `media`.
  final ObservationMediaOut media;

  /// `observer`.
  final PublicUserOut? observer;

  /// `location`.
  final ObservationLocationOut? location;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'id': id,
    'species': species.toJson(),
    'observed_at': utcIso(observedAt),
    'verified_at': verifiedAt == null ? null : utcIso(verifiedAt!),
    'media': media.toJson(),
    'observer': observer?.toJson(),
    'location': location?.toJson(),
  };
}

/// `ObservationCreate` body of `POST /observations`.
///
/// Holds the raw position: build it only in the upload feature, send it
/// only in this request, never log or persist it.
final class ObservationCreate {
  /// Creates the body.
  const ObservationCreate({
    required this.mediaId,
    required this.latitude,
    required this.longitude,
    required this.locationSource,
    required this.observedAt,
    this.altitudeM,
    this.coordinateUncertaintyM,
    this.categoryCode,
    this.suggestedSpeciesId,
    this.note,
    this.visibility = ContentVisibility.public,
    this.locationVisibility = LocationVisibility.generalized,
  });

  /// `media_id`.
  final String mediaId;

  /// `latitude`.
  final double latitude;

  /// `longitude`.
  final double longitude;

  /// `location_source`.
  final LocationSource locationSource;

  /// `observed_at` (sent as UTC with `Z`).
  final DateTime observedAt;

  /// `altitude_m` (measured GPS altitude only).
  final double? altitudeM;

  /// `coordinate_uncertainty_m`.
  final double? coordinateUncertaintyM;

  /// `category_code`.
  final String? categoryCode;

  /// `suggested_species_id`.
  final String? suggestedSpeciesId;

  /// `note` (at most 2000 characters; empty becomes null).
  final String? note;

  /// `visibility`.
  final ContentVisibility visibility;

  /// `location_visibility` (the app always sends it).
  final LocationVisibility locationVisibility;

  /// The request body. Optional fields without a value are left out
  /// (SCREENS.md S07-3: no `note` key when the note is empty).
  Map<String, Object?> toJson() {
    final trimmedNote = note?.trim();
    final cleanNote = (trimmedNote == null || trimmedNote.isEmpty)
        ? null
        : trimmedNote;
    return {
      'media_id': mediaId,
      'latitude': latitude,
      'longitude': longitude,
      'altitude_m': ?altitudeM,
      'coordinate_uncertainty_m': ?coordinateUncertaintyM,
      'location_source': locationSource.wire,
      'observed_at': utcIso(observedAt),
      'category_code': ?categoryCode,
      'suggested_species_id': ?suggestedSpeciesId,
      'note': ?cleanNote,
      'visibility': visibility.wire,
      'location_visibility': locationVisibility.wire,
    };
  }
}

/// `ObservationVisibilityUpdate` body of
/// `PATCH /observations/{observation_id}` (at least one field).
final class ObservationVisibilityUpdate {
  /// Creates the body.
  const ObservationVisibilityUpdate({this.visibility, this.locationVisibility})
    : assert(
        visibility != null || locationVisibility != null,
        'PATCH needs at least one field',
      );

  /// `visibility`.
  final ContentVisibility? visibility;

  /// `location_visibility`.
  final LocationVisibility? locationVisibility;

  /// The request body (only the fields that are set).
  Map<String, Object?> toJson() => {
    if (visibility != null) 'visibility': visibility!.wire,
    if (locationVisibility != null)
      'location_visibility': locationVisibility!.wire,
  };
}
