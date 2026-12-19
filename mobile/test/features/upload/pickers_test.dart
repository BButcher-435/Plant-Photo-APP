import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/location/raw_gps_fix.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/features/upload/presentation/location_picker_screen.dart';
import 'package:circuif/features/upload/presentation/species_picker_sheet.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import 'capture_test_helpers.dart';

void main() {
  late CaptureHarness h;

  setUp(() async {
    h = await CaptureHarness.create();
  });

  tearDown(() => h.container.dispose());

  Widget host(Future<Object?> Function(BuildContext) open, List<Object?> out) =>
      h.app([
        GoRoute(
          path: '/',
          builder: (context, state) => Scaffold(
            body: Center(
              child: TextButton(
                key: const ValueKey('open'),
                onPressed: () async => out.add(await open(context)),
                child: const Text('open'),
              ),
            ),
          ),
        ),
        GoRoute(
          path: '/picker',
          builder: (context, state) =>
              const LocationPickerScreen(initialZoom: 10),
        ),
      ], initialLocation: '/');

  FilledButton confirmButton(WidgetTester tester) => tester.widget(
    find.descendant(
      of: find.byKey(const ValueKey('locationPicker.confirm')),
      matching: find.byType(FilledButton),
    ),
  );

  testWidgets('S07a-1: zoom 10 disables confirm, zoom 13 returns the centre', (
    tester,
  ) async {
    final out = <Object?>[];
    await tester.pumpWidget(
      host((context) => context.push<RawGpsFix>('/picker'), out),
    );
    await tester.tap(find.byKey(const ValueKey('open')));
    await tester.pumpAndSettle();

    expect(confirmButton(tester).onPressed, isNull);
    expect(find.text('Konumu seçmek için yakınlaştır'), findsOneWidget);
    for (var i = 0; i < 3; i++) {
      await tester.tap(find.byKey(const ValueKey('locationPicker.zoomIn')));
      await tester.pumpAndSettle();
    }
    expect(confirmButton(tester).onPressed, isNotNull);
    await tester.tap(find.byKey(const ValueKey('locationPicker.confirm')));
    await tester.pumpAndSettle();

    final fix = out.single! as RawGpsFix;
    expect(fix.isValid, isTrue);
    expect(fix.accuracyM, isNull);
    expect(find.textContaining(RegExp(r'\d+\.\d{3,}')), findsNothing);
  });

  testWidgets('S26-1/S26-3: browse without q, one debounced search, tap '
      'returns the species', (tester) async {
    final out = <Object?>[];
    await tester.pumpWidget(host(showSpeciesPicker, out));
    await tester.tap(find.byKey(const ValueKey('open')));
    await tester.pumpAndSettle();

    expect(find.byKey(const ValueKey('speciesPicker.sheet')), findsOneWidget);
    expect(h.species.lists.single.q, isNull);

    await tester.enterText(
      find.byKey(const ValueKey('speciesPicker.search')),
      'ç',
    );
    await tester.pump(const Duration(milliseconds: 400));
    expect(h.species.lists, hasLength(1));

    await tester.enterText(
      find.byKey(const ValueKey('speciesPicker.search')),
      'çam',
    );
    await tester.pump(const Duration(milliseconds: 200));
    expect(h.species.lists, hasLength(1));
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pumpAndSettle();
    expect(h.species.lists, hasLength(2));
    expect(h.species.lists.last.q, 'çam');
    expect(h.species.lists.last.cursor, isNull);

    final row = find.byWidgetPredicate(
      (w) =>
          w.key is ValueKey<String> &&
          (w.key! as ValueKey<String>).value.startsWith('speciesPicker.item.'),
    );
    expect(row, findsWidgets);
    await tester.tap(row.first);
    await tester.pumpAndSettle();
    expect(out.single, isA<SpeciesSummary>());
    expect((out.single! as SpeciesSummary).displayName, contains('çam'));
  });

  testWidgets('S26-2: a category lock offers only its chips and filters', (
    tester,
  ) async {
    final out = <Object?>[];
    await tester.pumpWidget(
      host(
        (context) => showSpeciesPicker(context, categoryLock: const ['flower']),
        out,
      ),
    );
    await tester.tap(find.byKey(const ValueKey('open')));
    await tester.pumpAndSettle();

    expect(
      find.byKey(const ValueKey('speciesPicker.category.flower')),
      findsOneWidget,
    );
    expect(
      find.byKey(const ValueKey('speciesPicker.category.all')),
      findsNothing,
    );
    expect(
      find.byKey(const ValueKey('speciesPicker.category.tree')),
      findsNothing,
    );
    expect(h.species.lists.every((l) => l.category == 'flower'), isTrue);
  });

  test('search mode needs two letters or digits', () {
    expect(isSpeciesSearchText(' ç '), isFalse);
    expect(isSpeciesSearchText('çam'), isTrue);
    expect(isSpeciesSearchText('a-'), isFalse);
  });

  test('platform fixes clamp accuracy and drop invalid altitude', () {
    final fix = fixFromPlatform(
      latitude: 38.5,
      longitude: 27.5,
      accuracy: 250000,
      altitude: 12000,
      altitudeAccuracy: 3,
      hasAltitude: true,
    )!;
    expect(fix.accuracyM, 100000);
    expect(fix.altitudeM, isNull);
    final noVertical = fixFromPlatform(
      latitude: 38.5,
      longitude: 27.5,
      accuracy: 8,
      altitude: 900,
      altitudeAccuracy: 0,
      hasAltitude: true,
    )!;
    expect(noVertical.altitudeM, isNull);
    final ok = fixFromPlatform(
      latitude: 38.5,
      longitude: 27.5,
      accuracy: 8,
      altitude: 900,
      altitudeAccuracy: 4,
      hasAltitude: true,
    )!;
    expect(ok.altitudeM, 900);
    expect(
      fixFromPlatform(
        latitude: 0,
        longitude: 0,
        accuracy: 5,
        altitude: 0,
        altitudeAccuracy: 0,
        hasAltitude: false,
      ),
      isNull,
    );
  });
}
