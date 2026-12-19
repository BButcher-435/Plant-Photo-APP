/// State of the profile tabs (posts, journal, badges) of the caller and of
/// other users. A `null` user id means the caller.
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/posts_providers.dart';
import 'package:circuif/features/posts/presentation/post_state.dart';
import 'package:circuif/features/profile/domain/profile_models.dart';
import 'package:circuif/features/profile/profile_providers.dart';
import 'package:circuif/features/social_graph/presentation/social_state.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Posts of a user (`GET /users/{user_id}/posts`).
final userPostsPagerProvider = NotifierProvider.autoDispose
    .family<CursorPager<PostCardOut>, PagedState<PostCardOut>, String>(
      (userId) => CursorPager<PostCardOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(postRepositoryProvider);
          return refreshingPostCache(
            ref,
            (cursor) => repo.userPosts(userId, cursor: cursor),
            (card) => card.post,
          );
        },
        idOf: (card) => card.id,
        isUnavailable: (error) => isHiddenJournal(userId, error),
      ),
    );

/// The journal of a user (`null`: the caller), newest first.
final journalPagerProvider = NotifierProvider.autoDispose
    .family<CursorPager<JournalEntryOut>, PagedState<JournalEntryOut>, String?>(
      (userId) => CursorPager<JournalEntryOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(profileRepositoryProvider);
          return (cursor) => repo.journal(userId, cursor: cursor);
        },
        idOf: (entry) => entry.observationId,
        isUnavailable: (error) => isHiddenJournal(userId, error),
      ),
    );

/// Whether [error] is the API's answer that another user's journal,
/// inventory or posts are not viewable: 404 `user_not_found`, whatever the
/// reason (API_NOTES.md 13 asks the UI not to tell them apart). The caller's
/// own journal (`userId == null`) is never hidden.
bool isHiddenJournal(String? userId, Object? error) =>
    userId != null && error is ProblemException && error.status == 404;

/// The journal summary of a user (`null`: the caller).
final journalSummaryProvider = FutureProvider.autoDispose
    .family<JournalSummaryOut, String?>((ref, userId) {
      ref.watch(sessionGenerationProvider);
      return ref.watch(profileRepositoryProvider).summary(userId);
    }, retry: socialNoRetry);

/// The badge catalogue (cached for the session).
final badgeCatalogueProvider = FutureProvider<List<BadgeOut>>((ref) {
  ref.watch(sessionGenerationProvider);
  return ref.watch(profileRepositoryProvider).catalogue();
}, retry: socialNoRetry);

/// One showcase tile: a catalogue badge with its awards (empty: not yet
/// earned).
final class BadgeShowcaseItem {
  /// Creates a tile.
  const BadgeShowcaseItem({
    required this.badge,
    required this.awards,
    required this.fallback,
  });

  /// The catalogue badge, `null` for an award of an inactive badge.
  final BadgeOut? badge;

  /// Awards of this badge, newest first.
  final List<AwardOut> awards;

  /// The badge as the award shows it (used when [badge] is `null`).
  final BadgeBriefOut? fallback;

  /// Whether the badge was earned.
  bool get earned => awards.isNotEmpty;
}

/// Earned badges first (newest award first), then the active catalogue
/// badges not earned yet (catalogue order); for another user only earned
/// badges.
List<BadgeShowcaseItem> buildShowcase(
  List<AwardOut> awards,
  List<BadgeOut> catalogue, {
  required bool includeUnearned,
}) {
  final byBadge = <String, List<AwardOut>>{};
  for (final award in awards) {
    byBadge.putIfAbsent(award.badge.id, () => []).add(award);
  }
  final catalogueById = {for (final b in catalogue) b.id: b};
  final earned = [
    for (final MapEntry(key: id, value: list) in byBadge.entries)
      BadgeShowcaseItem(
        badge: catalogueById[id],
        awards: list,
        fallback: list.first.badge,
      ),
  ];
  final rest = includeUnearned
      ? [
          for (final b in catalogue)
            if (!byBadge.containsKey(b.id))
              BadgeShowcaseItem(badge: b, awards: const [], fallback: null),
        ]
      : const <BadgeShowcaseItem>[];
  return [...earned, ...rest];
}

/// The badge showcase of a user (`null`: the caller).
final badgeShowcaseProvider = FutureProvider.autoDispose
    .family<List<BadgeShowcaseItem>, String?>((ref, userId) async {
      ref.watch(sessionGenerationProvider);
      final repo = ref.watch(profileRepositoryProvider);
      final awards = <AwardOut>[];
      String? cursor;
      do {
        final page = await repo.awards(userId, cursor: cursor);
        awards.addAll(page.items);
        cursor = page.nextCursor;
      } while (cursor != null && awards.length < 200);
      final catalogue = await ref.watch(badgeCatalogueProvider.future);
      return buildShowcase(awards, catalogue, includeUnearned: userId == null);
    }, retry: socialNoRetry);
