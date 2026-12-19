import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/features/auth/presentation/login_screen.dart';
import 'package:circuif/features/auth/presentation/register_screen.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'account_helpers.dart';

Finder _key(String key) => find.byKey(ValueKey(key));

bool _enabled(WidgetTester tester, String key) =>
    tester
        .widget<FilledButton>(
          find.descendant(of: _key(key), matching: find.byType(FilledButton)),
        )
        .onPressed !=
    null;

Future<void> _enter(WidgetTester tester, String key, String text) async {
  await tester.enterText(
    find.descendant(of: _key(key), matching: find.byType(TextField)),
    text,
  );
  await tester.pump();
}

String _fieldText(WidgetTester tester, String key) => tester
    .widget<TextField>(
      find.descendant(of: _key(key), matching: find.byType(TextField)),
    )
    .controller!
    .text;

void main() {
  late FakeBackend backend;
  late ProviderContainer c;

  Future<void> pumpScreen(WidgetTester tester, Widget screen) async {
    backend = newTestBackend();
    c = accountContainer(backend);
    addTearDown(c.dispose);
    await c.read(sessionControllerProvider.notifier).restore();
    await tester.pumpWidget(accountTestApp(c, screen));
    await tester.pump();
  }

  group('login', () {
    testWidgets('submit is disabled until both fields are filled', (
      tester,
    ) async {
      await pumpScreen(tester, const LoginScreen());
      expect(_enabled(tester, 'login.submit'), isFalse);
      await _enter(tester, 'login.email', 'demo@example.com');
      expect(_enabled(tester, 'login.submit'), isFalse);
      await _enter(tester, 'login.password', testPassword);
      expect(_enabled(tester, 'login.submit'), isTrue);
      await tester.tap(_key('login.submit'));
      await tester.pumpAndSettle();
      expect(c.read(sessionControllerProvider), isA<SessionSignedIn>());
    });

    testWidgets('invalid credentials clear the password', (tester) async {
      await pumpScreen(tester, const LoginScreen());
      await _enter(tester, 'login.email', 'demo@example.com');
      await _enter(tester, 'login.password', testPassword);
      backend.failNext(
        'auth.login',
        const ProblemException(status: 401, code: 'invalid_credentials'),
      );
      await tester.tap(_key('login.submit'));
      await tester.pumpAndSettle();
      expect(_key('login.error'), findsOneWidget);
      expect(find.text('E-posta veya şifre hatalı.'), findsOneWidget);
      expect(_fieldText(tester, 'login.password'), isEmpty);
    });

    testWidgets('banned account explains and stays on login', (tester) async {
      await pumpScreen(tester, const LoginScreen());
      await _enter(tester, 'login.email', 'yasakli@example.com');
      await _enter(tester, 'login.password', testPassword);
      await tester.tap(_key('login.submit'));
      await tester.pumpAndSettle();
      expect(find.textContaining('kullanıma kapatılmış'), findsOneWidget);
      expect(c.read(sessionControllerProvider), isA<SessionSignedOut>());
    });

    testWidgets('frozen account can be reactivated from the dialog', (
      tester,
    ) async {
      await pumpScreen(tester, const LoginScreen());
      backend.userByEmail('demo@example.com')!.status = UserStatus.frozen;
      await _enter(tester, 'login.email', 'demo@example.com');
      await _enter(tester, 'login.password', testPassword);
      await tester.tap(_key('login.submit'));
      await tester.pumpAndSettle();
      expect(_key('login.frozenDialog'), findsOneWidget);
      await tester.tap(_key('login.reactivate'));
      await tester.pumpAndSettle();
      expect(c.read(sessionControllerProvider), isA<SessionSignedIn>());
      expect(
        backend.userByEmail('demo@example.com')!.status,
        UserStatus.active,
      );
    });

    testWidgets('429 disables submit with a live countdown', (tester) async {
      await pumpScreen(tester, const LoginScreen());
      await _enter(tester, 'login.email', 'demo@example.com');
      await _enter(tester, 'login.password', testPassword);
      backend.failNext(
        'auth.login',
        const ProblemException(
          status: 429,
          code: 'rate_limited',
          retryAfter: Duration(seconds: 30),
        ),
      );
      await tester.tap(_key('login.submit'));
      await tester.pump();
      await tester.pump();
      expect(find.textContaining('30'), findsOneWidget);
      expect(_enabled(tester, 'login.submit'), isFalse);
      await tester.pump(const Duration(seconds: 10));
      expect(find.textContaining('20'), findsOneWidget);
      await tester.pump(const Duration(seconds: 21));
      expect(_enabled(tester, 'login.submit'), isTrue);
    });

    testWidgets('the reason of a closed account is shown', (tester) async {
      await pumpScreen(tester, const LoginScreen());
      await c.read(sessionControllerProvider.notifier).endSessionLocally();
      await tester.pump();
      expect(_key('login.reason'), findsOneWidget);
    });
  });

  group('register', () {
    Future<void> fillValid(WidgetTester tester) async {
      await _enter(tester, 'register.email', 'yeni@example.com');
      await _enter(tester, 'register.username', 'yeni.kullanici');
      await _enter(tester, 'register.password', 'guclu-sifre-2026');
      await _enter(tester, 'register.passwordConfirm', 'guclu-sifre-2026');
    }

    testWidgets('client rules keep submit disabled', (tester) async {
      await pumpScreen(tester, const RegisterScreen());
      await fillValid(tester);
      expect(_enabled(tester, 'register.submit'), isTrue);
      await _enter(tester, 'register.username', 'ab');
      expect(find.textContaining('3-30 karakter olmalı'), findsOneWidget);
      expect(_enabled(tester, 'register.submit'), isFalse);
      await _enter(tester, 'register.username', 'yeni.kullanici');
      await _enter(tester, 'register.passwordConfirm', 'baska-sifre-2026');
      expect(find.text('Şifreler aynı değil.'), findsOneWidget);
      expect(_enabled(tester, 'register.submit'), isFalse);
    });

    testWidgets('weak password issues appear under the password', (
      tester,
    ) async {
      await pumpScreen(tester, const RegisterScreen());
      await fillValid(tester);
      backend.failNext(
        'auth.register',
        const ProblemException(
          status: 422,
          code: 'weak_password',
          weakPasswordIssues: ['too_common', 'sequential'],
        ),
      );
      await tester.tap(_key('register.submit'));
      await tester.pumpAndSettle();
      expect(find.textContaining('çok yaygın'), findsOneWidget);
      expect(find.textContaining('ardışık'), findsWidgets);
    });

    testWidgets('username_taken stays on the username field', (tester) async {
      await pumpScreen(tester, const RegisterScreen());
      await fillValid(tester);
      await _enter(tester, 'register.username', 'uzman.ayse');
      await tester.tap(_key('register.submit'));
      await tester.pumpAndSettle();
      expect(find.text('Bu kullanıcı adı alınmış.'), findsOneWidget);
      expect(_fieldText(tester, 'register.email'), 'yeni@example.com');
    });

    testWidgets('success signs the new account in', (tester) async {
      await pumpScreen(tester, const RegisterScreen());
      await fillValid(tester);
      await tester.tap(_key('register.submit'));
      await tester.pumpAndSettle();
      final state = c.read(sessionControllerProvider);
      expect(state, isA<SessionSignedIn>());
      final user = (state as SessionSignedIn).user;
      expect(user.username, 'yeni.kullanici');
      expect(user.displayName, isNull);
    });
  });
}
