/// Account DTOs (`GET /account`, `PATCH /account/profile`,
/// `PUT /account/avatar`, `POST /account/password|freeze|delete`).
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/user.dart';

/// `AccountOut`: the caller's own account with its full profile.
final class AccountOut {
  /// Creates an account document.
  const AccountOut({
    required this.id,
    required this.email,
    required this.role,
    required this.status,
    required this.username,
    required this.displayName,
    required this.bio,
    required this.locationLabel,
    required this.avatarUrl,
    required this.specialties,
    required this.createdAt,
  });

  /// Parses an `AccountOut` document.
  factory AccountOut.fromJson(Map<String, Object?> json) => AccountOut(
    id: json.str('id'),
    email: json.str('email'),
    role: UserRole.fromWire(json.strOrNull('role')),
    status: UserStatus.fromWire(json.strOrNull('status')),
    username: json.str('username'),
    displayName: json.strOrNull('display_name'),
    bio: json.strOrNull('bio'),
    locationLabel: json.strOrNull('location_label'),
    avatarUrl: json.strOrNull('avatar_url'),
    specialties: json['specialties'] == null
        ? const []
        : json.strings('specialties'),
    createdAt: json.time('created_at'),
  );

  /// `id`.
  final String id;

  /// `email`. Never log it.
  final String email;

  /// `role`.
  final UserRole role;

  /// `status`.
  final UserStatus status;

  /// `username`.
  final String username;

  /// `display_name`.
  final String? displayName;

  /// `bio`.
  final String? bio;

  /// `location_label`: a place name typed by the user, never derived from
  /// GPS.
  final String? locationLabel;

  /// `avatar_url`.
  final String? avatarUrl;

  /// `specialties`.
  final List<String> specialties;

  /// `created_at`.
  final DateTime createdAt;

  /// The session user built from this account.
  UserMe toUserMe() => UserMe(
    id: id,
    email: email,
    role: role,
    status: status,
    username: username,
    displayName: displayName,
    avatarUrl: avatarUrl,
    specialties: specialties,
  );

  /// The JSON document (used by fakes and tests).
  Map<String, Object?> toJson() => {
    'id': id,
    'email': email,
    'role': role.wire,
    'status': status.wire,
    'username': username,
    'display_name': displayName,
    'bio': bio,
    'location_label': locationLabel,
    'avatar_url': avatarUrl,
    'specialties': specialties,
    'created_at': utcIso(createdAt),
  };
}

/// `ProfileUpdate` body of `PATCH /account/profile`.
///
/// A `null` field is not sent. For [displayName], [bio] and
/// [locationLabel] a blank text clears the value (sent as `null`);
/// [username] cannot be cleared.
final class ProfileUpdate {
  /// Creates an update.
  const ProfileUpdate({
    this.displayName,
    this.username,
    this.bio,
    this.locationLabel,
  });

  /// `display_name` (at most 80 characters).
  final String? displayName;

  /// `username` (3-30 characters of `[A-Za-z0-9_.]`).
  final String? username;

  /// `bio` (at most 500 characters).
  final String? bio;

  /// `location_label` (one line, at most 120 characters).
  final String? locationLabel;

  /// Whether nothing would change (the server answers 422 `empty_update`).
  bool get isEmpty =>
      displayName == null &&
      username == null &&
      bio == null &&
      locationLabel == null;

  static String? _clearable(String value) {
    final trimmed = value.trim();
    return trimmed.isEmpty ? null : trimmed;
  }

  /// The request body.
  Map<String, Object?> toJson() => {
    if (displayName != null) 'display_name': _clearable(displayName!),
    if (username != null) 'username': username!.trim(),
    if (bio != null) 'bio': _clearable(bio!),
    if (locationLabel != null) 'location_label': _clearable(locationLabel!),
  };
}

/// Client-side limits of the profile form (openapi `ProfileUpdate`).
abstract final class ProfileLimits {
  /// `display_name` maximum.
  static const int displayNameMax = 80;

  /// `bio` maximum.
  static const int bioMax = 500;

  /// `location_label` maximum.
  static const int locationLabelMax = 120;
}

/// `PasswordChangedOut`: the new session after a password change.
final class PasswordChangedOut {
  /// Creates the document.
  const PasswordChangedOut({required this.tokens});

  /// Parses a `PasswordChangedOut` document.
  factory PasswordChangedOut.fromJson(Map<String, Object?> json) =>
      PasswordChangedOut(tokens: TokenPair.fromJson(json.obj('tokens')));

  /// `tokens`: replaces the stored tokens (every other session ended).
  final TokenPair tokens;
}
