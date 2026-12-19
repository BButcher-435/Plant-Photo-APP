/// Providers of the hub feature (contests, announcements, events).
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/design_system/components/cursor_pager.dart';
import 'package:circuif/fake_api/hub/fake_hub_repository.dart';
import 'package:circuif/fake_api/hub/fake_hub_world.dart';
import 'package:circuif/features/hub/data/http_hub_repository.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/domain/hub_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The hub repository.
final hubRepositoryProvider = Provider<HubRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeHubRepository(
      FakeHubWorld.of(ref.watch(fakeBackendProvider)),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpHubRepository(ref.watch(apiClientProvider));
});

/// Contests of a list tab (S15).
final contestListProvider =
    NotifierProvider.family<
      CursorPager<ContestOut>,
      PagedState<ContestOut>,
      ContestListTab
    >(
      (tab) => CursorPager<ContestOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(hubRepositoryProvider);
          return (cursor) => repo.contests(tab, cursor: cursor);
        },
        idOf: (contest) => contest.id,
      ),
    );

/// Announcements, pinned first (S15).
final announcementListProvider =
    NotifierProvider<CursorPager<AnnouncementOut>, PagedState<AnnouncementOut>>(
      () => CursorPager<AnnouncementOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(hubRepositoryProvider);
          return (cursor) => repo.announcements(cursor: cursor);
        },
        idOf: (announcement) => announcement.id,
      ),
    );

/// Events of a list tab (S15).
final eventListProvider =
    NotifierProvider.family<
      CursorPager<EventOut>,
      PagedState<EventOut>,
      EventListTab
    >(
      (tab) => CursorPager<EventOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(hubRepositoryProvider);
          return (cursor) => repo.events(tab, cursor: cursor);
        },
        idOf: (event) => event.id,
      ),
    );

/// The caller's entries in a contest (S18).
final contestEntriesProvider =
    NotifierProvider.family<
      CursorPager<ContestEntryOut>,
      PagedState<ContestEntryOut>,
      String
    >(
      (slug) => CursorPager<ContestEntryOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(hubRepositoryProvider);
          return (cursor) => repo.myEntries(slug, cursor: cursor);
        },
        idOf: (entry) => entry.observationId,
      ),
    );

/// An event detail (S20); no automatic retry so a 404 shows at once.
final eventDetailProvider = FutureProvider.autoDispose
    .family<EventDetailOut, String>(
      (ref, slug) => ref.watch(hubRepositoryProvider).event(slug),
      retry: (retryCount, error) => null,
    );

/// An announcement (S19) when it was not passed as route `extra`.
final announcementProvider = FutureProvider.autoDispose
    .family<AnnouncementOut, String>(
      (ref, id) => ref.watch(hubRepositoryProvider).announcement(id),
      retry: (retryCount, error) => null,
    );
