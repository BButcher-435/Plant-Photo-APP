/// Mutable records of the fake world. Only fakes under `lib/fake_api/` use
/// them; repositories turn them into API-shaped JSON.
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/core/models/user.dart';

/// A fake account.
final class FakeUser {
  /// Creates an account.
  FakeUser({
    required this.id,
    required this.email,
    required this.username,
    required this.displayName,
    required this.createdAt,
    this.role = UserRole.user,
    this.status = UserStatus.active,
    this.avatarUrl,
    this.specialties = const [],
    this.profileVisibility = ContentVisibility.public,
    this.bio,
    this.locationLabel,
  });

  /// `id`.
  final String id;

  /// `email`.
  String email;

  /// `username`.
  String username;

  /// `display_name`.
  String? displayName;

  /// Creation time.
  final DateTime createdAt;

  /// `role`.
  UserRole role;

  /// `status`.
  UserStatus status;

  /// `avatar_url`.
  String? avatarUrl;

  /// `specialties`.
  List<String> specialties;

  /// Settings `profile_visibility` (`private` profiles hide the observer on
  /// public observations).
  ContentVisibility profileVisibility;

  /// Profile `bio`.
  String? bio;

  /// Profile `location_label` (typed by the user, never derived from GPS).
  String? locationLabel;

  /// Whether other users can see this account at all.
  bool get isActive => status == UserStatus.active;

  /// The `UserMe` view.
  UserMe toMe() => UserMe(
    id: id,
    email: email,
    role: role,
    status: status,
    username: username,
    displayName: displayName,
    avatarUrl: avatarUrl,
    specialties: specialties,
  );

  /// The `PublicUserOut` view.
  PublicUserOut toPublic() => PublicUserOut(
    id: id,
    username: username,
    displayName: displayName,
    avatarUrl: avatarUrl,
  );
}

/// A fake species: the API detail document.
final class FakeSpecies {
  /// Creates a species.
  FakeSpecies(this.detail);

  /// The full `SpeciesDetail`.
  final SpeciesDetail detail;

  /// `id`.
  String get id => detail.id;

  /// The summary.
  SpeciesSummary get summary => detail.summary;

  /// Whether locations are generalised to at most resolution 6.
  bool get isSensitive =>
      summary.isLocationSensitive || summary.isEndemic || summary.isProtected;

  /// The brief inside observations.
  ObservationSpeciesOut toBrief() => ObservationSpeciesOut(
    id: summary.id,
    scientificName: summary.scientificName,
    commonNameTr: summary.commonNameTr,
    commonNameEn: summary.commonNameEn,
    categoryCode: summary.categoryCode,
    isEndemic: summary.isEndemic,
    isProtected: summary.isProtected,
    isLocationSensitive: summary.isLocationSensitive,
  );
}

/// A fake upload intent and its stored file.
final class FakeMedia {
  /// Creates a media record.
  FakeMedia({
    required this.id,
    required this.ownerId,
    required this.purpose,
    required this.contentType,
    required this.byteSize,
    required this.expiresAt,
    this.displayUrl,
  });

  /// `media_id`.
  final String id;

  /// Uploader.
  final String ownerId;

  /// `purpose`.
  final UploadPurpose purpose;

  /// `content_type`.
  final String contentType;

  /// `byte_size`.
  final int byteSize;

  /// Form expiry.
  final DateTime expiresAt;

  /// Whether the file arrived at the fake storage.
  bool uploaded = false;

  /// Whether a post, message, avatar or observation used it.
  bool used = false;

  /// The published derivative URL (`asset://` fixture in fake mode).
  String? displayUrl;
}

/// A fake observation with its private raw position.
final class FakeObservation {
  /// Creates an observation.
  FakeObservation({
    required this.id,
    required this.ownerId,
    required this.createdAt,
    required this.observedAt,
    required this.rawLatitude,
    required this.rawLongitude,
    required this.status,
    required this.visibility,
    required this.requestedLocationVisibility,
    required this.imageUrl,
    this.rawAltitudeM,
    this.categoryCode,
    this.speciesId,
    this.suggestedSpeciesId,
    this.note,
    this.verifiedAt,
    this.verificationMethod,
    this.rejectionReason,
    this.confidenceScore,
    this.followsLifecycle = false,
  });

  /// `id`.
  final String id;

  /// Owner user id.
  final String ownerId;

  /// `created_at`.
  final DateTime createdAt;

  /// `observed_at`.
  final DateTime observedAt;

  /// Raw latitude: never rendered for anyone but as the exact point of an
  /// `exact` location.
  final double rawLatitude;

  /// Raw longitude.
  final double rawLongitude;

  /// Raw GPS altitude.
  final double? rawAltitudeM;

  /// `status`.
  ObservationStatus status;

  /// `visibility`.
  ContentVisibility visibility;

  /// The visibility the owner asked for.
  LocationVisibility requestedLocationVisibility;

  /// The fixture image (thumb and display).
  final String imageUrl;

  /// `category_code`.
  String? categoryCode;

  /// Confirmed species id.
  String? speciesId;

  /// Suggested species id.
  String? suggestedSpeciesId;

  /// `note`.
  String? note;

  /// `verified_at`.
  DateTime? verifiedAt;

  /// `verification_method`.
  VerificationMethod? verificationMethod;

  /// `rejection_reason`.
  RejectionReason? rejectionReason;

  /// `confidence_score`.
  double? confidenceScore;

  /// Whether the clock-driven lifecycle after submit applies.
  final bool followsLifecycle;

  /// Soft delete flag.
  bool deleted = false;
}
