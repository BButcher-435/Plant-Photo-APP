/// Account, public user and token DTOs (`UserMe`, `PublicUserOut`,
/// `TokenPair`, `AuthResponse` and the auth request bodies).
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/json_read.dart';

/// `UserMe`: the caller's own account.
final class UserMe {
  /// Creates a [UserMe].
  const UserMe({
    required this.id,
    required this.email,
    required this.role,
    required this.status,
    required this.username,
    required this.displayName,
    required this.avatarUrl,
    required this.specialties,
  });

  /// Parses a `UserMe` document.
  factory UserMe.fromJson(Map<String, Object?> json) => UserMe(
    id: json.str('id'),
    email: json.str('email'),
    role: UserRole.fromWire(json.strOrNull('role')),
    status: UserStatus.fromWire(json.strOrNull('status')),
    username: json.str('username'),
    displayName: json.strOrNull('display_name'),
    avatarUrl: json.strOrNull('avatar_url'),
    specialties: json['specialties'] == null
        ? const []
        : json.strings('specialties'),
  );

  /// `id` (uuid).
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

  /// `avatar_url`.
  final String? avatarUrl;

  /// `specialties`: category codes an expert may decide.
  final List<String> specialties;

  /// Whether the account may use the expert review panel.
  bool get isExpert => role == UserRole.expert;

  /// Whether the account is a moderator.
  bool get isModerator => role == UserRole.moderator;

  /// The name to show: the display name, else the username.
  String get visibleName => (displayName == null || displayName!.trim().isEmpty)
      ? username
      : displayName!;

  /// The public view of this account.
  PublicUserOut toPublic() => PublicUserOut(
    id: id,
    username: username,
    displayName: displayName,
    avatarUrl: avatarUrl,
  );

  /// The JSON document (used by fakes and tests).
  Map<String, Object?> toJson() => {
    'id': id,
    'email': email,
    'role': role.wire,
    'status': status.wire,
    'username': username,
    'display_name': displayName,
    'avatar_url': avatarUrl,
    'specialties': specialties,
  };

  /// A copy with some fields replaced.
  UserMe copyWith({
    UserRole? role,
    UserStatus? status,
    String? username,
    String? displayName,
    String? avatarUrl,
    bool clearAvatar = false,
    List<String>? specialties,
  }) => UserMe(
    id: id,
    email: email,
    role: role ?? this.role,
    status: status ?? this.status,
    username: username ?? this.username,
    displayName: displayName ?? this.displayName,
    avatarUrl: clearAvatar ? null : (avatarUrl ?? this.avatarUrl),
    specialties: specialties ?? this.specialties,
  );
}

/// `PublicUserOut`: another user as responses render them.
///
/// The schemas `ObservationUserOut`, `FeedAuthorOut` and `MapUserOut` have
/// the same fields and share this class.
final class PublicUserOut {
  /// Creates a [PublicUserOut].
  const PublicUserOut({
    required this.id,
    required this.username,
    required this.displayName,
    required this.avatarUrl,
  });

  /// Parses a `PublicUserOut` document.
  factory PublicUserOut.fromJson(Map<String, Object?> json) => PublicUserOut(
    id: json.str('id'),
    username: json.str('username'),
    displayName: json.strOrNull('display_name'),
    avatarUrl: json.strOrNull('avatar_url'),
  );

  /// Parses a nullable user field (`null` for deleted, frozen, banned or
  /// blocked accounts).
  static PublicUserOut? fromJsonOrNull(Object? json) =>
      json == null ? null : PublicUserOut.fromJson(asJsonMap(json, 'user'));

  /// `id` (uuid).
  final String id;

  /// `username`.
  final String username;

  /// `display_name`.
  final String? displayName;

  /// `avatar_url`.
  final String? avatarUrl;

  /// The name to show: the display name, else the username.
  String get visibleName => (displayName == null || displayName!.trim().isEmpty)
      ? username
      : displayName!;

  /// The JSON document (used by fakes and tests).
  Map<String, Object?> toJson() => {
    'id': id,
    'username': username,
    'display_name': displayName,
    'avatar_url': avatarUrl,
  };
}

