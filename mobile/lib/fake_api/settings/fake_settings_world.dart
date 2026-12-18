/// Fake state of the settings and account features: per-user settings and
/// notification switches, plus the account rules of the fake server.
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_records.dart';
import 'package:circuif/features/account/domain/account_models.dart';
import 'package:circuif/features/settings/domain/settings_models.dart';

/// Settings and account state attached to one [FakeBackend].
///
/// Users, sessions and the clock come from the backend; this world keeps
/// only what the backend does not have. It is cleared by
/// `FakeBackend.reseed()`.
///
/// Fake password rule: the fake server stores no passwords, so a current
/// password counts as correct when it has at least 10 characters (the same
/// rule as the fake login); shorter ones answer 403 `invalid_password`.
final class FakeSettingsWorld {
  FakeSettingsWorld._(this.backend) {
    backend.addResetListener(_reset);
  }

  static final Expando<FakeSettingsWorld> _worlds = Expando(
    'FakeSettingsWorld',
  );

  /// The world of [backend] (created on first use).
  static FakeSettingsWorld of(FakeBackend backend) =>
      _worlds[backend] ??= FakeSettingsWorld._(backend);

  /// The core fake world.
  final FakeBackend backend;

  final Map<String, SettingsOut> _settings = {};
  final Map<String, Map<String, bool>> _notifications = {};

  /// How many times the location precision was applied to existing
  /// observations (tests).
  int locationApplyCount = 0;

  void _reset() {
    _settings.clear();
    _notifications.clear();
    locationApplyCount = 0;
  }

  // ---------------------------------------------------------------- settings

  /// The settings of [user] (server defaults until the first change; the
  /// profile visibility mirrors the core record).
  SettingsOut settingsOf(FakeUser user) {
    final stored = _settings[user.id] ?? SettingsOut.defaults;
    return stored.apply(
      SettingsUpdate(profileVisibility: _profileOf(user.profileVisibility)),
    );
  }

  /// `PATCH /settings`.
  SettingsOut updateSettings(FakeUser user, SettingsUpdate update) {
    if (update.isEmpty) {
      throw const ProblemException(status: 422, code: 'empty_update');
    }
    final language = update.language;
    if (language != null && language != 'tr' && language != 'en') {
      throw const ProblemException(
        status: 422,
        code: 'request_validation_failed',
        errors: [
          FieldError(loc: ['body', 'language'], message: 'invalid language'),
        ],
      );
    }
    final next = settingsOf(user).apply(update);
    _settings[user.id] = next;
    final visibility = update.profileVisibility;
    if (visibility != null) {
      user.profileVisibility = switch (visibility) {
        ProfileVisibility.public => ContentVisibility.public,
        ProfileVisibility.followers => ContentVisibility.followers,
        ProfileVisibility.private ||
        ProfileVisibility.unknown => ContentVisibility.private,
      };
    }
    return next;
  }

  /// `POST /settings/location-precision/apply`: the fake applies the
  /// default at once to every observation of [user].
  void applyLocationPrecision(FakeUser user) {
    final precision = settingsOf(user).locationPrecision;
    for (final o in backend.observations.values) {
      if (o.ownerId == user.id) {
        o.requestedLocationVisibility = precision;
      }
    }
    locationApplyCount++;
  }

  static ProfileVisibility _profileOf(ContentVisibility v) => switch (v) {
    ContentVisibility.public => ProfileVisibility.public,
    ContentVisibility.followers => ProfileVisibility.followers,
    ContentVisibility.private => ProfileVisibility.private,
    ContentVisibility.unknown => ProfileVisibility.unknown,
  };

  // ----------------------------------------------------------- notifications

  /// `GET /settings/notifications`.
  NotificationPreferences notificationsOf(FakeUser user) {
    final switches = _notifications[user.id] ?? const <String, bool>{};
    return NotificationPreferences(
      channels: const ['in_app'],
      items: [
        for (final kind in notificationKinds)
          NotificationPreference(kind: kind, inApp: switches[kind] ?? true),
      ],
    );
  }

  /// `PATCH /settings/notifications`.
  NotificationPreferences updateNotifications(
    FakeUser user,
    List<NotificationPreference> items,
  ) {
    final kinds = items.map((i) => i.kind).toList();
    if (items.isEmpty ||
        items.length > 64 ||
        kinds.toSet().length != kinds.length ||
        kinds.any((k) => !notificationKinds.contains(k))) {
      throw const ProblemException(
        status: 422,
        code: 'request_validation_failed',
        errors: [FieldError(loc: ['body', 'items'], message: 'invalid items')],
      );
    }
    final switches = _notifications.putIfAbsent(user.id, () => {});
    for (final item in items) {
      switches[item.kind] = item.inApp;
    }
    return notificationsOf(user);
  }

