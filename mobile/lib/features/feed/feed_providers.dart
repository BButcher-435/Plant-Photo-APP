/// Providers of the feed feature.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/design_system/components/cursor_pager.dart';
import 'package:circuif/fake_api/social/fake_post_repositories.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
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

/// The paged list of a feed tab; rebuilt from page 1 at every sign-in.
final feedPagerProvider =
    NotifierProvider.family<
      CursorPager<PostCardOut>,
      PagedState<PostCardOut>,
      FeedTab
    >(
      (tab) => CursorPager<PostCardOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(feedRepositoryProvider);
          return refreshingPostCache(
            ref,
            (cursor) => repo.page(tab, cursor: cursor),
            (card) => card.post,
          );
        },
        idOf: (card) => card.id,
      ),
    );
