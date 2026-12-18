import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/feed/feed_providers.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/presentation/post_state.dart';
import 'package:flutter_test/flutter_test.dart';

import '../feed/feed_test_app.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('a refreshed list replaces the cached copy of a liked post', () async {
    final backend = newTestBackend();
    final container = feedContainer(backend);
    addTearDown(container.dispose);
    await feedSignIn(container);
    final pager = feedPagerProvider(FeedTab.explore);
    container.listen(pager, (_, _) {});
    await pumpEventQueue();

    final card = container
        .read(pager)
        .items
        .firstWhere((c) => !c.post.isHeld && !c.post.likedByMe);
    final before = card.post.likeCount;
    await container.read(postActionsProvider).toggleLike(card.post);
    PostOut? cached() => container.read(postCacheProvider).posts[card.id];
    expect(cached()!.likeCount, before + 1);
    expect(cached()!.likedByMe, isTrue);

    // Another user likes the post on the server; a pull-to-refresh brings
    // the new count and the card must not keep the older local copy.
    final store = FakeSocialStore.of(backend);
    final post = store
        .feed(FeedTab.explore, backend.userIdsByKey['demo']!)
        .firstWhere((p) => p.id == card.id);
    final others = [
      for (final id in backend.userIdsByKey.values)
        if (!post.likes.contains(id)) id,
    ];
    post.likes.add(others.first);
    await container.read(pager.notifier).refresh();

    expect(cached()!.likeCount, before + 2);
    expect(cached()!.likedByMe, isTrue);
    final listed = container
        .read(pager)
        .items
        .firstWhere((c) => c.id == card.id);
    expect(listed.post.likeCount, before + 2);
  });

  test('loaded posts leave uncached posts and running actions alone', () {
    final backend = newTestBackend();
    final container = feedContainer(backend);
    addTearDown(container.dispose);
    final cache = container.read(postCacheProvider.notifier);
    PostOut post(String id, int likes) => PostOut.fromJson({
      'id': id,
      'kind': 'note',
      'body': 'Not',
      'visibility': 'public',
      'status': 'published',
      'like_count': likes,
      'comment_count': 0,
      'bookmark_count': 0,
      'liked_by_me': false,
      'bookmarked_by_me': false,
      'created_at': '2026-04-12T07:10:00Z',
      'edited_at': null,
    });
    cache
      ..remember(post('a', 5))
      ..remember(post('b', 5))
      ..rememberLoaded([
        post('a', 9),
        post('b', 9),
        post('c', 9),
      ], busy: (id) => id == 'b');
    final posts = container.read(postCacheProvider).posts;
    expect(posts['a']!.likeCount, 9);
    expect(posts['b']!.likeCount, 5);
    expect(posts.containsKey('c'), isFalse);
  });
}
