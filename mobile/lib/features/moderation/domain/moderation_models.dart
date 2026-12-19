/// DTOs of the moderator panel (openapi_phase4.json `AdminReportOut`,
/// `AdminReportDetailOut`, `ReportTargetPreviewOut` and its previews,
/// `ResolveRequest`, `ResolutionOut`, `ModerationNoteIn`, `AdminUserOut`).
///
/// Previews carry only what the API returns: never an e-mail address, never
/// a raw location (an observation preview has its public location only).
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';

/// `ReportSource`: who filed a report.
enum ReportSource {
  /// A user reported the target.
  user('user'),

  /// The moderation pipeline held the content.
  system('system'),

  /// A value this app version does not know.
  unknown('');

  const ReportSource(this.wire);

  /// JSON value.
  final String wire;

  /// Values a moderator can filter by.
  static const List<ReportSource> selectable = [user, system];

  /// Parses a response value.
  static ReportSource fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `ModerationAction`: how the reports of a target were resolved.
enum ModerationAction {
  /// The reports are dismissed; a held target is published.
  dismiss('dismiss'),

  /// The target is taken down.
  removeContent('remove_content'),

  /// The target is taken down and its owner banned.
  banUser('ban_user'),

  /// A value this app version does not know (never sent).
  unknown('');

  const ModerationAction(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static ModerationAction fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);

  /// Parses a nullable response value (`null`: not handled yet).
  static ModerationAction? fromWireOrNull(String? wire) =>
      wire == null ? null : fromWire(wire);
}

/// Report statuses a moderator can list (`status` query of
/// `GET /admin/reports`); `null` there means the open queue.
const List<ReportStatus> moderationQueueStatuses = [
  ReportStatus.open,
  ReportStatus.actioned,
  ReportStatus.dismissed,
];

/// `AdminUserOut`: an account as moderators see it (never the e-mail).
final class AdminUserOut {
  /// Creates an account view.
  const AdminUserOut({
    required this.id,
    required this.username,
    required this.role,
    required this.status,
  });

  /// Parses an `AdminUserOut` document.
  factory AdminUserOut.fromJson(Map<String, Object?> json) => AdminUserOut(
    id: json.str('id'),
    username: json.strOrNull('username'),
    role: UserRole.fromWire(json.strOrNull('role')),
    status: UserStatus.fromWire(json.strOrNull('status')),
  );

  /// `id`.
  final String id;

  /// `username` (`null` for an erased account).
  final String? username;

  /// `role`.
  final UserRole role;

  /// `status`.
  final UserStatus status;

  /// Whether the account is staff that cannot be banned.
  bool get isModerator => role == UserRole.moderator;
}

/// `AdminReportOut`: a report in the moderation queue.
final class AdminReportOut {
  /// Creates a report.
  const AdminReportOut({
    required this.id,
    required this.source,
    required this.targetType,
    required this.targetId,
    required this.reason,
    required this.priority,
    required this.details,
    required this.ruleName,
    required this.status,
    required this.action,
    required this.createdAt,
    required this.handledAt,
    required this.resolutionNote,
    required this.reporter,
    required this.targetOwner,
    required this.handledBy,
    required this.openReportsOnTarget,
  });

  /// Parses an `AdminReportOut` document.
  factory AdminReportOut.fromJson(Map<String, Object?> json) => AdminReportOut(
    id: json.str('id'),
    source: ReportSource.fromWire(json.strOrNull('source')),
    targetType: ReportTargetType.fromWire(json.strOrNull('target_type')),
    targetId: json.str('target_id'),
    reason: ReportReason.fromWire(json.strOrNull('reason')),
    priority: json.integer('priority'),
    details: json.strOrNull('details'),
    ruleName: json.strOrNull('rule_name'),
    status: ReportStatus.fromWire(json.strOrNull('status')),
    action: ModerationAction.fromWireOrNull(json.strOrNull('action')),
    createdAt: json.time('created_at'),
    handledAt: json.timeOrNull('handled_at'),
    resolutionNote: json.strOrNull('resolution_note'),
    reporter: _userOrNull(json, 'reporter'),
    targetOwner: _userOrNull(json, 'target_owner'),
    handledBy: _userOrNull(json, 'handled_by'),
    openReportsOnTarget: json.integer('open_reports_on_target'),
  );

  /// `id`.
  final String id;

  /// `source`.
  final ReportSource source;

  /// `target_type`.
  final ReportTargetType targetType;

  /// `target_id`.
  final String targetId;

  /// `reason`.
  final ReportReason reason;

  /// `priority` (0 is the most urgent).
  final int priority;

  /// `details` written by the reporter.
  final String? details;

  /// `rule_name` of a system report.
  final String? ruleName;

