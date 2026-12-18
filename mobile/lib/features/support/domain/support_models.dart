/// Support ticket DTOs (`TicketOut`, `TicketCreate`).
library;

import 'package:circuif/core/models/json_read.dart';

/// `SupportCategory`.
enum SupportCategory {
  /// Account questions.
  account('account'),

  /// Verification questions.
  verification('verification'),

  /// A bug report.
  bug('bug'),

  /// Abuse report.
  abuse('abuse'),

  /// Anything else.
  other('other'),

  /// A value this app version does not know.
  unknown('');

  const SupportCategory(this.wire);

  /// JSON value.
  final String wire;

  /// The categories a user may choose when creating a ticket.
  static const List<SupportCategory> selectable = [
    account,
    verification,
    bug,
    abuse,
    other,
  ];

  /// Parses a category; unknown values map to [unknown].
  static SupportCategory fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `TicketStatus`.
enum TicketStatus {
  /// Waiting for staff.
  open('open'),

  /// Staff is working on it.
  inProgress('in_progress'),

  /// Answered and resolved.
  resolved('resolved'),

  /// Closed (final).
  closed('closed'),

  /// A value this app version does not know.
  unknown('');

  const TicketStatus(this.wire);

  /// JSON value.
  final String wire;

  /// Whether the user may still close the ticket.
  bool get canClose => this == open || this == inProgress || this == resolved;

  /// Parses a status; unknown values map to [unknown].
  static TicketStatus fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `TicketOut`: a support ticket of the caller.
final class TicketOut {
  /// Creates a ticket.
  const TicketOut({
    required this.id,
    required this.category,
    required this.subject,
    required this.body,
    required this.status,
    required this.response,
    required this.respondedAt,
    required this.resolvedAt,
    required this.createdAt,
    required this.updatedAt,
  });

  /// Parses a `TicketOut` document.
  factory TicketOut.fromJson(Map<String, Object?> json) => TicketOut(
    id: json.str('id'),
    category: SupportCategory.fromWire(json.strOrNull('category')),
    subject: json.str('subject'),
    body: json.str('body'),
    status: TicketStatus.fromWire(json.strOrNull('status')),
    response: json.strOrNull('response'),
    respondedAt: json.timeOrNull('responded_at'),
    resolvedAt: json.timeOrNull('resolved_at'),
    createdAt: json.time('created_at'),
    updatedAt: json.time('updated_at'),
  );

  /// `id`.
  final String id;

  /// `category`.
  final SupportCategory category;

  /// `subject`.
  final String subject;

  /// `body`.
  final String body;

  /// `status`.
  final TicketStatus status;

  /// `response`: the staff answer, or `null`.
  final String? response;

  /// `responded_at`.
  final DateTime? respondedAt;

  /// `resolved_at`.
  final DateTime? resolvedAt;

  /// `created_at`.
  final DateTime createdAt;

  /// `updated_at`.
  final DateTime updatedAt;

  /// The JSON document (fakes and tests).
  Map<String, Object?> toJson() => {
    'id': id,
    'category': category.wire,
    'subject': subject,
    'body': body,
    'status': status.wire,
    'response': response,
    'responded_at': respondedAt == null ? null : utcIso(respondedAt!),
    'resolved_at': resolvedAt == null ? null : utcIso(resolvedAt!),
    'created_at': utcIso(createdAt),
    'updated_at': utcIso(updatedAt),
  };
}

/// `TicketCreate`: body of `POST /support/tickets`.
final class TicketCreate {
  /// Creates the request.
  const TicketCreate({
    required this.category,
    required this.subject,
    required this.body,
  });

  /// Shortest subject.
  static const int subjectMin = 3;

  /// Longest subject.
  static const int subjectMax = 200;

  /// Shortest body.
  static const int bodyMin = 10;

  /// Longest body.
  static const int bodyMax = 5000;

  /// `category`.
  final SupportCategory category;

  /// `subject`: one line, 3-200 characters.
  final String subject;

  /// `body`: 10-5000 characters.
  final String body;

  /// The request body (only the schema's three keys).
  Map<String, Object?> toJson() => {
    'category': category.wire,
    'subject': subject,
    'body': body,
  };
}
