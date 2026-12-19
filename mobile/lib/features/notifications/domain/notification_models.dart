/// Notification DTOs (`NotificationOut`, `NotificationRefsOut`,
/// `UnreadCountOut`).
library;

import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/user.dart';

/// `NotificationKind`: selects the client template.
enum NotificationKind {
  /// An own observation was verified.
  observationVerified('observation_verified'),

  /// An own observation was rejected or its verification revoked.
  observationRejected('observation_rejected'),

  /// An own observation went to expert review.
  observationInReview('observation_in_review'),

  /// Someone followed the user.
  newFollower('new_follower'),

  /// Someone asked to follow the private profile.
  followRequest('follow_request'),

  /// A follow request of the user was accepted.
  followAccepted('follow_accepted'),

  /// A post of the user was liked.
  postLiked('post_liked'),

  /// A post of the user got a comment.
  postCommented('post_commented'),

  /// A comment of the user got a reply.
  commentReplied('comment_replied'),

  /// A badge was awarded.
  badgeAwarded('badge_awarded'),

  /// A joined contest was finalised.
  contestResult('contest_result'),

  /// A direct message arrived.
  messageReceived('message_received'),

  /// An announcement was published.
  announcement('announcement'),

  /// Staff answered a support ticket.
  supportTicketAnswered('support_ticket_answered'),

  /// A kind this app version does not know.
  unknown('');

  const NotificationKind(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a kind; unknown values map to [unknown].
  static NotificationKind fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `BadgeBriefOut` as a notification names it.
final class NotificationBadgeRef {
  /// Creates a badge reference.
  const NotificationBadgeRef({
    required this.id,
    required this.code,
    required this.nameTr,
    required this.nameEn,
    required this.tier,
    required this.iconUrl,
    required this.isActive,
  });

  /// Parses a `BadgeBriefOut` document.
  factory NotificationBadgeRef.fromJson(Map<String, Object?> json) =>
      NotificationBadgeRef(
        id: json.str('id'),
        code: json.str('code'),
        nameTr: json.str('name_tr'),
        nameEn: json.str('name_en'),
        tier: json.str('tier'),
        iconUrl: json.strOrNull('icon_url'),
        isActive: json.boolean('is_active'),
      );

  /// `id`.
  final String id;

  /// `code`.
  final String code;

  /// `name_tr`.
  final String nameTr;

  /// `name_en`.
  final String nameEn;

  /// `tier` as sent (`bronze`, `silver`, `gold`, `platinum`, `special`).
  final String tier;

  /// `icon_url`.
  final String? iconUrl;

  /// `is_active`.
  final bool isActive;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'id': id,
    'code': code,
    'name_tr': nameTr,
    'name_en': nameEn,
    'tier': tier,
    'icon_url': iconUrl,
    'is_active': isActive,
  };
}

/// `ContestRefOut`: a contest a notification names.
final class NotificationContestRef {
  /// Creates a contest reference.
  const NotificationContestRef({required this.slug, required this.title});

  /// Parses a `ContestRefOut` document.
  factory NotificationContestRef.fromJson(Map<String, Object?> json) =>
      NotificationContestRef(slug: json.str('slug'), title: json.str('title'));

  /// `slug`.
  final String slug;

  /// `title`.
  final String title;

  /// The JSON document.
  Map<String, Object?> toJson() => {'slug': slug, 'title': title};
}

/// `AnnouncementRefOut`: an announcement a notification names.
final class NotificationAnnouncementRef {
  /// Creates an announcement reference.
  const NotificationAnnouncementRef({required this.id, required this.title});

  /// Parses an `AnnouncementRefOut` document.
  factory NotificationAnnouncementRef.fromJson(Map<String, Object?> json) =>
      NotificationAnnouncementRef(id: json.str('id'), title: json.str('title'));

  /// `id`.
  final String id;

  /// `title`.
  final String title;

