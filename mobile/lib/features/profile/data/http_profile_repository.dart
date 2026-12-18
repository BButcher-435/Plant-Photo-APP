/// HTTP implementation of [ProfileRepository].
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/features/profile/data/profile_operations.dart';
import 'package:circuif/features/profile/domain/profile_models.dart';
import 'package:circuif/features/profile/domain/profile_repository.dart';

/// [ProfileRepository] over [ApiClient].
final class HttpProfileRepository implements ProfileRepository {
  /// Creates the repository.
  HttpProfileRepository(this._client);

  final ApiClient _client;

  @override
  Future<CursorPage<JournalEntryOut>> journal(
    String? userId, {
    String? category,
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      userId == null
          ? ProfileOperations.myJournal
          : ProfileOperations.userJournal,
      path: userId == null ? const {} : {'user_id': userId},
      query: {'category': category, 'cursor': cursor, 'limit': limit},
    ),
    JournalEntryOut.fromJson,
  );

  @override
  Future<JournalSummaryOut> summary(String? userId) async =>
      JournalSummaryOut.fromJson(
        await _client.getJson(
          userId == null
              ? ProfileOperations.mySummary
              : ProfileOperations.userSummary,
          path: userId == null ? const {} : {'user_id': userId},
        ),
      );

  @override
  Future<CursorPage<AwardOut>> awards(
    String? userId, {
    String? cursor,
    int limit = 50,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      userId == null
          ? ProfileOperations.myBadges
          : ProfileOperations.userBadges,
      path: userId == null ? const {} : {'user_id': userId},
      query: {'cursor': cursor, 'limit': limit},
    ),
    AwardOut.fromJson,
  );

  @override
  Future<List<BadgeOut>> catalogue() async =>
      (await _client.getJson(ProfileOperations.catalogue))
          .list('items', BadgeOut.fromJson);
}
