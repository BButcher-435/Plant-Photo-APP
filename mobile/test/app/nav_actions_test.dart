import 'package:circuif/app/nav_actions.dart';
import 'package:circuif/app/routes.dart';
import 'package:circuif/app/unread_badges.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

void main() {
  Widget app(ProviderContainer container) {
    Widget stub(GoRouterState state) =>
        Scaffold(body: Text('stub:${state.uri.path}'));
    final router = GoRouter(
      initialLocation: AppRoutes.feed,
      routes: [
        GoRoute(
          path: AppRoutes.feed,
          builder: (_, _) => Scaffold(
            appBar: AppBar(
              actions: const [NavSpeciesAction(), NavNotificationsAction()],
            ),
          ),
        ),
        GoRoute(path: AppRoutes.species, builder: (_, state) => stub(state)),
        GoRoute(
          path: AppRoutes.notifications,
          builder: (_, state) => stub(state),
        ),
      ],
    );
    return UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        theme: CircuifTheme.light(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        routerConfig: router,
      ),
    );
  }

  testWidgets('nav.species opens the encyclopedia', (tester) async {
    final container = ProviderContainer();
    addTearDown(container.dispose);
    await tester.pumpWidget(app(container));
    await tester.pumpAndSettle();

    expect(find.byTooltip('Tür ansiklopedisi'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('nav.species')));
    await tester.pumpAndSettle();
    expect(find.text('stub:${AppRoutes.species}'), findsOneWidget);
  });

  testWidgets('nav.notifications shows the unread badge and opens S22', (
    tester,
  ) async {
    final container = ProviderContainer();
    addTearDown(container.dispose);
    await tester.pumpWidget(app(container));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('nav.unreadBadge')), findsNothing);

    container.read(notificationsUnreadCountProvider.notifier).set(4);
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('nav.unreadBadge')), findsOneWidget);
    expect(find.text('4'), findsOneWidget);

    await tester.tap(find.byKey(const ValueKey('nav.notifications')));
    await tester.pumpAndSettle();
    expect(find.text('stub:${AppRoutes.notifications}'), findsOneWidget);
  });
}
