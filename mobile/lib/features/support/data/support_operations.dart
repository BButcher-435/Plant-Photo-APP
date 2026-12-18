/// API operations of the support feature.
library;

import 'package:circuif/core/api/api_operation.dart';

/// Operations of `/support/tickets/...`.
abstract final class SupportOperations {
  /// `GET /support/tickets`.
  static const list = ApiOperation(
    'support.tickets.list',
    'GET',
    '/support/tickets',
  );

  /// `POST /support/tickets`.
  static const create = ApiOperation(
    'support.tickets.create',
    'POST',
    '/support/tickets',
  );

  /// `GET /support/tickets/{ticket_id}`.
  static const get = ApiOperation(
    'support.tickets.get',
    'GET',
    '/support/tickets/{ticket_id}',
  );

  /// `POST /support/tickets/{ticket_id}/close`.
  static const close = ApiOperation(
    'support.tickets.close',
    'POST',
    '/support/tickets/{ticket_id}/close',
  );
}