  /// `status`.
  final ReportStatus status;

  /// `action` of a handled report.
  final ModerationAction? action;

  /// `created_at`.
  final DateTime createdAt;

  /// `handled_at`.
  final DateTime? handledAt;

  /// `resolution_note` (internal note of the moderator).
  final String? resolutionNote;

  /// `reporter` (`null` for system reports and erased accounts).
  final AdminUserOut? reporter;

  /// `target_owner`.
  final AdminUserOut? targetOwner;

  /// `handled_by`.
  final AdminUserOut? handledBy;

  /// `open_reports_on_target`.
  final int openReportsOnTarget;

  /// Whether the report still waits for a decision.
  bool get isOpen =>
      status == ReportStatus.open || status == ReportStatus.reviewing;
}

/// `ReportImageOut`: an EXIF-free derivative of a reported image.
final class ReportImageOut {
  /// Creates an image.
  const ReportImageOut({
    required this.thumbUrl,
    required this.displayUrl,
    required this.width,
    required this.height,
    required this.expiresAt,
  });

  /// Parses a `ReportImageOut` document.
  factory ReportImageOut.fromJson(Map<String, Object?> json) => ReportImageOut(
    thumbUrl: json.strOrNull('thumb_url'),
    displayUrl: json.strOrNull('display_url'),
    width: json.integerOrNull('width'),
    height: json.integerOrNull('height'),
    expiresAt: json.timeOrNull('expires_at'),
  );

  /// `thumb_url`.
  final String? thumbUrl;

  /// `display_url`.
  final String? displayUrl;

  /// `width`.
  final int? width;

  /// `height`.
  final int? height;

  /// `expires_at` of a presigned URL.
  final DateTime? expiresAt;
}

/// `ReportPostPreviewOut`.
final class ReportPostPreviewOut {
  /// Creates a preview.
  const ReportPostPreviewOut({
    required this.id,
    required this.kind,
    required this.body,
    required this.status,
    required this.visibility,
    required this.deleted,
    required this.observationId,
    required this.createdAt,
    required this.media,
  });

  /// Parses a `ReportPostPreviewOut` document.
  factory ReportPostPreviewOut.fromJson(Map<String, Object?> json) =>
      ReportPostPreviewOut(
        id: json.str('id'),
        kind: PostKind.fromWire(json.strOrNull('kind')),
        body: json.strOrNull('body'),
        status: ContentStatus.fromWire(json.strOrNull('status')),
        visibility: ContentVisibility.fromWire(json.strOrNull('visibility')),
        deleted: json.boolean('deleted'),
        observationId: json.strOrNull('observation_id'),
        createdAt: json.time('created_at'),
        media: json['media'] == null
            ? const []
            : json.list('media', ReportImageOut.fromJson),
      );

  /// `id`.
  final String id;

  /// `kind`.
  final PostKind kind;

  /// `body`.
  final String? body;

  /// `status`.
  final ContentStatus status;

  /// `visibility`.
  final ContentVisibility visibility;

  /// `deleted` by its author.
  final bool deleted;

  /// `observation_id` of an observation post.
  final String? observationId;

  /// `created_at`.
  final DateTime createdAt;

  /// `media` (photo posts).
  final List<ReportImageOut> media;
}

/// `ReportCommentPreviewOut`.
final class ReportCommentPreviewOut {
  /// Creates a preview.
  const ReportCommentPreviewOut({
    required this.id,
    required this.postId,
    required this.parentId,
    required this.body,
    required this.status,
    required this.deleted,
    required this.createdAt,
  });

  /// Parses a `ReportCommentPreviewOut` document.
  factory ReportCommentPreviewOut.fromJson(Map<String, Object?> json) =>
      ReportCommentPreviewOut(
        id: json.str('id'),
        postId: json.str('post_id'),
        parentId: json.strOrNull('parent_id'),
        body: json.str('body'),
        status: ContentStatus.fromWire(json.strOrNull('status')),
        deleted: json.boolean('deleted'),
        createdAt: json.time('created_at'),
      );

  /// `id`.
  final String id;

  /// `post_id`.
  final String postId;

  /// `parent_id` of a reply.
  final String? parentId;

  /// `body`.
  final String body;

  /// `status`.
  final ContentStatus status;

  /// `deleted` by its author.
  final bool deleted;

  /// `created_at`.
  final DateTime createdAt;
}

/// `ReportUserPreviewOut`.
final class ReportUserPreviewOut {
  /// Creates a preview.
  const ReportUserPreviewOut({
    required this.id,
    required this.username,
    required this.displayName,
    required this.bio,
    required this.avatarUrl,
    required this.status,
    required this.createdAt,
  });

