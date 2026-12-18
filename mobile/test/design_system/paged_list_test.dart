import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import '../helpers/ui_harness.dart';

/// Serves pages of 10 integer items; cursors are the page index.
class _Server {
  _Server({this.pages = 3});

  final int pages;
  final List<String?> requested = [];
  int failuresLeft = 0;
  final Set<String> failOnceCursors = {};
  bool overlap = false;

  Future<CursorPage<int>> fetch(String? cursor) async {
    requested.add(cursor);
    if (failuresLeft > 0 || failOnceCursors.remove(cursor)) {
      failuresLeft = failuresLeft > 0 ? failuresLeft - 1 : 0;
      throw Exception('boom');
    }
    final page = cursor == null ? 0 : int.parse(cursor);
    final start = page * 10 - (overlap && page > 0 ? 2 : 0);
    return CursorPage(
      items: [for (var i = start; i < page * 10 + 10; i++) i],
      nextCursor: page + 1 < pages ? '${page + 1}' : null,
    );
  }
}

NotifierProvider<CursorPager<int>, PagedState<int>> _providerFor(
  _Server server,
) => NotifierProvider<CursorPager<int>, PagedState<int>>(
  () => CursorPager<int>(fetcher: (ref) => server.fetch, idOf: (i) => i),
);

Future<void> _settle() => Future<void>.delayed(Duration.zero);

