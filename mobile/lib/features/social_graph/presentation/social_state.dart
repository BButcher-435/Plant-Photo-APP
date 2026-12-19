/// State of profiles, follow lists, requests, blocks and reports.
library;

import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:circuif/features/social_graph/social_graph_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Riverpod retry policy of profile loads: never retry automatically (the
/// screens offer "Tekrar dene"; a 404 must not repeat).
Duration? socialNoRetry(int retryCount, Object error) => null;

/// `GET /users/{user_id}` of one user.
final userProfileProvider = FutureProvider.autoDispose
    .family<ProfileOut, String>((ref, userId) {
      ref.watch(sessionGenerationProvider);
      return ref.watch(socialGraphRepositoryProvider).profile(userId);
    }, retry: socialNoRetry);

/// Which follow list of a user.
typedef FollowListArgs = ({String userId, bool followers});

/// Followers or followed accounts of a user.
final followListPagerProvider = NotifierProvider.autoDispose
    .family<
      CursorPager<FollowUserOut>,
      PagedState<FollowUserOut>,
      FollowListArgs
    >(
      (args) => CursorPager<FollowUserOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(socialGraphRepositoryProvider);
          return (cursor) => args.followers
              ? repo.followers(args.userId, cursor: cursor)
              : repo.following(args.userId, cursor: cursor);
        },
        idOf: (row) => row.user.id,
      ),
    );

/// Incoming follow requests of the caller.
final followRequestsPagerProvider =
    NotifierProvider.autoDispose<
      CursorPager<FollowRequestOut>,
      PagedState<FollowRequestOut>
    >(
      () => CursorPager<FollowRequestOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(socialGraphRepositoryProvider);
          return (cursor) => repo.followRequests(cursor: cursor);
        },
        idOf: (row) => row.user.id,
      ),
    );

/// Accounts the caller blocked.
final blockedUsersPagerProvider =
    NotifierProvider.autoDispose<
      CursorPager<BlockedUserOut>,
      PagedState<BlockedUserOut>
    >(
      () => CursorPager<BlockedUserOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(socialGraphRepositoryProvider);
          return (cursor) => repo.blocks(cursor: cursor);
        },
        idOf: (row) => row.userId,
      ),
    );

/// The caller's reports ("Şikayetlerim").
final myReportsPagerProvider =
    NotifierProvider.autoDispose<
      CursorPager<MyReportOut>,
      PagedState<MyReportOut>
    >(
      () => CursorPager<MyReportOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(socialGraphRepositoryProvider);
          return (cursor) => repo.myReports(cursor: cursor);
        },
        idOf: (row) => row.id,
      ),
    );

/// Users blocked in this session. A blocked user's profile answers 404,
/// so the profile screen uses this set to offer "Engeli kaldır" there.
final sessionBlockedUsersProvider =
    NotifierProvider<SessionBlockedUsers, Set<String>>(SessionBlockedUsers.new);

/// Holds [sessionBlockedUsersProvider]; cleared at every sign-in or
/// sign-out.
class SessionBlockedUsers extends Notifier<Set<String>> {
  @override
  Set<String> build() {
    ref.watch(sessionGenerationProvider);
    return const {};
  }

  /// Marks [userId] blocked or not.
  void set(String userId, {required bool blocked}) {
    state = blocked ? {...state, userId} : ({...state}..remove(userId));
  }
}
