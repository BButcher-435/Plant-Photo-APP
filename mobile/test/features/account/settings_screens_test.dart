import 'package:circuif/app/preferences.dart';
import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/settings/fake_settings_world.dart';
import 'package:circuif/features/account/presentation/change_password_screen.dart';
import 'package:circuif/features/account/presentation/close_account_screen.dart';
import 'package:circuif/features/account/presentation/edit_profile_screen.dart';
import 'package:circuif/features/settings/presentation/app_settings_screen.dart';
import 'package:circuif/features/settings/presentation/notification_settings_screen.dart';
import 'package:circuif/features/settings/presentation/privacy_settings_screen.dart';
import 'package:circuif/features/settings/presentation/settings_screen.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'account_helpers.dart';

Finder _key(String key) => find.byKey(ValueKey(key));

Future<void> _enter(WidgetTester tester, String key, String text) async {
  await tester.enterText(
    find.descendant(of: _key(key), matching: find.byType(TextField)),
    text,
  );
  await tester.pump();
}

void main() {
  late FakeBackend backend;
  late ProviderContainer c;

  Future<void> signedIn(WidgetTester tester) async {
    tester.view
      ..physicalSize = const Size(800, 3000)
      ..devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    backend = newTestBackend();
    c = accountContainer(backend);
    addTearDown(c.dispose);
    await signInDemo(c);
  }

  Future<void> pump(WidgetTester tester, Widget screen) async {
    await signedIn(tester);
    await tester.pumpWidget(accountTestApp(c, screen));
    await tester.pumpAndSettle();
  }

  String userId() => c.read(currentUserProvider)!.id;

  group('settings home', () {
    testWidgets('lists the entries and opens privacy', (tester) async {
      await signedIn(tester);
      await tester.pumpWidget(
        accountRouterApp(c, AppRoutes.settings, {
          AppRoutes.settings: SettingsScreen.new,
          AppRoutes.settingsPrivacy: PrivacySettingsScreen.new,
        }),
      );
      await tester.pumpAndSettle();
      for (final key in [
        'settings.header',
        'settings.editProfile',
        'settings.password',
        'settings.close',
        'settings.privacy',
        'settings.notifications',
        'settings.appSettings',
        'settings.signOut',
        'settings.signOutEverywhere',
      ]) {
        await tester.ensureVisible(_key(key));
        expect(_key(key), findsOneWidget, reason: key);
      }
      await tester.ensureVisible(_key('settings.privacy'));
      await tester.tap(_key('settings.privacy'));
      await tester.pumpAndSettle();
      expect(_key('privacy.list'), findsOneWidget);
    });

    testWidgets('sign out everywhere ends the session', (tester) async {
      await signedIn(tester);
      await tester.pumpWidget(
        accountRouterApp(c, AppRoutes.settings, {
          AppRoutes.settings: SettingsScreen.new,
        }),
      );
      await tester.pumpAndSettle();
      await tester.ensureVisible(_key('settings.signOutEverywhere'));
      await tester.tap(_key('settings.signOutEverywhere'));
      await tester.pumpAndSettle();
      await tester.tap(_key('dialog.confirm'));
      await tester.pumpAndSettle();
      expect(c.read(sessionControllerProvider), isA<SessionSignedOut>());
    });
  });

  group('privacy', () {
    testWidgets('loading error offers a retry', (tester) async {
      await signedIn(tester);
      backend.failNext('settings.get', const NetworkException());
      await tester.pumpWidget(accountTestApp(c, const PrivacySettingsScreen()));
      await tester.pumpAndSettle();
      expect(_key('privacy.error'), findsOneWidget);
      await tester.tap(_key('privacy.error.retry'));
      await tester.pumpAndSettle();
      expect(_key('privacy.list'), findsOneWidget);
    });

    testWidgets('changes are sent and applied to existing observations', (
      tester,
    ) async {
      await pump(tester, const PrivacySettingsScreen());
      await tester.tap(_key('privacy.profile.private'));
      await tester.pumpAndSettle();
      expect(
        backend.users[userId()]!.profileVisibility,
        ContentVisibility.private,
      );

      await tester.ensureVisible(_key('privacy.location.generalized'));
      await tester.tap(_key('privacy.location.generalized'));
      await tester.pumpAndSettle();
      await tester.ensureVisible(_key('privacy.applyLocation'));
      await tester.tap(_key('privacy.applyLocation'));
      await tester.pumpAndSettle();
      await tester.tap(_key('dialog.confirm'));
      await tester.pumpAndSettle();
      expect(FakeSettingsWorld.of(backend).locationApplyCount, 1);
      expect(find.textContaining('uygulanıyor'), findsOneWidget);

      await tester.ensureVisible(_key('privacy.journal'));
      await tester.tap(_key('privacy.journal'));
      await tester.pumpAndSettle();
      final settings = FakeSettingsWorld.of(backend)
          .settingsOf(backend.users[userId()]!);
      expect(settings.showJournalPublicly, isFalse);
      expect(settings.locationPrecision, LocationVisibility.generalized);
    });

    testWidgets('a failed change rolls back with a message', (tester) async {
      await pump(tester, const PrivacySettingsScreen());
      backend.failNext('settings.update', const NetworkException());
      await tester.tap(_key('privacy.messages.nobody'));
      await tester.pumpAndSettle();
      expect(find.textContaining('kaydedilemedi'), findsOneWidget);
      final tile = tester.widget<ListTile>(
        find.descendant(
          of: _key('privacy.messages.followers'),
          matching: find.byType(ListTile),
        ),
      );
      expect(tile.selected, isTrue);
    });
  });

  testWidgets('notification preferences toggle one kind', (tester) async {
    await pump(tester, const NotificationSettingsScreen());
    expect(_key('notificationPrefs.post_liked'), findsOneWidget);
    await tester.tap(_key('notificationPrefs.post_liked'));
    await tester.pumpAndSettle();
    final prefs = FakeSettingsWorld.of(backend)
        .notificationsOf(backend.users[userId()]!);
    expect(
      prefs.items.firstWhere((i) => i.kind == 'post_liked').inApp,
      isFalse,
    );
  });

  group('app settings', () {
    testWidgets('theme switches at once; no fake panel outside fake mode', (
      tester,
    ) async {
      await pump(tester, const AppSettingsScreen());
      expect(_key('appSettings.fake.offline'), findsNothing);
      await tester.tap(find.text('Koyu'));
      await tester.pumpAndSettle();
      expect(c.read(themeModeProvider), ThemeMode.dark);
      expect(_key('appSettings.licenses'), findsOneWidget);
      expect(_key('appSettings.about'), findsOneWidget);
      await tester.tap(_key('appSettings.privacy'));
      await tester.pumpAndSettle();
      expect(_key('appSettings.privacyText'), findsOneWidget);
    });

    testWidgets('fake panel: offline, latency and re-seed', (tester) async {
      await pump(tester, const AppSettingsScreen(showFakePanel: true));
      for (final key in [
        'appSettings.fake.offline',
        'appSettings.fake.latency',
        'appSettings.fake.reset',
      ]) {
        await tester.ensureVisible(_key(key));
        expect(_key(key), findsOneWidget);
      }
      await tester.ensureVisible(_key('appSettings.fake.offline'));
      await tester.tap(_key('appSettings.fake.offline'));
      await tester.pumpAndSettle();
      expect(backend.offline, isTrue);
      await tester.tap(find.text('1000 ms'));
      await tester.pumpAndSettle();
      expect(backend.latency, const Duration(milliseconds: 1000));
      backend
        ..offline = false
        ..latency = Duration.zero;
      await tester.ensureVisible(_key('appSettings.fake.reset'));
      await tester.tap(_key('appSettings.fake.reset'));
      await tester.pumpAndSettle();
      await tester.tap(_key('dialog.confirm'));
      await tester.pumpAndSettle();
      expect(c.read(sessionControllerProvider), isA<SessionSignedOut>());
    });
  });

  group('account', () {
    testWidgets('edit profile saves changed fields only', (tester) async {
      await pump(tester, const EditProfileScreen());
      expect(_key('editProfile.form'), findsOneWidget);
      await _enter(tester, 'editProfile.displayName', 'Deniz Doğa');
      await _enter(tester, 'editProfile.locationLabel', 'Spil Dağı');
      await tester.ensureVisible(_key('editProfile.save'));
      await tester.tap(_key('editProfile.save'));
      await tester.pumpAndSettle();
      final user = backend.users[userId()]!;
      expect(user.displayName, 'Deniz Doğa');
      expect(user.locationLabel, 'Spil Dağı');
      expect(user.username, 'demo');
      expect(c.read(currentUserProvider)!.displayName, 'Deniz Doğa');
    });

    testWidgets('edit profile shows username_taken on the field', (
      tester,
    ) async {
      await pump(tester, const EditProfileScreen());
      await _enter(tester, 'editProfile.username', 'uzman.ayse');
      await tester.ensureVisible(_key('editProfile.save'));
      await tester.tap(_key('editProfile.save'));
      await tester.pumpAndSettle();
      expect(find.text('Bu kullanıcı adı alınmış.'), findsOneWidget);
    });

    testWidgets('password change: wrong password, then success', (
      tester,
    ) async {
      await pump(tester, const ChangePasswordScreen());
      await _enter(tester, 'password.current', 'kisa');
      await _enter(tester, 'password.new', 'yepyeni-sifre-42');
      await _enter(tester, 'password.confirm', 'yepyeni-sifre-42');
      await tester.tap(_key('password.submit'));
      await tester.pumpAndSettle();
      expect(find.text('Şifre yanlış.'), findsOneWidget);
      expect(c.read(sessionControllerProvider), isA<SessionSignedIn>());
      await _enter(tester, 'password.current', testPassword);
      await tester.tap(_key('password.submit'));
      await tester.pumpAndSettle();
      expect(find.textContaining('Şifren değiştirildi'), findsOneWidget);
      expect(c.read(sessionControllerProvider), isA<SessionSignedIn>());
    });

    testWidgets('freeze with the password signs out to login', (tester) async {
      await signedIn(tester);
      await tester.pumpWidget(
        accountRouterApp(c, AppRoutes.accountClose, {
          AppRoutes.accountClose: CloseAccountScreen.new,
        }),
      );
      await tester.pumpAndSettle();
      await tester.tap(_key('close.freeze'));
      await tester.pumpAndSettle();
      await _enter(tester, 'close.dialog.password', 'kisa');
      await tester.tap(_key('close.dialog.confirm'));
      await tester.pumpAndSettle();
      expect(find.text('Şifre yanlış.'), findsOneWidget);
      await _enter(tester, 'close.dialog.password', testPassword);
      await tester.tap(_key('close.dialog.confirm'));
      await tester.pumpAndSettle();
      final state = c.read(sessionControllerProvider);
      expect(state, isA<SessionSignedOut>());
      expect((state as SessionSignedOut).reason, SignOutReason.accountClosed);
      expect(
        backend.users[backend.userIdsByKey['demo']]!.status,
        UserStatus.frozen,
      );
    });

    testWidgets('delete needs the acknowledgement', (tester) async {
      await pump(tester, const CloseAccountScreen());
      await tester.tap(_key('close.delete'));
      await tester.pumpAndSettle();
      await _enter(tester, 'close.dialog.password', testPassword);
      final confirm = find.descendant(
        of: _key('close.dialog.confirm'),
        matching: find.byType(FilledButton),
      );
      expect(tester.widget<FilledButton>(confirm).onPressed, isNull);
      await tester.tap(_key('close.dialog.ack'));
      await tester.pumpAndSettle();
      expect(tester.widget<FilledButton>(confirm).onPressed, isNotNull);
      await tester.tap(_key('close.dialog.confirm'));
      await tester.pumpAndSettle();
      expect(c.read(sessionControllerProvider), isA<SessionSignedOut>());
      expect(
        backend.users[backend.userIdsByKey['demo']]!.status,
        UserStatus.deleted,
      );
    });
  });
}
