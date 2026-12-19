import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

const _hidden = ProblemException(status: 404, code: 'user_not_found');

/// Two pages of 10 integers; [failWith] is thrown once by the next fetch.
class _Server {
  final List<String?> requested = [];
  Exception? failWith;

  Future<CursorPage<int>> fetch(String? cursor) async {
    requested.add(cursor);
    final error = failWith;
    if (error != null) {
      failWith = null;
      throw error;
    }
    final page = cursor == null ? 0 : int.parse(cursor);
    return CursorPage(
      items: [for (var i = page * 10; i < page * 10 + 10; i++) i],
      nextCursor: page == 0 ? '1' : null,
    );
  }
}

NotifierProvider<CursorPager<int>, PagedState<int>> _providerFor(
  _Server server,
) => NotifierProvider<CursorPager<int>, PagedState<int>>(
  () => CursorPager<int>(
    fetcher: (ref) => server.fetch,
    idOf: (i) => i,
    isUnavailable: (error) => error is ProblemException && error.status == 404,
  ),
);

Future<PagedState<int>> _loaded(
  ProviderContainer container,
  NotifierProvider<CursorPager<int>, PagedState<int>> provider,
) async {
  final sub = container.listen(provider, (_, _) {});
  addTearDown(sub.close);
  await Future<void>.delayed(Duration.zero);
  return container.read(provider);
}

void main() {
  test(
    'a refresh answered with an unavailable error drops the items',
    () async {
      final server = _Server();
      final provider = _providerFor(server);
      final container = ProviderContainer();
      addTearDown(container.dispose);
      expect((await _loaded(container, provider)).items, hasLength(10));

      server.failWith = _hidden;
      await container.read(provider.notifier).refresh();
      final state = container.read(provider);
      expect(state.items, isEmpty);
      expect(state.hasLoaded, isFalse);
      expect(state.firstError, _hidden);
      expect(state.refreshError, isNull);
      expect(state.hasMore, isFalse);

      // Asking again starts from page 1.
      await container.read(provider.notifier).refresh();
      expect(container.read(provider).items, hasLength(10));
      expect(container.read(provider).firstError, isNull);
    },
  );

  test(
    'a next page answered with an unavailable error drops the items',
    () async {
      final server = _Server();
      final provider = _providerFor(server);
      final container = ProviderContainer();
      addTearDown(container.dispose);
      await _loaded(container, provider);

      server.failWith = _hidden;
      await container.read(provider.notifier).loadMore();
      final state = container.read(provider);
      expect(server.requested, [null, '1']);
      expect(state.items, isEmpty);
      expect(state.hasLoaded, isFalse);
      expect(state.firstError, _hidden);
      expect(state.moreError, isNull);
    },
  );

  test('other errors keep the items as before', () async {
    final server = _Server();
    final provider = _providerFor(server);
    final container = ProviderContainer();
    addTearDown(container.dispose);
    await _loaded(container, provider);

    server.failWith = const NetworkException();
    await container.read(provider.notifier).refresh();
    expect(container.read(provider).items, hasLength(10));
    expect(container.read(provider).refreshError, isA<NetworkException>());

    server.failWith = const ProblemException(status: 500, code: 'internal');
    await container.read(provider.notifier).loadMore();
    expect(container.read(provider).items, hasLength(10));
    expect(container.read(provider).moreError, isA<ProblemException>());
  });

  test('without isUnavailable a 404 refresh keeps the items', () async {
    final server = _Server();
    final provider = NotifierProvider<CursorPager<int>, PagedState<int>>(
      () => CursorPager<int>(fetcher: (ref) => server.fetch, idOf: (i) => i),
    );
    final container = ProviderContainer();
    addTearDown(container.dispose);
    await _loaded(container, provider);

    server.failWith = _hidden;
    await container.read(provider.notifier).refresh();
    expect(container.read(provider).items, hasLength(10));
    expect(container.read(provider).refreshError, _hidden);
  });
}
