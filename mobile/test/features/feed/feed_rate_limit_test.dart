import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:circuif/core/time/clock.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/feed/application/feed_rate_limit.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/feed/feed_providers.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'feed_test_app.dart';

/// A feed whose answers are scripted per call; records every request.
final class _LimitedFeed implements FeedRepository {
  _LimitedFeed(this.cards);

  final List<PostCardOut> cards;
  final List<(FeedTab, String?)> calls = [];

  /// Errors thrown by the next requests, in order.
  final List<ApiException> failures = [];

  /// Error thrown once by the next next-page request.
  ApiException? nextPageFailure;

  @override
  Future<CursorPage<PostCardOut>> page(
    FeedTab tab, {
    String? cursor,
    int limit = 20,
    NearCell? near,
  }) async {
    calls.add((tab, cursor));
    if (failures.isNotEmpty) {
      throw failures.removeAt(0);
    }
    if (cursor == null) {
      return CursorPage(items: cards.take(4).toList(), nextCursor: 'c2');
    }
    final error = nextPageFailure;
    if (error != null) {
      nextPageFailure = null;
      throw error;
    }
    return CursorPage(items: cards.skip(4).take(2).toList());
  }
}

const ProblemException _limited20 = ProblemException(
  status: 429,
  code: 'rate_limited',
  retryAfter: Duration(seconds: 20),
);

Future<(FakeBackend, _LimitedFeed, ProviderContainer)> _setUp() async {
  final backend = newTestBackend();
  final seeded = feedContainer(backend);
  addTearDown(seeded.dispose);
  await feedSignIn(seeded);
  final store = FakeSocialStore.of(backend);
  final viewer = backend.userIdsByKey['demo']!;
  final feed = _LimitedFeed([
    for (final p in store.feed(FeedTab.home, viewer)) store.card(p, viewer),
  ]);
  final container = feedContainer(backend, feedRepository: feed);
  addTearDown(container.dispose);
  await feedSignIn(container);
  return (backend, feed, container);
}

Future<void> _tick(
  WidgetTester tester,
  FakeBackend backend,
  int seconds,
) async {
  (backend.clock as FakeClock).advance(Duration(seconds: seconds));
  await tester.pump(Duration(seconds: seconds));
}

VoidCallback? _onPressed(WidgetTester tester, String key) {
  final widget = tester.widget(find.byKey(ValueKey(key)));
  return switch (widget) {
    final SecondaryButton b => b.onPressed,
    final TertiaryButton b => b.onPressed,
    _ => fail('unexpected retry widget $widget'),
  };
}

