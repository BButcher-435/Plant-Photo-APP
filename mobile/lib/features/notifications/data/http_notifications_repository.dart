/// [NotificationsRepository] over HTTP.
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/features/notifications/data/notifications_operations.dart';
import 'package:circuif/features/notifications/domain/notification_models.dart';
import 'package:circuif/features/notifications/domain/notifications_repository.dart';

/// [NotificationsRepository] on the [ApiClient].
final class HttpNotificationsRepository implements NotificationsRepository {
  /// Creates the repository.
  HttpNotificationsRepository(this._api);

  final ApiClient _api;

  @override
  Future<CursorPage<NotificationOut>> list({
    bool unreadOnly = false,
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _api.getJson(
      NotificationsOperations.list,
      query: {
        if (unreadOnly) 'unread_only': true,
        'limit': limit,
        'cursor': cursor,
      },
    ),
    NotificationOut.fromJson,
  );

  @override
  Future<int> unreadCount() async =>
      (await _api.getJson(NotificationsOperations.unreadCount))
          .integer('count');

  @override
  Future<void> markRead(String notificationId) => _api.sendVoid(
    NotificationsOperations.markRead,
    path: {'notification_id': notificationId},
    retryable: true,
  );

  @override
  Future<void> readAll() =>
      _api.sendVoid(NotificationsOperations.readAll, retryable: true);
}
