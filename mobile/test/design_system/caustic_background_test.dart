import 'dart:async';
import 'dart:ui' as ui;

import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

/// The bundled program, loaded once for the tests that need it.
ui.FragmentProgram? _bundled;

Future<ui.FragmentProgram?> _bundledProgram(WidgetTester tester) async =>
    _bundled ??= await tester.runAsync<ui.FragmentProgram?>(loadCausticProgram);

Widget _host({
  CausticRuntime runtime = const CausticRuntime(),
  bool disableAnimations = false,
  CausticMotion motion = CausticMotion.auto,
  RouteObserver<ModalRoute<Object?>>? observer,
  bool forcePainter = false,
  ThemeMode themeMode = ThemeMode.light,
}) {
  final container = ProviderContainer(
    overrides: [
      causticRuntimeProvider.overrideWithValue(runtime),
      if (observer != null) routeObserverProvider.overrideWithValue(observer),
    ],
  );
  addTearDown(container.dispose);
  Widget background = CausticBackground(
    motion: motion,
    child: const Center(child: Text('content')),
  );
  if (forcePainter) {
    background = CausticOverrides(forcePainter: true, child: background);
  }
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp(
      theme: CircuifTheme.light(),
      darkTheme: CircuifTheme.dark(),
      themeMode: themeMode,
      navigatorObservers: [?observer],
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(context)
            .copyWith(disableAnimations: disableAnimations),
        child: child!,
      ),
      home: Scaffold(body: background),
    ),
  );
}

CustomPainter _light(WidgetTester tester) => tester
    .widget<CustomPaint>(
      find.byKey(const ValueKey('caustic.light'), skipOffstage: false),
    )
    .painter!;

double _time(WidgetTester tester) => switch (_light(tester)) {
  final CausticPainter p => p.time.value,
  final CausticShaderPainter p => p.time.value,
  final other => fail('unexpected painter $other'),
};

/// Moves the app through the valid lifecycle transitions to [target].
void _lifecycle(WidgetTester tester, AppLifecycleState target) {
  const order = [
    AppLifecycleState.resumed,
    AppLifecycleState.inactive,
    AppLifecycleState.hidden,
    AppLifecycleState.paused,
  ];
  final current = tester.binding.lifecycleState ?? AppLifecycleState.resumed;
  var i = order.indexOf(current);
  final to = order.indexOf(target);
  while (i != to) {
    i += to > i ? 1 : -1;
    tester.binding.handleAppLifecycleStateChanged(order[i]);
  }
}

