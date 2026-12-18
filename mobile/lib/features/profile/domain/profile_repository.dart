/// Discovery journal and badges of the caller and of other users.
library;

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/profile/domain/profile_models.dart';

/// Implemented by `HttpProfileRepository` and `FakeProfileRepository`.
/// [userId] `null` means the caller (`/journal`, `/badges/mine`); another
/// user's journal or badges answer 404 `user_not_found` when hidden.
abstract interface class ProfileRepository {
  /// `GET /journal` or `GET /users/{user_id}/journal`, newest first.
  Future<CursorPage<JournalEntryOut>> journal(
    String? userId, {
    String? category,
    String? cursor,
    int limit = 20,
  });

  /// `GET /journal/summary` or `GET /users/{user_id}/journal/summary`.
  Future<JournalSummaryOut> summary(String? userId);

  /// `GET /badges/mine` or `GET /users/{user_id}/badges`.
  Future<CursorPage<AwardOut>> awards(
    String? userId, {
    String? cursor,
    int limit = 50,
  });

  /// `GET /badges`: the active catalogue in API order.
  Future<List<BadgeOut>> catalogue();
}
