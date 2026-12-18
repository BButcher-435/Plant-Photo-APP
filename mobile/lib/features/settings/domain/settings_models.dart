/// Settings DTOs (`GET|PATCH /settings`, `GET|PATCH /settings/notifications`,
/// `POST /settings/location-precision/apply`).
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/json_read.dart';

/// `ProfileVisibility`: who can see the profile content. New follows of a
/// `private` profile become follow requests.
enum ProfileVisibility {
  public('public'),
  followers('followers'),
  private('private'),
  unknown('');

  const ProfileVisibility(this.wire);

  /// JSON value.
  final String wire;

  /// The values a user can choose.
  static const List<ProfileVisibility> choices = [public, followers, private];

  /// Parses a response value.
  static ProfileVisibility fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `MessagePermission`: who may start a conversation with the user.
enum MessagePermission {
  everyone('everyone'),
  followers('followers'),
  nobody('nobody'),
  unknown('');

  const MessagePermission(this.wire);

  /// JSON value.
  final String wire;

  /// The values a user can choose.
  static const List<MessagePermission> choices = [everyone, followers, nobody];

  /// Parses a response value.
  static MessagePermission fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `ThemePreference`.
enum ThemePreference {
  system('system'),
  light('light'),
  dark('dark'),
  unknown('');