  // ---------------------------------------------------------------- account

  /// The `AccountOut` of [user].
  AccountOut accountOf(FakeUser user) => AccountOut(
    id: user.id,
    email: user.email,
    role: user.role,
    status: user.status,
    username: user.username,
    displayName: user.displayName,
    bio: user.bio,
    locationLabel: user.locationLabel,
    avatarUrl: user.avatarUrl,
    specialties: user.specialties,
    createdAt: user.createdAt,
  );

  /// `PATCH /account/profile` with the server's validation rules.
  AccountOut updateProfile(FakeUser user, ProfileUpdate update) {
    if (update.isEmpty) {
      throw const ProblemException(status: 422, code: 'empty_update');
    }
    final body = update.toJson();
    final username = body['username'] as String?;
    if (body.containsKey('username')) {
      if (username == null ||
          username.length < AuthLimits.usernameMin ||
          username.length > AuthLimits.usernameMax ||
          !AuthLimits.usernamePattern.hasMatch(username)) {
        throw _invalid('username');
      }
      final other = backend.userByUsername(username);
      if (other != null && other.id != user.id) {
        throw const ProblemException(status: 409, code: 'username_taken');
      }
    }
    final displayName = body['display_name'] as String?;
    if ((displayName?.length ?? 0) > ProfileLimits.displayNameMax) {
      throw _invalid('display_name');
    }
    final bio = body['bio'] as String?;
    if ((bio?.length ?? 0) > ProfileLimits.bioMax) {
      throw _invalid('bio');
    }
    final label = body['location_label'] as String?;
    if (label != null &&
        (label.length > ProfileLimits.locationLabelMax ||
            label.contains('\n'))) {
      throw _invalid('location_label');
    }
    if (body.containsKey('username')) {
      user.username = username!;
    }
    if (body.containsKey('display_name')) {
      user.displayName = displayName;
    }
    if (body.containsKey('bio')) {
      user.bio = bio;
    }
    if (body.containsKey('location_label')) {
      user.locationLabel = label;
    }
    return accountOf(user);
  }

  static ProblemException _invalid(String field) => ProblemException(
    status: 422,
    code: 'request_validation_failed',
    errors: [
      FieldError(loc: ['body', field], message: 'invalid $field'),
    ],
  );

  /// `PUT /account/avatar`.
  AccountOut setAvatar(FakeUser user, String mediaId) {
    user.avatarUrl = backend.consumeMedia(user, mediaId, UploadPurpose.avatar);
    return accountOf(user);
  }

  /// `DELETE /account/avatar`.
  void removeAvatar(FakeUser user) => user.avatarUrl = null;

  /// Checks the current password (fake rule in the class comment).
  void requirePassword(String password) {
    if (password.length < AuthLimits.passwordMin) {
      throw const ProblemException(status: 403, code: 'invalid_password');
    }
  }

  /// `POST /account/password`: ends every session and issues a new pair.
  Map<String, Object?> changePassword(
    FakeUser user,
    String currentPassword,
    String newPassword,
  ) {
    requirePassword(currentPassword);
    final issues = <String>[
      if (newPassword.length < AuthLimits.passwordMin) 'too_short',
      if (newPassword.length > AuthLimits.passwordMax) 'too_long',
      if (FakeBackend.commonPasswords.contains(newPassword.toLowerCase()))
        'too_common',
    ];
    if (issues.isNotEmpty) {
      throw ProblemException(
        status: 422,
        code: 'weak_password',
        weakPasswordIssues: issues,
      );
    }
    backend.endAllSessions(user.id);
    return {'tokens': backend.issueTokens(user.id)};
  }

  /// `POST /account/freeze`.
  void freeze(FakeUser user, String password) {
    requirePassword(password);
    user.status = UserStatus.frozen;
    backend.endAllSessions(user.id);
  }

  /// `POST /account/delete`.
  void delete(FakeUser user, String password) {
    requirePassword(password);
    user.status = UserStatus.deleted;
    backend.endAllSessions(user.id);
    _settings.remove(user.id);
    _notifications.remove(user.id);
  }
}