void main() {
  group('loadCausticProgram', () {
    test('a failing loader selects the painter (null program)', () async {
      final program = await loadCausticProgram(
        loader: () async => throw StateError('no shader'),
      );
      expect(program, isNull);
    });

    test('a loader slower than the timeout selects the painter', () async {
      final never = Completer<ui.FragmentProgram>();
      final program = await loadCausticProgram(
        loader: () => never.future,
        timeout: const Duration(milliseconds: 20),
      );
      expect(program, isNull);
    });

    test('the default timeout is 2 s', () {
      expect(causticShaderLoadTimeout, const Duration(seconds: 2));
    });

    testWidgets('the bundled shader compiles, loads and draws a frame', (
      tester,
    ) async {
      expect(await _bundledProgram(tester), isNotNull);
    });
  });

  group('quality and pause rules', () {
    test('animated only with auto motion, bootstrap and no reduce motion', () {
      expect(
        causticQuality(
          motion: CausticMotion.auto,
          animationAllowed: true,
          reducedMotion: false,
        ),
        CausticQuality.animated,
      );
      for (final (motion, allowed, reduced) in const [
        (CausticMotion.still, true, false),
        (CausticMotion.auto, false, false),
        (CausticMotion.auto, true, true),
      ]) {
        expect(
          causticQuality(
            motion: motion,
            animationAllowed: allowed,
            reducedMotion: reduced,
          ),
          CausticQuality.still,
          reason: '$motion allowed=$allowed reduced=$reduced',
        );
      }
    });

    test('ticks only while animated, resumed and on the top route', () {
      expect(
        causticTicks(
          quality: CausticQuality.animated,
          appResumed: true,
          routeVisible: true,
        ),
        isTrue,
      );
      expect(
        causticTicks(
          quality: CausticQuality.animated,
          appResumed: false,
          routeVisible: true,
        ),
        isFalse,
      );
      expect(
        causticTicks(
          quality: CausticQuality.animated,
          appResumed: true,
          routeVisible: false,
        ),
        isFalse,
      );
      expect(
        causticTicks(
          quality: CausticQuality.still,
          appResumed: true,
          routeVisible: true,
        ),
        isFalse,
      );
    });

    test('uTime runs at 0.35 per second and wraps at 600', () {
      expect(causticTime(const Duration(seconds: 10)), closeTo(3.5, 1e-9));
      expect(
        causticTime(const Duration(seconds: 2000)),
        closeTo(700 % 600, 1e-9),
      );
    });
  });

  group('CausticBackground', () {
    testWidgets('without bootstrap: still painter frame, no ticker', (
      tester,
    ) async {
      await tester.pumpWidget(_host());
      await tester.pumpAndSettle();
      expect(_light(tester), isA<CausticPainter>());
      expect(_time(tester), causticStillTime);
      expect(tester.binding.transientCallbackCount, 0);
      expect(find.text('content'), findsOneWidget);
    });

    testWidgets('animates at about 30 fps when allowed', (tester) async {
      await tester.pumpWidget(
        _host(runtime: const CausticRuntime(animationAllowed: true)),
      );
      expect(tester.binding.transientCallbackCount, greaterThan(0));
      await tester.pump(const Duration(milliseconds: 100));
      final first = _time(tester);
      await tester.pump(const Duration(milliseconds: 10));
      expect(_time(tester), first, reason: 'less than 33 ms: no repaint');
      await tester.pump(const Duration(milliseconds: 40));
      expect(_time(tester), greaterThan(first));
    });

    testWidgets('reduced motion: still frame and no active ticker', (
      tester,
    ) async {
      await tester.pumpWidget(
        _host(
          runtime: const CausticRuntime(animationAllowed: true),
          disableAnimations: true,
        ),
      );
      await tester.pump(const Duration(seconds: 1));
      expect(tester.binding.transientCallbackCount, 0);
      expect(_time(tester), causticStillTime);
    });

    testWidgets('motion still never ticks', (tester) async {
      await tester.pumpWidget(
        _host(
          runtime: const CausticRuntime(animationAllowed: true),
          motion: CausticMotion.still,
        ),
      );
      await tester.pump(const Duration(seconds: 1));
      expect(tester.binding.transientCallbackCount, 0);
      expect(_time(tester), causticStillTime);
    });

    testWidgets('pauses while another route covers it and resumes after', (
      tester,
    ) async {
      final observer = RouteObserver<ModalRoute<Object?>>();
      await tester.pumpWidget(
        _host(
          runtime: const CausticRuntime(animationAllowed: true),
          observer: observer,
        ),
      );
      await tester.pump(const Duration(milliseconds: 100));

      // A dialog keeps the page on stage (tickers stay enabled), so only the
      // route observer can stop the light.
      unawaited(
        showDialog<void>(
          context: tester.element(find.text('content')),
          builder: (context) => const AlertDialog(content: Text('dialog')),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('dialog'), findsOneWidget);
      final paused = _time(tester);
      await tester.pump(const Duration(seconds: 1));
      expect(_time(tester), paused);
      expect(tester.binding.transientCallbackCount, 0);

      Navigator.of(tester.element(find.text('dialog'))).pop();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      final resumed = _time(tester);
      expect(resumed, greaterThan(paused));
      await tester.pump(const Duration(milliseconds: 100));
      expect(_time(tester), greaterThan(resumed));
      expect(
        resumed - paused,
        lessThan(0.35),
        reason: 'continues from where it paused, without the covered second',
      );
    });

    testWidgets('pauses while the app is in the background', (tester) async {
      addTearDown(() => _lifecycle(tester, AppLifecycleState.resumed));
      await tester.pumpWidget(
        _host(runtime: const CausticRuntime(animationAllowed: true)),
      );
      await tester.pump(const Duration(milliseconds: 100));

      _lifecycle(tester, AppLifecycleState.paused);
      await tester.pump();
      final paused = _time(tester);
      await tester.pump(const Duration(seconds: 2));
      expect(_time(tester), paused);
      expect(tester.binding.transientCallbackCount, 0);

      _lifecycle(tester, AppLifecycleState.resumed);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(_time(tester), greaterThan(paused));
    });

    testWidgets('uses the shader when loaded, the painter otherwise', (
      tester,
    ) async {
      final program = await _bundledProgram(tester);
      await tester.pumpWidget(_host(runtime: CausticRuntime(program: program)));
      expect(_light(tester), isA<CausticShaderPainter>());
      expect(tester.takeException(), isNull);

      await tester.pumpWidget(
        _host(runtime: CausticRuntime(program: program), forcePainter: true),
      );
      expect(_light(tester), isA<CausticPainter>());

      await tester.pumpWidget(
        _host(
          runtime: CausticRuntime(program: program),
          themeMode: ThemeMode.dark,
        ),
      );
      await tester.pumpAndSettle();
      final painter = _light(tester) as CausticShaderPainter;
      expect(painter.palette, same(CausticPalette.dark));
      expect(tester.takeException(), isNull);
    });

    testWidgets('the painter fallback draws animated frames without errors', (
      tester,
    ) async {
      await tester.pumpWidget(
        _host(
          runtime: const CausticRuntime(animationAllowed: true),
          themeMode: ThemeMode.dark,
        ),
      );
      for (var i = 0; i < 5; i++) {
        await tester.pump(const Duration(milliseconds: 50));
      }
      expect(_light(tester), isA<CausticPainter>());
      expect(tester.takeException(), isNull);
    });

    testWidgets('the light is excluded from semantics', (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host());
      expect(find.text('content'), findsOneWidget);
      expect(
        find.ancestor(
          of: find.byKey(const ValueKey('caustic.light')),
          matching: find.byType(ExcludeSemantics),
        ),
        findsOneWidget,
      );
      handle.dispose();
    });
  });

  testWidgets('CausticOrb is a still 120 dp circle with the icon', (
    tester,
  ) async {
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          causticRuntimeProvider.overrideWithValue(
            const CausticRuntime(animationAllowed: true),
          ),
        ],
        child: MaterialApp(
          theme: CircuifTheme.light(),
          home: const Scaffold(
            body: Center(child: CausticOrb(icon: Icons.eco_rounded)),
          ),
        ),
      ),
    );
    expect(tester.getSize(find.byType(CausticOrb)), const Size(120, 120));
    expect(find.byIcon(Icons.eco_rounded), findsOneWidget);
    await tester.pump(const Duration(seconds: 1));
    expect(tester.binding.transientCallbackCount, 0);
  });

  testWidgets('EmptyView shows its icon in a CausticOrb', (tester) async {
    await tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          theme: CircuifTheme.light(),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: const Scaffold(body: EmptyView(icon: Icons.forum_rounded)),
        ),
      ),
    );
    expect(
      find.descendant(
        of: find.byType(CausticOrb),
        matching: find.byIcon(Icons.forum_rounded),
      ),
      findsOneWidget,
    );
  });
}