/// `TokenPair`.
final class TokenPair {
  /// Creates a [TokenPair].
  const TokenPair({
    required this.accessToken,
    required this.expiresIn,
    required this.refreshToken,
    required this.refreshExpiresIn,
    this.tokenType = 'bearer',
  });

  /// Parses a `TokenPair` document.
  factory TokenPair.fromJson(Map<String, Object?> json) => TokenPair(
    accessToken: json.str('access_token'),
    expiresIn: json.integer('expires_in'),
    refreshToken: json.str('refresh_token'),
    refreshExpiresIn: json.integer('refresh_expires_in'),
    tokenType: json.strOrNull('token_type') ?? 'bearer',
  );

  /// `access_token`. Memory only; never log it.
  final String accessToken;

  /// `expires_in` in seconds, counted from the moment the response arrived.
  final int expiresIn;

  /// `refresh_token`. Stored only in secure storage; never log it.
  final String refreshToken;

  /// `refresh_expires_in` in seconds.
  final int refreshExpiresIn;

  /// `token_type` (always `bearer`).
  final String tokenType;

  /// The JSON document (used by fakes and tests).
  Map<String, Object?> toJson() => {
    'access_token': accessToken,
    'token_type': tokenType,
    'expires_in': expiresIn,
    'refresh_token': refreshToken,
    'refresh_expires_in': refreshExpiresIn,
  };
}

/// `AuthResponse`: answer of register, login and reactivate.
final class AuthResponse {
  /// Creates an [AuthResponse].
  const AuthResponse({required this.user, required this.tokens});

  /// Parses an `AuthResponse` document.
  factory AuthResponse.fromJson(Map<String, Object?> json) => AuthResponse(
    user: UserMe.fromJson(json.obj('user')),
    tokens: TokenPair.fromJson(json.obj('tokens')),
  );

  /// `user`.
  final UserMe user;

  /// `tokens`.
  final TokenPair tokens;
}

/// `LoginRequest` body of `POST /auth/login`.
final class LoginRequest {
  /// Creates a [LoginRequest].
  const LoginRequest({required this.email, required this.password});

  /// `email`.
  final String email;

  /// `password`. Never log it.
  final String password;

  /// The request body.
  Map<String, Object?> toJson() => {'email': email, 'password': password};
}

/// `ReactivateRequest` body of `POST /auth/reactivate`.
final class ReactivateRequest {
  /// Creates a [ReactivateRequest].
  const ReactivateRequest({required this.email, required this.password});

  /// `email`.
  final String email;

  /// `password`. Never log it.
  final String password;

  /// The request body.
  Map<String, Object?> toJson() => {'email': email, 'password': password};
}

/// `RegisterRequest` body of `POST /auth/register`.
final class RegisterRequest {
  /// Creates a [RegisterRequest].
  const RegisterRequest({
    required this.email,
    required this.password,
    required this.username,
    this.displayName,
  });

  /// `email`.
  final String email;

  /// `password`. Never log it.
  final String password;

  /// `username` (3-30 characters of `[A-Za-z0-9_.]`).
  final String username;

  /// `display_name` (at most 80 characters; omitted when empty).
  final String? displayName;

  /// The request body. An empty or missing display name is left out of the
  /// body (the server then derives it from the username).
  Map<String, Object?> toJson() {
    final name = displayName?.trim();
    return {
      'email': email.trim(),
      'password': password,
      'username': username.trim(),
      if (name != null && name.isNotEmpty) 'display_name': name,
    };
  }
}

/// Client-side limits of the auth forms (API_NOTES.md section 3).
abstract final class AuthLimits {
  /// Minimum password length.
  static const int passwordMin = 10;

  /// Maximum password length.
  static const int passwordMax = 256;

  /// Minimum username length.
  static const int usernameMin = 3;

  /// Maximum username length.
  static const int usernameMax = 30;

  /// Maximum display name length.
  static const int displayNameMax = 80;

  /// Allowed username characters.
  static final RegExp usernamePattern = RegExp(r'^[A-Za-z0-9_.]+$');
}