  /// The JSON document.
  Map<String, Object?> toJson() => {'id': id, 'title': title};
}

/// `NotificationRefsOut`: the items the payload names, rendered now.
final class NotificationRefsOut {
  /// Creates references.
  const NotificationRefsOut({
    this.species,
    this.badge,
    this.contest,
    this.announcement,
  });

  /// Parses a `NotificationRefsOut` document.
  factory NotificationRefsOut.fromJson(Map<String, Object?> json) =>
      NotificationRefsOut(
        species: json['species'] == null
            ? null
            : ObservationSpeciesOut.fromJson(json.obj('species')),
        badge: json['badge'] == null
            ? null
            : NotificationBadgeRef.fromJson(json.obj('badge')),
        contest: json['contest'] == null
            ? null
            : NotificationContestRef.fromJson(json.obj('contest')),
        announcement: json['announcement'] == null
            ? null
            : NotificationAnnouncementRef.fromJson(json.obj('announcement')),
      );

  /// `species`.
  final ObservationSpeciesOut? species;

  /// `badge`.
  final NotificationBadgeRef? badge;

  /// `contest`.
  final NotificationContestRef? contest;

  /// `announcement`.
  final NotificationAnnouncementRef? announcement;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'species': species?.toJson(),
    'badge': badge?.toJson(),
    'contest': contest?.toJson(),
    'announcement': announcement?.toJson(),
  };
}

/// `NotificationOut`: one in-app notification of the caller.
final class NotificationOut {
  /// Creates a notification.
  const NotificationOut({
    required this.id,
    required this.kind,
    required this.payload,
    required this.actor,
    required this.refs,
    required this.createdAt,
    required this.readAt,
  });

  /// Parses a `NotificationOut` document.
  factory NotificationOut.fromJson(Map<String, Object?> json) =>
      NotificationOut(
        id: json.str('id'),
        kind: NotificationKind.fromWire(json.strOrNull('kind')),
        payload: Map.unmodifiable(json.obj('payload')),
        actor: PublicUserOut.fromJsonOrNull(json['actor']),
        refs: json['refs'] == null
            ? const NotificationRefsOut()
            : NotificationRefsOut.fromJson(json.obj('refs')),
        createdAt: json.time('created_at'),
        readAt: json.timeOrNull('read_at'),
      );

  /// `id`.
  final String id;

  /// `kind`.
  final NotificationKind kind;

  /// `payload`: ids and codes of the template.
  final Map<String, Object?> payload;

  /// `actor`: the user who caused a social notification, or `null`.
  final PublicUserOut? actor;

  /// `refs`.
  final NotificationRefsOut refs;

  /// `created_at`.
  final DateTime createdAt;

  /// `read_at` (`null` while unread).
  final DateTime? readAt;

  /// Whether the notification is unread.
  bool get isUnread => readAt == null;

  /// A string value of the payload, or `null`.
  String? payloadString(String key) {
    final value = payload[key];
    return value is String && value.isNotEmpty ? value : null;
  }

  /// An integer value of the payload, or `null`.
  int? payloadInt(String key) {
    final value = payload[key];
    return value is num ? value.toInt() : null;
  }

  /// A number of the payload, or `null`.
  double? payloadDouble(String key) {
    final value = payload[key];
    return value is num ? value.toDouble() : null;
  }

  /// A boolean of the payload (`false` when absent).
  bool payloadFlag(String key) => payload[key] == true;

  /// A copy with [readAt].
  NotificationOut withReadAt(DateTime? readAt) => NotificationOut(
    id: id,
    kind: kind,
    payload: payload,
    actor: actor,
    refs: refs,
    createdAt: createdAt,
    readAt: readAt,
  );

  /// The JSON document (fakes and tests).
  Map<String, Object?> toJson() => {
    'id': id,
    'kind': kind.wire,
    'payload': payload,
    'actor': actor?.toJson(),
    'refs': refs.toJson(),
    'created_at': utcIso(createdAt),
    'read_at': readAt == null ? null : utcIso(readAt!),
  };
}
