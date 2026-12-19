import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'feed_test_app.dart';

/// Two-page feed whose second page can answer with an error.
final class _ScriptedFeed implements FeedRepository {
  _ScriptedFeed(this.pages);

  final List<CursorPage<PostCardOut>> pages;
  final List<(FeedTab, String?)> calls = [];
  final List<NearCell?> nears = [];
  ApiException? failNextPage;

  @override
  Future<CursorPage<PostCardOut>> page(
    FeedTab tab, {
    String? cursor,
    int limit = 20,
    NearCell? near,
  }) async {
    calls.add((tab, cursor));
    nears.add(near);
    if (cursor == null) {
      return pages[0];
    }
    final error = failNextPage;
    if (error != null) {
      failNextPage = null;
      throw error;
    }
    return pages[1];
  }
}

void main() {
  testWidgets('home feed shows posts and a like updates the count', (
    tester,
  ) async {
    final backend = newTestBackend();
    final container = feedContainer(backend);
    addTearDown(container.dispose);
    await feedSignIn(container);
    await tester.pumpWidget(feedTestApp(container));
    await tester.pumpAndSettle();

    expect(find.byKey(const ValueKey('feed.tab.home')), findsOneWidget);
    expect(find.byKey(const ValueKey('feed.tab.explore')), findsOneWidget);
    final store = FakeSocialStore.of(backend);
    final first = store.feed(FeedTab.home, backend.userIdsByKey['demo']!).first;
    expect(find.byKey(ValueKey('feed.item.${first.id}')), findsOneWidget);
    // The author's held post carries the "İncelemede" label.
    expect(find.byKey(ValueKey('feed.held.${first.id}')), findsOneWidget);
    expect(find.text('İncelemede'), findsOneWidget);

    final likeCount = find.byKey(ValueKey('feed.likeCount.${first.id}'));
    expect(tester.widget<Text>(likeCount).data, '0');
    // A held post cannot be liked; the next published one can.
    expect(
      tester
          .widget<IconButton>(find.byKey(ValueKey('feed.like.${first.id}')))
          .onPressed,
      isNull,
    );

    await tester.tap(find.byKey(const ValueKey('feed.tab.explore')));
    await tester.pumpAndSettle();
    final demo = backend.userIdsByKey['demo']!;
    final published = store.feed(FeedTab.explore, demo).first;
    final liked = published.likes.contains(demo);
    final count = published.likes.length;
    await tester.tap(find.byKey(ValueKey('feed.like.${published.id}')));
    await tester.pumpAndSettle();
    final expected = liked ? count - 1 : count + 1;
    expect(
      tester
          .widget<Text>(find.byKey(ValueKey('feed.likeCount.${published.id}')))
          .data,
      '$expected',
    );
    expect(published.likes.length, expected);
    expect(published.likes.contains(demo), !liked);
  });

  testWidgets('explore tab lists other users\' posts', (tester) async {
    final backend = newTestBackend();
    final container = feedContainer(backend);
    addTearDown(container.dispose);
    await feedSignIn(container);
    await tester.pumpWidget(feedTestApp(container));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('feed.tab.explore')));
    await tester.pumpAndSettle();
    final top = FakeSocialStore.of(backend)
        .feed(FeedTab.explore, backend.userIdsByKey['demo']!)
        .first;
    expect(find.byKey(ValueKey('feed.item.${top.id}')), findsOneWidget);
  });

  testWidgets('a like failure rolls back and shows the error', (tester) async {
    final backend = newTestBackend();
    final container = feedContainer(backend);
    addTearDown(container.dispose);
    await feedSignIn(container);
    await tester.pumpWidget(feedTestApp(container));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('feed.tab.explore')));
    await tester.pumpAndSettle();
    final top = FakeSocialStore.of(backend)
        .feed(FeedTab.explore, backend.userIdsByKey['demo']!)
        .first;
    final liked = top.likes.contains(backend.userIdsByKey['demo']);
    final count = top.likes.length;
    backend.failNext(
      liked ? 'posts.unlike' : 'posts.like',
      const NetworkException(),
    );
    await tester.tap(find.byKey(ValueKey('feed.like.${top.id}')));
    await tester.pumpAndSettle();
    expect(
      tester
          .widget<Text>(find.byKey(ValueKey('feed.likeCount.${top.id}')))
          .data,
      '$count',
    );
    expect(find.textContaining('Bağlantı kurulamadı'), findsOneWidget);
  });

  testWidgets('feed_expired on page 2 reloads page 1 with a snackbar', (
    tester,
  ) async {
    final backend = newTestBackend();
    final seeded = feedContainer(backend);
    addTearDown(seeded.dispose);
    await feedSignIn(seeded);
    final all = FakeSocialStore.of(backend);
    final viewer = backend.userIdsByKey['demo']!;
    final cards = [
      for (final p in all.feed(FeedTab.home, viewer)) all.card(p, viewer),
    ];
    final scripted = _ScriptedFeed(
      [
        CursorPage(items: cards.take(4).toList(), nextCursor: 'c2'),
        CursorPage(items: cards.skip(4).take(2).toList()),
      ],
    )..failNextPage = const ProblemException(status: 410, code: 'feed_expired');
    final container = feedContainer(backend, feedRepository: scripted);
    addTearDown(container.dispose);
    await feedSignIn(container);
    await tester.pumpWidget(feedTestApp(container));
    await tester.pumpAndSettle();

    expect(scripted.calls.first, (FeedTab.home, null));
    await tester.drag(feedScrollable(), const Offset(0, -6000));
    await tester.pumpAndSettle();
    expect(scripted.calls, contains((FeedTab.home, 'c2')));
    expect(scripted.calls.where((c) => c == (FeedTab.home, null)).length, 2);
    expect(
      find.byKey(const ValueKey('feed.refreshedSnackbar')),
      findsOneWidget,
    );

    // Page 2 now loads; its last page shows the end marker.
    await tester.drag(feedScrollable(), const Offset(0, -9000));
    await tester.pumpAndSettle();
    await tester.drag(feedScrollable(), const Offset(0, -9000));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('feed.listEnd')), findsOneWidget);
    expect(scripted.calls.where((c) => c.$2 == 'c2').length, 2);
  });
}
