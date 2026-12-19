import 'package:circuif/app/app.dart';
import 'package:circuif/app/preferences.dart';
import 'package:circuif/app/router.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/connectivity/connectivity_providers.dart';
import 'package:circuif/core/connectivity/connectivity_service.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/settings/presentation/app_settings_screen.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Remembers the policy and transition builder its page sees and counts
/// taps in its own state (to prove the page survives a setting change).
class _Probe extends StatefulWidget {
  const _Probe();

  @override
  State<_Probe> createState() => _ProbeState();
}

class _ProbeState extends State<_Probe> {
  int taps = 0;

  @override
  Widget build(BuildContext context) {
    _seenReduced = MotionPolicy.of(context).reduced;
    _seenBuilder = Theme.of(context)
        .pageTransitionsTheme
        .builders[Theme.of(context).platform];
    return Scaffold(
      body: CausticBackground(
        child: Center(
          child: GestureDetector(
            key: const ValueKey('probe.tap'),
            onTap: () => setState(() => taps++),
            child: Text('taps $taps'),
          ),
        ),
      ),
    );
  }
}

bool? _seenReduced;
PageTransitionsBuilder? _seenBuilder;

Future<ProviderContainer> _pumpApp(
  WidgetTester tester, {
  Map<String, Object> stored = const {},
}) async {
  SharedPreferences.setMockInitialValues(stored);
  final preferences = await SharedPreferences.getInstance();
  final router = GoRouter(
    routes: [
      GoRoute(path: '/', builder: (_, _) => const _Probe()),
      GoRoute(
        path: '/next',
        builder: (_, _) => const Scaffold(body: Text('next page')),
      ),
    ],
  );
  addTearDown(router.dispose);
  final container = ProviderContainer(
    overrides: [
      sharedPreferencesProvider.overrideWithValue(preferences),
      routerProvider.overrideWithValue(router),
      causticRuntimeProvider.overrideWithValue(
        const CausticRuntime(animationAllowed: true),
      ),
    ],
  );
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(container: container, child: const CircuifApp()),
  );
  await tester.pump();
  return container;
}

void _platformReducesMotion(WidgetTester tester) {
  tester.platformDispatcher.accessibilityFeaturesTestValue =
      const FakeAccessibilityFeatures(disableAnimations: true);
  addTearDown(tester.platformDispatcher.clearAccessibilityFeaturesTestValue);
}

/// Session controller fixed on a signed-in user, without requests.
class _SignedIn extends SessionController {
  @override
  SessionState build() => const SessionSignedIn(
    UserMe(
      id: 'u1',
      email: 'demo@example.com',
      role: UserRole.user,
      status: UserStatus.active,
      username: 'demo',
      displayName: 'Deniz Demo',
      avatarUrl: null,
      specialties: [],
    ),
  );
}

/// The real app with its own router, signed in, so the home shell shows.
Future<void> _pumpShell(
  WidgetTester tester, {
  Map<String, Object> stored = const {},
}) async {
  SharedPreferences.setMockInitialValues(stored);
  final preferences = await SharedPreferences.getInstance();
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        sharedPreferencesProvider.overrideWithValue(preferences),
        sessionControllerProvider.overrideWith(_SignedIn.new),
        connectivityServiceProvider.overrideWithValue(
          FakeConnectivityService(),
        ),
      ],
      child: const CircuifApp(),
    ),
  );
  await tester.pumpAndSettle();
}

NavigationBar _navBar(WidgetTester tester) =>
    tester.widget<NavigationBar>(find.byKey(const ValueKey('nav.bar')));

