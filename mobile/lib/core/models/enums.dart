/// Wire enums shared by several features.
///
/// Every enum carries its JSON value in [wire]. Enums that appear in
/// responses have an `unknown` member, used for values a newer server may
/// send; `unknown` is never sent in a request.
library;

import 'package:circuif/core/models/json_read.dart';

/// `UserRole`.
enum UserRole {
  user('user'),
  expert('expert'),
  moderator('moderator'),
  unknown('');

  const UserRole(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static UserRole fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `UserStatus`.
enum UserStatus {
  active('active'),
  frozen('frozen'),
  banned('banned'),
  deleted('deleted'),
  unknown('');

  const UserStatus(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static UserStatus fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `ObservationStatus`.
enum ObservationStatus {
  pending('pending'),
  processing('processing'),
  verified('verified'),
  expertReview('expert_review'),
  rejected('rejected'),
  unknown('');

  const ObservationStatus(this.wire);

  /// JSON value.
  final String wire;

  /// Whether automatic verification is still running.
  bool get isInProgress => this == pending || this == processing;

  /// Parses a response value.
  static ObservationStatus fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `LocationVisibility`.
enum LocationVisibility {
  exact('exact'),
  generalized('generalized'),
  hidden('hidden'),
  unknown('');

  const LocationVisibility(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static LocationVisibility fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `ContentVisibility`.
enum ContentVisibility {
  public('public'),
  followers('followers'),
  private('private'),
  unknown('');

  const ContentVisibility(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static ContentVisibility fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `LocationSource` (request only).
enum LocationSource {
  exif('exif'),
  deviceGps('device_gps'),
  manual('manual');

  const LocationSource(this.wire);

  /// JSON value.
  final String wire;
}

/// `RejectionReason`.
enum RejectionReason {
  duplicate('duplicate'),
  notNature('not_nature'),
  lowQuality('low_quality'),
  misidentified('misidentified'),
  outOfRange('out_of_range'),
  inappropriate('inappropriate'),
  other('other'),
  unknown('');

  const RejectionReason(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static RejectionReason fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `VerificationMethod`.
enum VerificationMethod {
  automatic('automatic'),
  expert('expert'),
  community('community'),
  unknown('');

  const VerificationMethod(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static VerificationMethod fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `EntityKind`.
enum EntityKind {
  biological('biological'),
  geological('geological'),
  landform('landform'),
  unknown('');

  const EntityKind(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static EntityKind fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `IucnStatus`.
enum IucnStatus {
  ne('NE'),
  dd('DD'),
  lc('LC'),
  nt('NT'),
  vu('VU'),
  en('EN'),
  cr('CR'),
  ew('EW'),
  ex('EX'),
  unknown('');

  const IucnStatus(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static IucnStatus fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `TaxonRank`.
enum TaxonRank {
  kingdom('kingdom'),
  phylum('phylum'),
  className('class'),
  order('order'),
  family('family'),
  genus('genus'),
  species('species'),
  subspecies('subspecies'),
  variety('variety'),
  form('form'),
  unknown('');

  const TaxonRank(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static TaxonRank fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `UploadPurpose` (request only).
enum UploadPurpose {
  observation('observation'),
  post('post'),
  message('message'),
  avatar('avatar');

  const UploadPurpose(this.wire);

  /// JSON value.
  final String wire;
}
