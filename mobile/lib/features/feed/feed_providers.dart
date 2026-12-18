/// Providers of the feed feature.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/location/nearby.dart';
import 'package:circuif/design_system/components/cursor_pager.dart';
import 'package:circuif/fake_api/social/fake_post_repositories.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/feed/application/feed_rate_limit.dart';
import 'package:circuif/features/feed/data/http_feed_repository.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/presentation/post_state.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The feed repository.
final feedRepositoryProvider = Provider<FeedRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeFeedRepository(
      FakeSocialStore.of(ref.watch(fakeBackendProvider)),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpFeedRepository(ref.watch(apiClientProvider));
});

/// The paged list of a feed tab; rebuilt from page 1 at every sign-in and
/// when "Yakınımda" is turned on or off. The first page carries the `near`
/// cell while the option is on (next pages follow the server's snapshot).
/// While a 429 wait runs ([feedRateLimitProvider]) no tab sends a request.
final feedPagerProvider =
    NotifierProvider.family<
      CursorPager<PostCardOut>,
      PagedState<PostCardOut>,
      FeedTab
    >(
      (tab) => CursorPager<PostCardOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          ref.watch(nearbyProvider.select((s) => s.enabled));
          final repo = ref.watch(feedRepositoryProvider);
          final rateLimit = ref.read(feedRateLimitProvider.notifier);
          return refreshingPostCache(
            ref,
            (cursor) => rateLimit.guard(
              () async => repo.page(
                tab,
                cursor: cursor,
                near: cursor == null
                    ? await ref.read(nearbyProvider.notifier).current()
                    : null,
              ),
            ),
            (card) => card.post,
          );
        },
        idOf: (card) => card.id,
      ),
    );