  /// Parses a `ReportUserPreviewOut` document.
  factory ReportUserPreviewOut.fromJson(Map<String, Object?> json) =>
      ReportUserPreviewOut(
        id: json.str('id'),
        username: json.str('username'),
        displayName: json.strOrNull('display_name'),
        bio: json.strOrNull('bio'),
        avatarUrl: json.strOrNull('avatar_url'),
        status: UserStatus.fromWire(json.strOrNull('status')),
        createdAt: json.time('created_at'),
      );

  /// `id`.
  final String id;

  /// `username`.
  final String username;

  /// `display_name`.
  final String? displayName;

  /// `bio`.
  final String? bio;

  /// `avatar_url`.
  final String? avatarUrl;

  /// `status`.
  final UserStatus status;

  /// `created_at`.
  final DateTime createdAt;
}

/// `ReportObservationPreviewOut`: the observation card with its public
/// location representation only (never shown as numbers).
final class ReportObservationPreviewOut {
  /// Creates a preview.
  const ReportObservationPreviewOut({
    required this.id,
    required this.status,
    required this.visibility,
    required this.deleted,
    required this.species,
    required this.observedAt,
    required this.verifiedAt,
    required this.media,
    required this.location,
  });

  /// Parses a `ReportObservationPreviewOut` document.
  factory ReportObservationPreviewOut.fromJson(Map<String, Object?> json) =>
      ReportObservationPreviewOut(
        id: json.str('id'),
        status: ObservationStatus.fromWire(json.strOrNull('status')),
        visibility: ContentVisibility.fromWire(json.strOrNull('visibility')),
        deleted: json.boolean('deleted'),
        species: json['species'] == null
            ? null
            : ObservationSpeciesOut.fromJson(json.obj('species')),
        observedAt: json.time('observed_at'),
        verifiedAt: json.timeOrNull('verified_at'),
        media: ObservationMediaOut.fromJson(json.obj('media')),
        location: ObservationLocationOut.fromJson(json.obj('location')),
      );

  /// `id`.
  final String id;

  /// `status`.
  final ObservationStatus status;

  /// `visibility`.
  final ContentVisibility visibility;

  /// `deleted`.
  final bool deleted;

  /// `species`.
  final ObservationSpeciesOut? species;

  /// `observed_at`.
  final DateTime observedAt;

  /// `verified_at`.
  final DateTime? verifiedAt;

  /// `media`.
  final ObservationMediaOut media;

  /// `location` (public representation).
  final ObservationLocationOut location;
}

/// `ReportMessagePreviewOut`: only the reported message, never the rest of
/// the conversation.
final class ReportMessagePreviewOut {
  /// Creates a preview.
  const ReportMessagePreviewOut({
    required this.id,
    required this.kind,
    required this.body,
    required this.deleted,
    required this.createdAt,
    required this.sender,
    required this.image,
    required this.observationId,
  });

  /// Parses a `ReportMessagePreviewOut` document.
  factory ReportMessagePreviewOut.fromJson(Map<String, Object?> json) =>
      ReportMessagePreviewOut(
        id: json.str('id'),
        kind: MessageKind.fromWire(json.strOrNull('kind')),
        body: json.strOrNull('body'),
        deleted: json.boolean('deleted'),
        createdAt: json.time('created_at'),
        sender: _userOrNull(json, 'sender'),
        image: json['image'] == null
            ? null
            : ReportImageOut.fromJson(json.obj('image')),
        observationId: json.strOrNull('observation_id'),
      );

  /// `id`.
  final String id;

  /// `kind`.
  final MessageKind kind;

  /// `body` (text, caption or comment).
  final String? body;

  /// `deleted`.
  final bool deleted;

  /// `created_at`.
  final DateTime createdAt;

  /// `sender`.
  final AdminUserOut? sender;

  /// `image` of a photo message.
  final ReportImageOut? image;

  /// `observation_id` of an observation card.
  final String? observationId;
}

/// `ReportTargetPreviewOut`: the reported target; [available] is false when
/// it no longer exists. At most one of the previews is set.
final class ReportTargetPreviewOut {
  /// Creates a preview.
  const ReportTargetPreviewOut({
    required this.available,
    this.post,
    this.comment,
    this.user,
    this.observation,
    this.message,
  });

  /// Parses a `ReportTargetPreviewOut` document.
  factory ReportTargetPreviewOut.fromJson(Map<String, Object?> json) =>
      ReportTargetPreviewOut(
        available: json.boolean('available'),
        post: json['post'] == null
            ? null
            : ReportPostPreviewOut.fromJson(json.obj('post')),
        comment: json['comment'] == null
            ? null
            : ReportCommentPreviewOut.fromJson(json.obj('comment')),
        user: json['user'] == null
            ? null
            : ReportUserPreviewOut.fromJson(json.obj('user')),
        observation: json['observation'] == null
            ? null
            : ReportObservationPreviewOut.fromJson(json.obj('observation')),
        message: json['message'] == null
            ? null
            : ReportMessagePreviewOut.fromJson(json.obj('message')),
      );

