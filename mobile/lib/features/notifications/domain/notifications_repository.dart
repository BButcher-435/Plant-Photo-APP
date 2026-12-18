/// Repository of the caller's in-app notifications.
library;

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/notifications/domain/notification_models.dart';

/// Notifications of the signed-in user (API_NOTES.md 14).
abstract interface class NotificationsRepository {
  /// `GET /notifications`, newest first.
  Future<CursorPage<NotificationOut>> list({
    bool unreadOnly = false,
    String? cursor,
    int limit = 20,
  });

  /// `GET /notifications/unread-count`.
  Future<int> unreadCount();

  /// `POST /notifications/{notification_id}/read` (idempotent).
  Future<void> markRead(String notificationId);

  /// `POST /notifications/read-all`.
  Future<void> readAll();
}
