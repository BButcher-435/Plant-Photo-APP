import 'package:circuif/app/routes.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/settings/fake_account_overrides.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// A password the fake server accepts (10+ characters).
const String testPassword = 'dogaseverim1';

/// A container in fake mode with the core and account fakes on [backend].
ProviderContainer accountContainer(
  FakeBackend backend, {
  List<Override> extra = const [],
}) => ProviderContainer(
  overrides: [
    ...coreFakeOverrides(backend),
    ...accountFakeOverrides(backend),
    ...extra,
  ],
);

/// Restores (no stored token) and signs [email] in.
Future<void> signInDemo(
  ProviderContainer container, {
  String email = 'demo@example.com',
}) async {
  final session = container.read(sessionControllerProvider.notifier);
  await session.restore();
  await session.signIn(email, testPassword);
}

/// [child] in a Turkish `MaterialApp` on [container].
Widget accountTestApp(ProviderContainer container, Widget child) =>
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        theme: CircuifTheme.light(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: child,
      ),
    );

/// A router app that starts at [initial] with [routes] plus a login
/// marker screen, so navigation and sign-out redirects can be checked.
Widget accountRouterApp(
  ProviderContainer container,
  String initial,
  Map<String, Widget Function()> routes,
) {
  final router = GoRouter(
    initialLocation: initial,
    routes: [
      GoRoute(
        path: AppRoutes.login,
        builder: (context, state) =>
            const Scaffold(body: Text('login', key: ValueKey('test.login'))),
      ),
      for (final entry in routes.entries)
        GoRoute(path: entry.key, builder: (context, state) => entry.value()),
    ],
  );
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp.router(
      theme: CircuifTheme.light(),
      routerConfig: router,
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
    ),
  );
}
