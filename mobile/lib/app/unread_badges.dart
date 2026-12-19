/// Unread counts shown as badges in the shell (SCREENS.md S04).
///
/// The owning features fill them: w1-messages sets the messages count from
/// `GET /messages/unread-count`, w2-panel the notifications count from
/// `GET /notifications/unread-count`:
/// `ref.read(messagesUnreadCountProvider.notifier).set(count)`.
/// Both reset to 0 at every sign-in and sign-out.
library;

import 'package:circuif/core/auth/session_controller.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Unread messages; badge on the "Mesajlar" tab.
final messagesUnreadCountProvider = NotifierProvider<UnreadCount, int>(
  UnreadCount.new,
);

/// Unread notifications; badge on the "Profil" tab and the notification
/// entry.
final notificationsUnreadCountProvider = NotifierProvider<UnreadCount, int>(
  UnreadCount.new,
);

/// A non-negative unread counter scoped to the session generation.
class UnreadCount extends Notifier<int> {
  @override
  int build() {
    ref.watch(sessionGenerationProvider);
    return 0;
  }

  /// Sets the count (negative values become 0).
  void set(int count) => state = count < 0 ? 0 : count;
}
