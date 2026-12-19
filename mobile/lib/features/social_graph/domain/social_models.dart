/// DTOs of profiles, the follow graph, blocks and reports
/// (openapi_phase4.json `ProfileOut`, `FollowUserOut`, `FollowRequestOut`,
/// `BlockedUserOut`, `ReportCreate`, `ReportReceiptOut`, `MyReportOut`).
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/user.dart';

/// `FollowStatus`.
enum FollowStatus {
  accepted('accepted'),
  pending('pending'),
  unknown('');

  const FollowStatus(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static FollowStatus fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);

  /// Parses a nullable response value (`null`: not following).
  static FollowStatus? fromWireOrNull(String? wire) =>
      wire == null ? null : fromWire(wire);
}

/// `ReportTargetType`.
enum ReportTargetType {
  user('user'),
  post('post'),
  comment('comment'),
  observation('observation'),
  message('message'),
  unknown('');

  const ReportTargetType(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static ReportTargetType fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `ReportReason`.
enum ReportReason {
  spam('spam'),
  harassment('harassment'),
  inappropriate('inappropriate'),
  misinformation('misinformation'),
  sensitiveLocation('sensitive_location'),
  copyright('copyright'),
  other('other'),
  unknown('');

  const ReportReason(this.wire);

  /// JSON value.
  final String wire;

  /// Reasons a user can pick (API order).
  static const List<ReportReason> selectable = [
    spam,
    harassment,
    inappropriate,
    misinformation,
    sensitiveLocation,
    copyright,
    other,
  ];

  /// Parses a response value.
  static ReportReason fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `ReportStatus`.
enum ReportStatus {
  open('open'),
  reviewing('reviewing'),
  actioned('actioned'),
  dismissed('dismissed'),
  unknown('');

  const ReportStatus(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static ReportStatus fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `ProfileOut`: a user's public profile as the caller may see it.
final class ProfileOut {
  /// Creates a profile.
  const ProfileOut({
    required this.id,
    required this.username,
    required this.displayName,
    required this.avatarUrl,
    required this.bio,
    required this.locationLabel,
    required this.profileVisibility,
    required this.followerCount,
    required this.followingCount,
    required this.postCount,
    required this.contentVisible,
    required this.isSelf,
    required this.viewerFollowStatus,
    required this.followsViewer,
  });

  /// Parses a `ProfileOut` document.
  factory ProfileOut.fromJson(Map<String, Object?> json) => ProfileOut(
    id: json.str('id'),
    username: json.str('username'),
    displayName: json.strOrNull('display_name'),
    avatarUrl: json.strOrNull('avatar_url'),
    bio: json.strOrNull('bio'),
    locationLabel: json.strOrNull('location_label'),
    profileVisibility: ContentVisibility.fromWire(
      json.strOrNull('profile_visibility'),
    ),
    followerCount: json.integer('follower_count'),
    followingCount: json.integer('following_count'),
    postCount: json.integer('post_count'),
    contentVisible: json.boolean('content_visible'),
    isSelf: json.boolean('is_self'),
    viewerFollowStatus: FollowStatus.fromWireOrNull(
      json.strOrNull('viewer_follow_status'),
    ),
    followsViewer: json.boolean('follows_viewer'),
  );

  /// `id`.
  final String id;

  /// `username`.
  final String username;

  /// `display_name`.
  final String? displayName;

  /// `avatar_url`.
  final String? avatarUrl;

  /// `bio`.
  final String? bio;

  /// `location_label` (typed by the user).
  final String? locationLabel;

  /// `profile_visibility`.
  final ContentVisibility profileVisibility;

  /// `follower_count`.
  final int followerCount;

  /// `following_count`.
  final int followingCount;

  /// `post_count`.
  final int postCount;

  /// `content_visible`: false for a private or followers-only profile the
  /// caller does not follow (show the header and the follow button only).
  final bool contentVisible;

  /// `is_self`.
  final bool isSelf;

  /// `viewer_follow_status` (`null`: the caller does not follow).
  final FollowStatus? viewerFollowStatus;

  /// `follows_viewer`.
  final bool followsViewer;

  /// Display name, or the username when empty.
  String get visibleName => (displayName == null || displayName!.trim().isEmpty)
      ? username
      : displayName!;

  /// The public user object of this profile.
  PublicUserOut get asPublicUser => PublicUserOut(
    id: id,
    username: username,
    displayName: displayName,
    avatarUrl: avatarUrl,
  );

  /// A copy with a new follow state and follower count.
  ProfileOut withFollow(FollowStatus? status, int followers) => ProfileOut(
    id: id,
    username: username,
    displayName: displayName,
    avatarUrl: avatarUrl,
    bio: bio,
    locationLabel: locationLabel,
    profileVisibility: profileVisibility,
    followerCount: followers,
    followingCount: followingCount,
    postCount: postCount,
    contentVisible:
        contentVisible ||
        profileVisibility == ContentVisibility.public ||
        status == FollowStatus.accepted,
    isSelf: isSelf,
    viewerFollowStatus: status,
    followsViewer: followsViewer,
  );
}

/// `FollowUserOut`: one row of a followers or following list.
final class FollowUserOut {
  /// Creates a row.
  const FollowUserOut({
    required this.user,
    required this.since,
    required this.viewerFollowStatus,
  });

  /// Parses a `FollowUserOut` document.
  factory FollowUserOut.fromJson(Map<String, Object?> json) => FollowUserOut(
    user: PublicUserOut.fromJson(json.obj('user')),
    since: json.time('since'),
    viewerFollowStatus: FollowStatus.fromWireOrNull(
      json.strOrNull('viewer_follow_status'),
    ),
  );

  /// The user.
  final PublicUserOut user;

  /// `since`.
  final DateTime since;

  /// Whether the caller follows this user.
  final FollowStatus? viewerFollowStatus;
}

/// `FollowRequestOut`: a pending request to follow the caller.
final class FollowRequestOut {
  /// Creates a request.
  const FollowRequestOut({required this.user, required this.requestedAt});

  /// Parses a `FollowRequestOut` document.
  factory FollowRequestOut.fromJson(Map<String, Object?> json) =>
      FollowRequestOut(
        user: PublicUserOut.fromJson(json.obj('user')),
        requestedAt: json.time('requested_at'),
      );

  /// Who asks.
  final PublicUserOut user;

  /// `requested_at`.
  final DateTime requestedAt;
}

/// `BlockedUserOut`: one blocked account.
final class BlockedUserOut {
  /// Creates a row.
  const BlockedUserOut({
    required this.userId,
    required this.user,
    required this.blockedAt,
  });

  /// Parses a `BlockedUserOut` document.
  factory BlockedUserOut.fromJson(Map<String, Object?> json) => BlockedUserOut(
    userId: json.str('user_id'),
    user: PublicUserOut.fromJsonOrNull(json['user']),
    blockedAt: json.time('blocked_at'),
  );

  /// `user_id` (also present when [user] is `null`).
  final String userId;

  /// The account, `null` when it is no longer active.
  final PublicUserOut? user;

  /// `blocked_at`.
  final DateTime blockedAt;
}

/// `ReportCreate` request body.
final class ReportCreate {
  /// Creates a request.
  const ReportCreate({
    required this.targetType,
    required this.targetId,
    required this.reason,
    this.details,
  });

  /// `target_type`.
  final ReportTargetType targetType;

  /// `target_id`.
  final String targetId;

  /// `reason`.
  final ReportReason reason;

  /// `details` (at most 2000 characters; omitted when empty).
  final String? details;

  /// Longest `details`.
  static const int maxDetails = 2000;

  /// The JSON body.
  Map<String, Object?> toJson() => {
    'target_type': targetType.wire,
    'target_id': targetId,
    'reason': reason.wire,
    if (details != null && details!.trim().isNotEmpty) 'details': details,
  };
}

/// `ReportReceiptOut`.
final class ReportReceiptOut {
  /// Creates a receipt.
  const ReportReceiptOut({
    required this.id,
    required this.status,
    required this.createdAt,
  });

  /// Parses a `ReportReceiptOut` document.
  factory ReportReceiptOut.fromJson(Map<String, Object?> json) =>
      ReportReceiptOut(
        id: json.str('id'),
        status: ReportStatus.fromWire(json.strOrNull('status')),
        createdAt: json.time('created_at'),
      );

  /// `id`.
  final String id;

  /// `status`.
  final ReportStatus status;

  /// `created_at`.
  final DateTime createdAt;
}

/// `MyReportOut`: one of the caller's reports.
final class MyReportOut {
  /// Creates a row.
  const MyReportOut({
    required this.id,
    required this.targetType,
    required this.targetId,
    required this.reason,
    required this.status,
    required this.createdAt,
    required this.handledAt,
  });

  /// Parses a `MyReportOut` document.
  factory MyReportOut.fromJson(Map<String, Object?> json) => MyReportOut(
    id: json.str('id'),
    targetType: ReportTargetType.fromWire(json.strOrNull('target_type')),
    targetId: json.str('target_id'),
    reason: ReportReason.fromWire(json.strOrNull('reason')),
    status: ReportStatus.fromWire(json.strOrNull('status')),
    createdAt: json.time('created_at'),
    handledAt: json.timeOrNull('handled_at'),
  );

  /// `id`.
  final String id;

  /// `target_type`.
  final ReportTargetType targetType;

  /// `target_id`.
  final String targetId;

  /// `reason`.
  final ReportReason reason;

  /// `status`.
  final ReportStatus status;

  /// `created_at`.
  final DateTime createdAt;

  /// `handled_at`.
  final DateTime? handledAt;
}
