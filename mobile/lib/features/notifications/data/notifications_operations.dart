/// API operations of the notifications feature.
library;

import 'package:circuif/core/api/api_operation.dart';

/// Operations of `/notifications/...`.
abstract final class NotificationsOperations {
  /// `GET /notifications`.
  static const list = ApiOperation(
    'notifications.list',
    'GET',
    '/notifications',
  );

  /// `GET /notifications/unread-count`.
  static const unreadCount = ApiOperation(
    'notifications.unreadCount',
    'GET',
    '/notifications/unread-count',
  );

  /// `POST /notifications/{notification_id}/read`.
  static const markRead = ApiOperation(
    'notifications.markRead',
    'POST',
    '/notifications/{notification_id}/read',
  );

  /// `POST /notifications/read-all`.
  static const readAll = ApiOperation(
    'notifications.readAll',
    'POST',
    '/notifications/read-all',
  );
}