  /// `available`.
  final bool available;

  /// `post`.
  final ReportPostPreviewOut? post;

  /// `comment`.
  final ReportCommentPreviewOut? comment;

  /// `user`.
  final ReportUserPreviewOut? user;

  /// `observation`.
  final ReportObservationPreviewOut? observation;

  /// `message`.
  final ReportMessagePreviewOut? message;
}

/// `AdminReportDetailOut`.
final class AdminReportDetailOut {
  /// Creates a detail.
  const AdminReportDetailOut({required this.report, required this.target});

  /// Parses an `AdminReportDetailOut` document.
  factory AdminReportDetailOut.fromJson(Map<String, Object?> json) =>
      AdminReportDetailOut(
        report: AdminReportOut.fromJson(json.obj('report')),
        target: ReportTargetPreviewOut.fromJson(json.obj('target')),
      );

  /// `report`.
  final AdminReportOut report;

  /// `target`.
  final ReportTargetPreviewOut target;
}

/// Longest moderator note (`ResolveRequest.note`, `ModerationNoteIn.note`).
const int moderationNoteMaxLength = 2000;

/// The note to send: trimmed, `null` when empty.
String? _cleanNote(String? note) {
  final trimmed = note?.trim();
  return trimmed == null || trimmed.isEmpty ? null : trimmed;
}

/// `ResolveRequest` body of `POST /admin/reports/{report_id}/resolve`.
final class ResolveRequest {
  /// Creates a request; [action] must not be [ModerationAction.unknown].
  const ResolveRequest({required this.action, this.note});

  /// `action`.
  final ModerationAction action;

  /// `note` (at most [moderationNoteMaxLength]; omitted when empty).
  final String? note;

  /// The JSON body.
  Map<String, Object?> toJson() {
    assert(action != ModerationAction.unknown, 'unknown is never sent');
    final clean = _cleanNote(note);
    return {'action': action.wire, 'note': ?clean};
  }
}

/// `ModerationNoteIn`: the optional body of the direct remove and restore
/// endpoints.
final class ModerationNoteIn {
  /// Creates a body.
  const ModerationNoteIn([this.note]);

  /// `note` (omitted when empty).
  final String? note;

  /// The JSON body (`{}` without a note).
  Map<String, Object?> toJson() {
    final clean = _cleanNote(note);
    return {'note': ?clean};
  }
}

/// `ResolutionOut`: what a resolution did.
final class ResolutionOut {
  /// Creates a resolution.
  const ResolutionOut({
    required this.action,
    required this.targetType,
    required this.targetId,
    required this.resolvedReports,
  });

  /// Parses a `ResolutionOut` document.
  factory ResolutionOut.fromJson(Map<String, Object?> json) => ResolutionOut(
    action: ModerationAction.fromWire(json.strOrNull('action')),
    targetType: ReportTargetType.fromWire(json.strOrNull('target_type')),
    targetId: json.str('target_id'),
    resolvedReports: json.integer('resolved_reports'),
  );

  /// `action`.
  final ModerationAction action;

  /// `target_type`.
  final ReportTargetType targetType;

  /// `target_id`.
  final String targetId;

  /// `resolved_reports`.
  final int resolvedReports;
}

/// Filters of `GET /admin/reports` (`null`: no filter; a `null` [status]
/// lists the open queue by priority).
final class ReportQueueFilter {
  /// Creates a filter.
  const ReportQueueFilter({
    this.status,
    this.targetType,
    this.reason,
    this.source,
  });

  /// `status`.
  final ReportStatus? status;

  /// `target_type`.
  final ReportTargetType? targetType;

  /// `reason`.
  final ReportReason? reason;

  /// `source`.
  final ReportSource? source;

  /// The query parameters (`null` values are dropped by the client).
  Map<String, Object?> toQuery() => {
    'status': status?.wire,
    'target_type': targetType?.wire,
    'reason': reason?.wire,
    'source': source?.wire,
  };

  @override
  bool operator ==(Object other) =>
      other is ReportQueueFilter &&
      other.status == status &&
      other.targetType == targetType &&
      other.reason == reason &&
      other.source == source;

  @override
  int get hashCode => Object.hash(status, targetType, reason, source);
}

AdminUserOut? _userOrNull(Map<String, Object?> json, String key) =>
    json[key] == null ? null : AdminUserOut.fromJson(json.obj(key));
