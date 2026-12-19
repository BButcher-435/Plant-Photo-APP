/// [SupportRepository] over HTTP.
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/support/data/support_operations.dart';
import 'package:circuif/features/support/domain/support_models.dart';
import 'package:circuif/features/support/domain/support_repository.dart';

/// [SupportRepository] on the [ApiClient]. Ticket texts are never logged.
final class HttpSupportRepository implements SupportRepository {
  /// Creates the repository.
  HttpSupportRepository(this._api);

  final ApiClient _api;

  @override
  Future<CursorPage<TicketOut>> list({String? cursor, int limit = 20}) async =>
      CursorPage.fromJson(
        await _api.getJson(
          SupportOperations.list,
          query: {'limit': limit, 'cursor': cursor},
        ),
        TicketOut.fromJson,
      );

  @override
  Future<TicketOut> create(TicketCreate request) async => TicketOut.fromJson(
    await _api.sendJson(SupportOperations.create, body: request.toJson()),
  );

  @override
  Future<TicketOut> get(String ticketId) async => TicketOut.fromJson(
    await _api.getJson(SupportOperations.get, path: {'ticket_id': ticketId}),
  );

  @override
  Future<TicketOut> close(String ticketId) async => TicketOut.fromJson(
    await _api.sendJson(
      SupportOperations.close,
      path: {'ticket_id': ticketId},
      retryable: true,
    ),
  );
}