  const ThemePreference(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static ThemePreference fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// The location precisions a user can choose as the default.
const List<LocationVisibility> locationPrecisionChoices = [
  LocationVisibility.exact,
  LocationVisibility.generalized,
  LocationVisibility.hidden,
];

/// `SettingsOut`: the caller's preferences.
final class SettingsOut {
  /// Creates the settings.
  const SettingsOut({
    required this.profileVisibility,
    required this.locationPrecision,
    required this.messagesFrom,
    required this.showInLeaderboards,
    required this.showJournalPublicly,
    required this.language,
    required this.theme,
  });

  /// Parses a `SettingsOut` document.
  factory SettingsOut.fromJson(Map<String, Object?> json) => SettingsOut(
    profileVisibility: ProfileVisibility.fromWire(
      json.strOrNull('profile_visibility'),
    ),
    locationPrecision: LocationVisibility.fromWire(
      json.strOrNull('location_precision'),
    ),
    messagesFrom: MessagePermission.fromWire(json.strOrNull('messages_from')),
    showInLeaderboards: json.boolean('show_in_leaderboards'),
    showJournalPublicly: json.boolean('show_journal_publicly'),
    language: json.str('language'),
    theme: ThemePreference.fromWire(json.strOrNull('theme')),
  );

  /// The server defaults (until the first change).
  static const SettingsOut defaults = SettingsOut(
    profileVisibility: ProfileVisibility.public,
    locationPrecision: LocationVisibility.exact,
    messagesFrom: MessagePermission.followers,
    showInLeaderboards: true,
    showJournalPublicly: true,
    language: 'tr',
    theme: ThemePreference.system,
  );

  /// `profile_visibility`.
  final ProfileVisibility profileVisibility;

  /// `location_precision`: default location visibility of new observations.
  final LocationVisibility locationPrecision;

  /// `messages_from`.
  final MessagePermission messagesFrom;

  /// `show_in_leaderboards`.
  final bool showInLeaderboards;

  /// `show_journal_publicly`.
  final bool showJournalPublicly;

  /// `language` (`tr` or `en`; the demo shows Turkish only).
  final String language;

  /// `theme`.
  final ThemePreference theme;

  /// This document with [update] applied (fields that are `null` in
  /// [update] keep their value).
  SettingsOut apply(SettingsUpdate update) => SettingsOut(
    profileVisibility: update.profileVisibility ?? profileVisibility,
    locationPrecision: update.locationPrecision ?? locationPrecision,
    messagesFrom: update.messagesFrom ?? messagesFrom,
    showInLeaderboards: update.showInLeaderboards ?? showInLeaderboards,
    showJournalPublicly: update.showJournalPublicly ?? showJournalPublicly,
    language: update.language ?? language,
    theme: update.theme ?? theme,
  );

  /// The JSON document (used by fakes and tests).
  Map<String, Object?> toJson() => {
    'profile_visibility': profileVisibility.wire,
    'location_precision': locationPrecision.wire,
    'messages_from': messagesFrom.wire,
    'show_in_leaderboards': showInLeaderboards,
    'show_journal_publicly': showJournalPublicly,
    'language': language,
    'theme': theme.wire,
  };
}

/// `SettingsUpdate` body of `PATCH /settings`: only the given fields are
/// sent; none is nullable on the server, at least one is required.
final class SettingsUpdate {
  /// Creates an update.
  const SettingsUpdate({
    this.profileVisibility,
    this.locationPrecision,
    this.messagesFrom,
    this.showInLeaderboards,
    this.showJournalPublicly,
    this.language,
    this.theme,
  });

  /// `profile_visibility`.
  final ProfileVisibility? profileVisibility;

  /// `location_precision`.
  final LocationVisibility? locationPrecision;

  /// `messages_from`.
  final MessagePermission? messagesFrom;

  /// `show_in_leaderboards`.
  final bool? showInLeaderboards;

  /// `show_journal_publicly`.
  final bool? showJournalPublicly;

  /// `language`.
  final String? language;

  /// `theme`.
  final ThemePreference? theme;

  /// Whether nothing would change (the server answers 422 `empty_update`).
  bool get isEmpty => toJson().isEmpty;

  /// The request body (`unknown` enum members are never sent).
  Map<String, Object?> toJson() => {
    if (profileVisibility != null &&
        profileVisibility != ProfileVisibility.unknown)
      'profile_visibility': profileVisibility!.wire,
    if (locationPrecision != null &&
        locationPrecision != LocationVisibility.unknown)
      'location_precision': locationPrecision!.wire,
    if (messagesFrom != null && messagesFrom != MessagePermission.unknown)
      'messages_from': messagesFrom!.wire,
    'show_in_leaderboards': ?showInLeaderboards,
    'show_journal_publicly': ?showJournalPublicly,
    'language': ?language,
    if (theme != null && theme != ThemePreference.unknown) 'theme': theme!.wire,
  };
}

/// `NotificationPreferenceOut` / `NotificationPreferenceIn`: one
/// notification kind and whether it is shown in the app.
final class NotificationPreference {
  /// Creates a preference.
  const NotificationPreference({required this.kind, required this.inApp});

  /// Parses a `NotificationPreferenceOut` document.
  factory NotificationPreference.fromJson(Map<String, Object?> json) =>
      NotificationPreference(
        kind: json.str('kind'),
        inApp: json.boolean('in_app'),
      );

  /// `kind` (a `NotificationKind` value; unknown kinds are kept as text).
  final String kind;

  /// `in_app`.
  final bool inApp;

  /// The JSON document (request item and fake response item).
  Map<String, Object?> toJson() => {'kind': kind, 'in_app': inApp};
}

/// `NotificationPreferencesOut`: every kind with its switch.
final class NotificationPreferences {
  /// Creates the preferences.
  const NotificationPreferences({required this.channels, required this.items});

  /// Parses a `NotificationPreferencesOut` document.
  factory NotificationPreferences.fromJson(Map<String, Object?> json) =>
      NotificationPreferences(
        channels: json.strings('channels'),
        items: json.list('items', NotificationPreference.fromJson),
      );

  /// `channels` (the demo server has `in_app` only).
  final List<String> channels;

  /// `items` in API order.
  final List<NotificationPreference> items;

  /// A copy with the switch of [kind] set to [inApp].
  NotificationPreferences withKind(String kind, {required bool inApp}) =>
      NotificationPreferences(
        channels: channels,
        items: [
          for (final item in items)
            item.kind == kind
                ? NotificationPreference(kind: kind, inApp: inApp)
                : item,
        ],
      );

  /// The JSON document (used by fakes and tests).
  Map<String, Object?> toJson() => {
    'channels': channels,
    'items': [for (final item in items) item.toJson()],
  };
}

/// Every `NotificationKind` of openapi_phase4.json, in schema order.
const List<String> notificationKinds = [
  'observation_verified',
  'observation_rejected',
  'observation_in_review',
  'new_follower',
  'follow_request',
  'follow_accepted',
  'post_liked',
  'post_commented',
  'comment_replied',
  'badge_awarded',
  'contest_result',
  'message_received',
  'announcement',
  'support_ticket_answered',
];