void main() {
  group('FeedRateLimit.guard', () {
    test('a 429 locks; loads during the wait send nothing', () async {
      final clock = FakeClock();
      final container = ProviderContainer(
        overrides: [...coreFakeOverrides(FakeBackend(clock: clock))],
      );
      addTearDown(container.dispose);
      final limit = container.read(feedRateLimitProvider.notifier);
      var sent = 0;
      Future<int> load() async => ++sent;
      Future<int> limited() async {
        sent++;
        throw _limited20;
      }

      expect(await limit.guard(load), 1);
      await expectLater(limit.guard(limited), throwsA(_limited20));
      expect(
        container.read(feedRateLimitProvider),
        clock.now().add(const Duration(seconds: 20)),
      );

      clock.advance(const Duration(milliseconds: 5500));
      await expectLater(
        limit.guard(load),
        throwsA(
          isA<ProblemException>()
              .having((e) => e.status, 'status', 429)
              .having(
                (e) => e.retryAfter,
                'retryAfter',
                const Duration(seconds: 15),
              ),
        ),
      );
      expect(sent, 2, reason: 'no request while locked');

      clock.advance(const Duration(milliseconds: 14500));
      expect(limit.remaining(), isNull);
      expect(await limit.guard(load), 3);
    });

    test('a 429 without Retry-After waits 30 s; a shorter one never '
        'shortens a running wait', () {
      final clock = FakeClock();
      final container = ProviderContainer(
        overrides: [...coreFakeOverrides(FakeBackend(clock: clock))],
      );
      addTearDown(container.dispose);
      final limit = container.read(feedRateLimitProvider.notifier)..lock(null);
      expect(limit.remaining(), feedDefaultRateLimitWait);
      limit.lock(const Duration(seconds: 5));
      expect(limit.remaining(), feedDefaultRateLimitWait);
    });
  });

  testWidgets('first-load 429 locks the page: countdown, disabled retry, '
      'no request from the other tab; retry works when the wait ends', (
    tester,
  ) async {
    final (backend, feed, container) = await _setUp();
    feed.failures.add(_limited20);
    await tester.pumpWidget(feedTestApp(container));
    await tester.pumpAndSettle();

    expect(find.byKey(const ValueKey('feed.error')), findsOneWidget);
    expect(find.textContaining('20 saniye sonra'), findsOneWidget);
    expect(_onPressed(tester, 'feed.error.retry'), isNull);

    await _tick(tester, backend, 1);
    expect(find.textContaining('19 saniye sonra'), findsOneWidget);
    await _tick(tester, backend, 1);
    expect(find.textContaining('18 saniye sonra'), findsOneWidget);

    // The explore tab shares the lock: it sends nothing.
    final sent = feed.calls.length;
    await tester.tap(find.byKey(const ValueKey('feed.tab.explore')));
    await tester.pumpAndSettle();
    expect(feed.calls.length, sent);
    expect(find.textContaining('18 saniye sonra'), findsOneWidget);
    expect(_onPressed(tester, 'feed.error.retry'), isNull);
    await tester.tap(find.byKey(const ValueKey('feed.tab.home')));
    await tester.pumpAndSettle();

    await _tick(tester, backend, 18);
    expect(find.textContaining('saniye sonra'), findsNothing);
    expect(find.textContaining('Bekleme süresi doldu'), findsOneWidget);
    expect(_onPressed(tester, 'feed.error.retry'), isNotNull);

    await tester.tap(find.byKey(const ValueKey('feed.error.retry')));
    await tester.pumpAndSettle();
    expect(feed.calls[sent], (FeedTab.home, null));
    expect(
      find.byKey(ValueKey('feed.item.${feed.cards.first.id}')),
      findsOneWidget,
    );
  });

  testWidgets('a 429 on the next page keeps the items; refresh during the '
      'wait sends nothing and shows the countdown, not the offline banner', (
    tester,
  ) async {
    final (backend, feed, container) = await _setUp();
    feed.nextPageFailure = const ProblemException(
      status: 429,
      code: 'rate_limited',
      retryAfter: Duration(seconds: 10),
    );
    await tester.pumpWidget(feedTestApp(container));
    await tester.pumpAndSettle();
    await tester.drag(feedScrollable(), const Offset(0, -6000));
    await tester.pumpAndSettle();
    expect(feed.calls.last, (FeedTab.home, 'c2'));
    expect(find.textContaining('10 saniye sonra'), findsOneWidget);
    expect(_onPressed(tester, 'feed.loadMore.retry'), isNull);
    await _tick(tester, backend, 3);
    expect(find.textContaining('7 saniye sonra'), findsOneWidget);

    final sent = feed.calls.length;
    await container.read(feedPagerProvider(FeedTab.home).notifier).refresh();
    await tester.pumpAndSettle();
    expect(feed.calls.length, sent);
    expect(find.byKey(const ValueKey('offline.banner')), findsNothing);
    expect(find.byKey(const ValueKey('feed.rateLimited')), findsOneWidget);
    expect(_onPressed(tester, 'feed.rateLimited.retry'), isNull);
    expect(
      find.byKey(ValueKey('feed.item.${feed.cards.first.id}')),
      findsOneWidget,
    );

    await _tick(tester, backend, 7);
    expect(_onPressed(tester, 'feed.rateLimited.retry'), isNotNull);
    await tester.tap(find.byKey(const ValueKey('feed.rateLimited.retry')));
    await tester.pumpAndSettle();
    expect(feed.calls[sent], (FeedTab.home, null));
    expect(find.byKey(const ValueKey('feed.rateLimited')), findsNothing);
  });
}
