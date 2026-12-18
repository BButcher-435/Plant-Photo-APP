import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/features/feed/application/feed_rate_limit.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/feed/feed_providers.dart';
import 'package:circuif/features/posts/presentation/post_state.dart';
import 'package:circuif/features/social_graph/presentation/social_state.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../features/feed/feed_test_app.dart';

/// Data of the signed-in user held in memory must not survive a sign-out
/// (another account may sign in on the same device next).
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('sign-out drops cached posts, blocks, rate limits and lists', () async {
    final backend = newTestBackend();
    final container = feedContainer(backend);
    addTearDown(container.dispose);
    await feedSignIn(container);

    final pager = feedPagerProvider(FeedTab.explore);
    final sub = container.listen(pager, (_, _) {});
    addTearDown(sub.close);
    await pumpEventQueue();
    final card = container.read(pager).items.first;
    await container.read(postActionsProvider).refetchAfterImageError(card.id);
    container.read(postCacheProvider.notifier).remember(card.post);
    container
        .read(sessionBlockedUsersProvider.notifier)
        .set('u9', blocked: true);
    container
        .read(feedRateLimitProvider.notifier)
        .lock(const Duration(seconds: 30));
    expect(container.read(postCacheProvider).posts, isNotEmpty);
    expect(container.read(postCacheProvider).cards, isNotEmpty);
    expect(container.read(sessionBlockedUsersProvider), isNotEmpty);
    expect(container.read(feedRateLimitProvider), isNotNull);

    await container.read(sessionControllerProvider.notifier).signOut();
    await pumpEventQueue();

    final cache = container.read(postCacheProvider);
    expect(cache.posts, isEmpty);
    expect(cache.cards, isEmpty);
    expect(cache.imageRefetches, isEmpty);
    expect(cache.deleted, isEmpty);
    expect(container.read(sessionBlockedUsersProvider), isEmpty);
    expect(container.read(feedRateLimitProvider), isNull);
    expect(container.read(currentUserProvider), isNull);
    expect(container.read(pager).items, isEmpty);
  });
}