void main() {
  setUp(() {
    _seenReduced = null;
    _seenBuilder = null;
  });

  group('MotionPolicy.resolve (DESIGN_SYSTEM.md 9.3)', () {
    test('platform flag OR "Açık"; "Kapalı" never forces motion on', () {
      for (final (platform, setting, expected) in [
        (false, ReduceMotion.system, false),
        (true, ReduceMotion.system, true),
        (false, ReduceMotion.on, true),
        (true, ReduceMotion.on, true),
        (false, ReduceMotion.off, false),
        (true, ReduceMotion.off, true),
      ]) {
        expect(
          MotionPolicy.resolve(platformReduced: platform, setting: setting),
          expected,
          reason: 'platform $platform, setting $setting',
        );
      }
    });

    test('stored names; unknown or missing values mean system', () {
      expect(ReduceMotion.fromName('on'), ReduceMotion.on);
      expect(ReduceMotion.fromName('off'), ReduceMotion.off);
      expect(ReduceMotion.fromName(null), ReduceMotion.system);
      expect(ReduceMotion.fromName('sometimes'), ReduceMotion.system);
    });

    test('durations collapse to zero only when reduced', () {
      const normal = Duration(milliseconds: 240);
      expect(const MotionPolicy(reduced: false).duration(normal), normal);
      expect(const MotionPolicy(reduced: true).duration(normal), Duration.zero);
    });
  });

  group('MotionPolicyScope in the app', () {
    testWidgets('default: motion on, caustics tick, normal transitions', (
      tester,
    ) async {
      await _pumpApp(tester);
      expect(_seenReduced, isFalse);
      expect(_seenBuilder, isNot(isA<ReducedMotionPageTransitionsBuilder>()));
      expect(tester.binding.transientCallbackCount, greaterThan(0));
    });

    testWidgets('stored "Açık": still caustics and a 150 ms fade', (
      tester,
    ) async {
      await _pumpApp(tester, stored: {kReduceMotionPreferenceKey: 'on'});
      expect(_seenReduced, isTrue);
      expect(_seenBuilder, isA<ReducedMotionPageTransitionsBuilder>());
      await tester.pump(const Duration(seconds: 1));
      expect(tester.binding.transientCallbackCount, 0);

      final context = tester.element(find.byType(_Probe));
      GoRouter.of(context).go('/next');
      await tester.pump();
      await tester.pump();
      final route = ModalRoute.of(tester.element(find.text('next page')))!;
      expect(route.transitionDuration, reducedMotionRouteDuration);
      // Done well before the 300 ms of the normal transition.
      await tester.pump(const Duration(milliseconds: 200));
      expect(route.animation!.status, AnimationStatus.completed);
      expect(tester.binding.transientCallbackCount, 0);
    });

    testWidgets('"Kapalı" keeps the platform flag in force', (tester) async {
      _platformReducesMotion(tester);
      await _pumpApp(tester, stored: {kReduceMotionPreferenceKey: 'off'});
      expect(_seenReduced, isTrue);
      expect(_seenBuilder, isA<ReducedMotionPageTransitionsBuilder>());
      await tester.pump(const Duration(seconds: 1));
      expect(tester.binding.transientCallbackCount, 0);
    });

    testWidgets('changing the setting applies at once and keeps the page', (
      tester,
    ) async {
      final container = await _pumpApp(tester);
      await tester.tap(find.byKey(const ValueKey('probe.tap')));
      await tester.pump();
      expect(find.text('taps 1'), findsOneWidget);
      expect(tester.binding.transientCallbackCount, greaterThan(0));

      await container
          .read(reduceMotionProvider.notifier)
          .setReduceMotion(ReduceMotion.on);
      await tester.pump();
      expect(_seenReduced, isTrue);
      expect(find.text('taps 1'), findsOneWidget, reason: 'state kept');
      await tester.pump(const Duration(milliseconds: 100));
      expect(tester.binding.transientCallbackCount, 0);

      await container
          .read(reduceMotionProvider.notifier)
          .setReduceMotion(ReduceMotion.system);
      await tester.pump();
      expect(_seenReduced, isFalse);
      expect(tester.binding.transientCallbackCount, greaterThan(0));
    });

    testWidgets('reduced motion: the shell nav indicator switches instantly', (
      tester,
    ) async {
      await _pumpShell(tester, stored: {kReduceMotionPreferenceKey: 'on'});
      expect(_navBar(tester).animationDuration, Duration.zero);
    });

    testWidgets('motion allowed: the shell nav indicator animates', (
      tester,
    ) async {
      await _pumpShell(tester);
      expect(_navBar(tester).animationDuration, isNull);
    });
  });

  group('S25 "Hareketi azalt"', () {
    testWidgets('segments Sistem / Açık / Kapalı, stored on the device', (
      tester,
    ) async {
      SharedPreferences.setMockInitialValues({});
      final preferences = await SharedPreferences.getInstance();
      final container = ProviderContainer(
        overrides: [sharedPreferencesProvider.overrideWithValue(preferences)],
      );
      addTearDown(container.dispose);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: const MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: AppSettingsScreen(),
          ),
        ),
      );
      await tester.pumpAndSettle();
      final motion = find.byKey(const ValueKey('appSettings.motion'));
      expect(motion, findsOneWidget);
      expect(container.read(reduceMotionProvider), ReduceMotion.system);
      for (final label in ['Sistem', 'Açık', 'Kapalı']) {
        expect(
          find.descendant(of: motion, matching: find.text(label)),
          findsOneWidget,
        );
      }

      await tester.tap(
        find.descendant(of: motion, matching: find.text('Açık')),
      );
      await tester.pumpAndSettle();
      expect(container.read(reduceMotionProvider), ReduceMotion.on);
      expect(preferences.getString(kReduceMotionPreferenceKey), 'on');

      // A restart reads the stored value.
      final restarted = ProviderContainer(
        overrides: [sharedPreferencesProvider.overrideWithValue(preferences)],
      );
      addTearDown(restarted.dispose);
      expect(restarted.read(reduceMotionProvider), ReduceMotion.on);

      await tester.tap(
        find.descendant(of: motion, matching: find.text('Kapalı')),
      );
      await tester.pumpAndSettle();
      expect(preferences.getString(kReduceMotionPreferenceKey), 'off');
      // The theme segments are a separate control.
      expect(container.read(themeModeProvider), ThemeMode.system);
    });
  });
}
