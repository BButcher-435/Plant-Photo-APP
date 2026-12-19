import 'package:circuif/app/app.dart';
import 'package:circuif/app/router.dart';
import 'package:circuif/app/routes.dart';
import 'package:circuif/app/unread_badges.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/user.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

UserMe _user({UserRole role = UserRole.user}) => UserMe(
  id: 'u1',
  email: 'demo@example.com',
  role: role,
  status: UserStatus.active,
  username: 'demo',
  displayName: 'Deniz Demo',
  avatarUrl: null,
  specialties: const [],
);

/// Session controller with a fixed state and no requests.
class _FixedSession extends SessionController {
  _FixedSession(this._initial);

  final SessionState _initial;

  @override
  SessionState build() => _initial;

  void emit(SessionState next) => state = next;
}

String? _redirect(SessionState session, String path) =>
    sessionRedirect(session, Uri.parse(path));

void main() {
  group('sessionRedirect', () {
    test('unknown session goes to splash', () {
      expect(_redirect(const SessionUnknown(), AppRoutes.feed), '/splash');
      expect(_redirect(const SessionUnknown(), AppRoutes.splash), isNull);
    });

    test('signed out goes to login but keeps login and register', () {
      const out = SessionSignedOut();
      expect(_redirect(out, AppRoutes.feed), '/login');
      expect(_redirect(out, AppRoutes.splash), '/login');
      expect(_redirect(out, AppRoutes.login), isNull);
      expect(_redirect(out, AppRoutes.register), isNull);
    });

    test('signed in leaves splash and auth routes for the feed', () {
      final signedIn = SessionSignedIn(_user());
      expect(_redirect(signedIn, AppRoutes.splash), '/feed');
      expect(_redirect(signedIn, AppRoutes.login), '/feed');
      expect(_redirect(signedIn, AppRoutes.register), '/feed');
      expect(_redirect(signedIn, AppRoutes.postDetail('p1')), isNull);
    });

    test('expert-only routes redirect non-experts', () {
      final user = SessionSignedIn(_user());
      final expert = SessionSignedIn(_user(role: UserRole.expert));
      expect(_redirect(user, AppRoutes.review), '/feed');
      expect(_redirect(user, AppRoutes.reviewDetail('o1')), '/feed');
      expect(_redirect(expert, AppRoutes.review), isNull);
      expect(_redirect(expert, AppRoutes.reviewDetail('o1')), isNull);
      expect(AppRoutes.isExpertOnly('/reviewers'), isFalse);
    });
  });

  group('app shell', () {
    Future<_FixedSession> pumpApp(
      WidgetTester tester,
      SessionState initial,
    ) async {
      late _FixedSession session;
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            sessionControllerProvider.overrideWith(() {
              session = _FixedSession(initial);
              return session;
            }),
          ],
          child: const CircuifApp(),
        ),
      );
      await tester.pumpAndSettle();
      return session;
    }

    testWidgets('unknown session shows the splash screen', (tester) async {
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            sessionControllerProvider.overrideWith(
              () => _FixedSession(const SessionUnknown()),
            ),
          ],
          child: const CircuifApp(),
        ),
      );
      await tester.pump();
      expect(find.byKey(const ValueKey('splash.loading')), findsOneWidget);
    });

    testWidgets('restore error on splash offers a retry', (tester) async {
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            sessionControllerProvider.overrideWith(
              () => _FixedSession(SessionUnknown(restoreError: Exception())),
            ),
          ],
          child: const CircuifApp(),
        ),
      );
      await tester.pump();
      expect(find.byKey(const ValueKey('splash.retry')), findsOneWidget);
    });

    testWidgets('signed out shows login', (tester) async {
      await pumpApp(tester, const SessionSignedOut());
      expect(find.byKey(const ValueKey('login.submit')), findsOneWidget);
    });

    testWidgets('signed in shows the shell with five tabs and switches tabs', (
      tester,
    ) async {
      await pumpApp(tester, SessionSignedIn(_user()));
      for (final key in [
        'nav.feed',
        'nav.map',
        'nav.capture',
        'nav.messages',
        'nav.profile',
      ]) {
        expect(find.byKey(ValueKey(key)), findsOneWidget);
      }
      expect(find.byKey(const ValueKey('feed.screen')), findsOneWidget);
      expect(find.text('Akış'), findsWidgets);
      expect(find.text('Mesajlar'), findsWidgets);

      await tester.tap(find.byKey(const ValueKey('nav.map')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('map.screen')), findsOneWidget);

      await tester.tap(find.byKey(const ValueKey('nav.profile')));
      await tester.pumpAndSettle();
      expect(find.text('Deniz Demo'), findsOneWidget);
    });

    testWidgets('unread badges show counts and hide at zero', (tester) async {
      await pumpApp(tester, SessionSignedIn(_user()));
      final container = ProviderScope.containerOf(
        tester.element(find.byType(NavigationBar)),
      );
      expect(find.byKey(const ValueKey('nav.messages.badge')), findsNothing);
      container.read(messagesUnreadCountProvider.notifier).set(3);
      container.read(notificationsUnreadCountProvider.notifier).set(150);
      await tester.pumpAndSettle();
      expect(find.text('3'), findsOneWidget);
      // The notifications count shows on the Profil tab and on the bell of
      // the Akış app bar.
      expect(find.text('99+'), findsNWidgets(2));
      expect(find.byKey(const ValueKey('nav.profile.badge')), findsOneWidget);
      expect(find.byKey(const ValueKey('nav.unreadBadge')), findsOneWidget);
      container.read(messagesUnreadCountProvider.notifier).set(0);
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('nav.messages.badge')), findsNothing);
    });

    testWidgets('sign-out state change returns to login', (tester) async {
      final session = await pumpApp(tester, SessionSignedIn(_user()));
      session.emit(const SessionSignedOut());
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('login.submit')), findsOneWidget);
    });

    testWidgets('non-expert opening the review route lands on the feed', (
      tester,
    ) async {
      await pumpApp(tester, SessionSignedIn(_user()));
      final router = ProviderScope.containerOf(
        tester.element(find.byType(NavigationBar)),
      ).read(routerProvider);
      router.go(AppRoutes.review);
      await tester.pumpAndSettle();
      expect(
        router.routerDelegate.currentConfiguration.uri.path,
        AppRoutes.feed,
      );
    });

    testWidgets('photo viewer route opens over the shell', (tester) async {
      await pumpApp(tester, SessionSignedIn(_user()));
      final router = ProviderScope.containerOf(
        tester.element(find.byType(NavigationBar)),
      ).read(routerProvider);
      router.go(AppRoutes.photo);
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('photo.pager')), findsOneWidget);
    });
  });
}
