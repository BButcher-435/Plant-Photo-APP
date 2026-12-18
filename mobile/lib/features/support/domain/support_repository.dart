/// Repository of the caller's support tickets.
library;

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/support/domain/support_models.dart';

/// Support tickets (API_NOTES_PHASE4.md 8).
abstract interface class SupportRepository {
  /// `GET /support/tickets`, newest first.
  Future<CursorPage<TicketOut>> list({String? cursor, int limit = 20});

  /// `POST /support/tickets`.
  Future<TicketOut> create(TicketCreate request);

  /// `GET /support/tickets/{ticket_id}`.
  Future<TicketOut> get(String ticketId);

  /// `POST /support/tickets/{ticket_id}/close`.
  Future<TicketOut> close(String ticketId);
}