void main() {
  group('CursorPager', () {
    test(
      'loads pages, deduplicates by id and stops at the last page',
      () async {
        final server = _Server()..overlap = true;
        final provider = _providerFor(server);
        final container = ProviderContainer();
        addTearDown(container.dispose);
        final sub = container.listen(provider, (_, _) {});
        addTearDown(sub.close);

        expect(container.read(provider).isLoadingFirst, isTrue);
        await _settle();
        expect(container.read(provider).items, List.generate(10, (i) => i));
        expect(container.read(provider).hasMore, isTrue);

        await container.read(provider.notifier).loadMore();
        await container.read(provider.notifier).loadMore();
        final state = container.read(provider);
        expect(state.items, List.generate(30, (i) => i));
        expect(state.hasMore, isFalse);
        expect(server.requested, [null, '1', '2']);

        await container.read(provider.notifier).loadMore();
        expect(server.requested.length, 3);
      },
    );

    test('first-load error, then retry succeeds', () async {
      final server = _Server()..failuresLeft = 1;
      final provider = _providerFor(server);
      final container = ProviderContainer();
      addTearDown(container.dispose);
      final sub = container.listen(provider, (_, _) {});
      addTearDown(sub.close);

      await _settle();
      expect(container.read(provider).firstError, isNotNull);
      expect(container.read(provider).hasLoaded, isFalse);

      await container.read(provider.notifier).retry();
      expect(container.read(provider).items.length, 10);
      expect(container.read(provider).firstError, isNull);
    });

    test('next-page error keeps items and retry loads the page', () async {
      final server = _Server();
      final provider = _providerFor(server);
      final container = ProviderContainer();
      addTearDown(container.dispose);
      final sub = container.listen(provider, (_, _) {});
      addTearDown(sub.close);
      await _settle();

      server.failuresLeft = 1;
      await container.read(provider.notifier).loadMore();
      expect(container.read(provider).moreError, isNotNull);
      expect(container.read(provider).items.length, 10);

      await container.read(provider.notifier).loadMore();
      expect(server.requested, [null, '1']);

      await container.read(provider.notifier).retry();
      expect(container.read(provider).items.length, 20);
      expect(container.read(provider).moreError, isNull);
    });

    test('refresh failure keeps items and sets refreshError', () async {
      final server = _Server();
      final provider = _providerFor(server);
      final container = ProviderContainer();
      addTearDown(container.dispose);
      final sub = container.listen(provider, (_, _) {});
      addTearDown(sub.close);
      await _settle();
      await container.read(provider.notifier).loadMore();

      server.failuresLeft = 1;
      await container.read(provider.notifier).refresh();
      expect(container.read(provider).items.length, 20);
      expect(container.read(provider).refreshError, isNotNull);

      await container.read(provider.notifier).refresh();
      expect(container.read(provider).items.length, 10);
      expect(container.read(provider).refreshError, isNull);
    });

    test('updateItem, prepend and removeWhere edit the loaded list', () async {
      final server = _Server(pages: 1);
      final provider = _providerFor(server);
      final container = ProviderContainer();
      addTearDown(container.dispose);
      final sub = container.listen(provider, (_, _) {});
      addTearDown(sub.close);
      await _settle();

      final pager = container.read(provider.notifier)
        ..prepend(-1)
        ..prepend(3)
        ..removeWhere((i) => i.isEven);
      expect(container.read(provider).items, [-1, 1, 3, 5, 7, 9]);
      pager.updateItem(5);
      expect(container.read(provider).items.length, 6);
    });
  });

  group('PagedListView', () {
    Widget host(NotifierProvider<CursorPager<int>, PagedState<int>> provider) =>
        localizedTestApp(
          Scaffold(
            body: PagedListView<int>(
              provider: provider,
              keyPrefix: 'test',
              itemBuilder: (context, item) => SizedBox(
                height: 80,
                child: Text('item $item', key: ValueKey('test.item.$item')),
              ),
            ),
          ),
        );

    testWidgets('shows loading, then items, and loads the next page near '
        'the end', (tester) async {
      final server = _Server(pages: 2);
      await tester.pumpWidget(host(_providerFor(server)));
      expect(find.byKey(const ValueKey('test.loading')), findsOneWidget);
      await tester.pump();
      await tester.pump();
      expect(find.text('item 0'), findsOneWidget);

      await tester.scrollUntilVisible(
        find.byKey(const ValueKey('test.item.19')),
        300,
      );
      await tester.pump();
      expect(server.requested, [null, '1']);
      expect(find.byKey(const ValueKey('test.item.19')), findsOneWidget);
    });

    testWidgets('first-load error shows retry that reloads', (tester) async {
      final server = _Server(pages: 1)..failuresLeft = 1;
      await tester.pumpWidget(host(_providerFor(server)));
      await tester.pump();
      await tester.pump();
      expect(find.byKey(const ValueKey('test.error')), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('test.error.retry')));
      await tester.pump();
      await tester.pump();
      expect(find.text('item 0'), findsOneWidget);
    });

    testWidgets('next-page error shows the inline retry row', (tester) async {
      final server = _Server(pages: 2)..failOnceCursors.add('1');
      await tester.pumpWidget(host(_providerFor(server)));
      for (var i = 0; i < 4; i++) {
        await tester.pump();
      }
      await tester.scrollUntilVisible(
        find.byKey(const ValueKey('test.loadMore.retry')),
        300,
      );
      expect(server.requested, [null, '1']);
      await tester.tap(find.byKey(const ValueKey('test.loadMore.retry')));
      for (var i = 0; i < 3; i++) {
        await tester.pump();
      }
      expect(server.requested, [null, '1', '1']);
      await tester.scrollUntilVisible(
        find.byKey(const ValueKey('test.item.19')),
        300,
      );
      expect(find.byKey(const ValueKey('test.item.19')), findsOneWidget);
    });

    testWidgets('empty list shows the empty state', (tester) async {
      final provider = NotifierProvider<CursorPager<int>, PagedState<int>>(
        () => CursorPager<int>(
          fetcher: (ref) =>
              (cursor) async => const CursorPage<int>.empty(),
          idOf: (i) => i,
        ),
      );
      await tester.pumpWidget(host(provider));
      await tester.pump();
      await tester.pump();
      expect(find.text('Burada henüz bir şey yok'), findsOneWidget);
    });
  });
}
