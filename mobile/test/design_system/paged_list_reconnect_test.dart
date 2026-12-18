import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/connectivity/connectivity_providers.dart';
import 'package:circuif/core/connectivity/connectivity_service.dart';
import 'package:circuif/core/connectivity/offline_banner_scope.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import '../helpers/ui_harness.dart';

/// One page of three items; counts the first-page requests.
class _Server {
  int firstPageRequests = 0;
  bool fail = false;

  Future<CursorPage<int>> fetch(String? cursor) async {
    if (cursor == null) {
      firstPageRequests++;
    }
    if (fail) {
      throw Exception('offline');
    }
    return const CursorPage(items: [1, 2, 3]);
  }
}

void main() {
  late _Server server;
  late NotifierProvider<CursorPager<int>, PagedState<int>> provider;
  late FakeConnectivityService connectivity;

  setUp(() {
    server = _Server();
    provider = NotifierProvider<CursorPager<int>, PagedState<int>>(
      () => CursorPager<int>(fetcher: (ref) => server.fetch, idOf: (i) => i),
    );
    connectivity = FakeConnectivityService();
  });

  Widget list({bool visible = true, bool shellBanner = false}) =>
      localizedTestApp(
        overrides: [
          connectivityServiceProvider.overrideWithValue(connectivity),
        ],
        Scaffold(
          body: OfflineBannerScope(
            showing: shellBanner,
            child: TickerMode(
              enabled: visible,
              child: PagedListView<int>(
                provider: provider,
                keyPrefix: 'numbers',
                itemBuilder: (context, item) => Text('item $item'),
              ),
            ),
          ),
        ),
      );

  testWidgets('a visible list reloads page 1 when the device is back '
      'online', (tester) async {
    await tester.pumpWidget(list());
    await tester.pumpAndSettle();
    expect(server.firstPageRequests, 1);

    connectivity.online = false;
    await tester.pumpAndSettle();
    expect(server.firstPageRequests, 1);

    connectivity.online = true;
    await tester.pumpAndSettle();
    expect(server.firstPageRequests, 2);
    expect(find.text('item 3'), findsOneWidget);

    // Online again without an offline phase: nothing more.
    connectivity.online = true;
    await tester.pumpAndSettle();
    expect(server.firstPageRequests, 2);
  });

  testWidgets('a hidden list (ticker off) does not reload', (tester) async {
    await tester.pumpWidget(list(visible: false));
    await tester.pumpAndSettle();
    connectivity.online = false;
    await tester.pumpAndSettle();
    connectivity.online = true;
    await tester.pumpAndSettle();
    expect(server.firstPageRequests, 1);
  });

  testWidgets('a failed first load is retried when back online', (
    tester,
  ) async {
    server.fail = true;
    await tester.pumpWidget(list());
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('numbers.error')), findsOneWidget);

    connectivity.online = false;
    await tester.pumpAndSettle();
    server.fail = false;
    connectivity.online = true;
    await tester.pumpAndSettle();
    expect(find.text('item 1'), findsOneWidget);
  });

  testWidgets('the refresh-failed banner gives way to the shell banner', (
    tester,
  ) async {
    await tester.pumpWidget(list(shellBanner: true));
    await tester.pumpAndSettle();
    server.fail = true;
    final container = ProviderScope.containerOf(
      tester.element(find.byType(PagedListView<int>)),
    );
    await container.read(provider.notifier).refresh();
    await tester.pumpAndSettle();
    expect(container.read(provider).refreshError, isNotNull);
    expect(find.byKey(const ValueKey('offline.banner')), findsNothing);

    await tester.pumpWidget(list());
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('offline.banner')), findsOneWidget);
  });
}
