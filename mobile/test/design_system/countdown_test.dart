import 'package:circuif/core/time/clock.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

void main() {
  test('secondsUntil rounds up and is 0 when nothing is left', () {
    final now = DateTime.utc(2026, 4, 12, 7, 30);
    expect(secondsUntil(null, now), 0);
    expect(secondsUntil(now, now), 0);
    expect(secondsUntil(now.subtract(const Duration(seconds: 3)), now), 0);
    expect(secondsUntil(now.add(const Duration(milliseconds: 1)), now), 1);
    expect(secondsUntil(now.add(const Duration(seconds: 20)), now), 20);
    expect(secondsUntil(now.add(const Duration(milliseconds: 20001)), now), 21);
  });

  testWidgets('ticks once per second down to zero, then stops', (tester) async {
    final clock = FakeClock();
    final until = clock.now().add(const Duration(seconds: 3));
    final seen = <int>[];
    await tester.pumpWidget(
      Directionality(
        textDirection: TextDirection.ltr,
        child: CountdownBuilder(
          until: until,
          now: clock.now,
          builder: (context, seconds) {
            seen.add(seconds);
            return Text('$seconds');
          },
        ),
      ),
    );
    expect(find.text('3'), findsOneWidget);
    for (final expected in ['2', '1', '0']) {
      clock.advance(const Duration(seconds: 1));
      await tester.pump(const Duration(seconds: 1));
      expect(find.text(expected), findsOneWidget);
    }
    final builds = seen.length;
    clock.advance(const Duration(seconds: 5));
    await tester.pump(const Duration(seconds: 5));
    expect(seen.length, builds, reason: 'no timer after zero');
    expect(seen.toSet(), {3, 2, 1, 0});
  });

  testWidgets('a new end restarts the countdown', (tester) async {
    final clock = FakeClock();
    Widget host(DateTime? until) => Directionality(
      textDirection: TextDirection.ltr,
      child: CountdownBuilder(
        until: until,
        now: clock.now,
        builder: (context, seconds) => Text('$seconds'),
      ),
    );
    await tester.pumpWidget(host(null));
    expect(find.text('0'), findsOneWidget);
    await tester.pumpWidget(host(clock.now().add(const Duration(seconds: 2))));
    expect(find.text('2'), findsOneWidget);
    clock.advance(const Duration(seconds: 2));
    await tester.pump(const Duration(seconds: 2));
    expect(find.text('0'), findsOneWidget);
  });

  testWidgets('a wait that does not end on a whole second changes on time', (
    tester,
  ) async {
    // 4.03 s left shows 5 and must turn to 4 after 30 ms, not a second
    // later; zero comes exactly at the end.
    final clock = FakeClock();
    final until = clock.now().add(const Duration(milliseconds: 4030));
    await tester.pumpWidget(
      Directionality(
        textDirection: TextDirection.ltr,
        child: CountdownBuilder(
          until: until,
          now: clock.now,
          builder: (context, seconds) => Text('$seconds'),
        ),
      ),
    );
    expect(find.text('5'), findsOneWidget);
    clock.advance(const Duration(milliseconds: 30));
    await tester.pump(const Duration(milliseconds: 30));
    expect(find.text('4'), findsOneWidget);
    for (final expected in ['3', '2', '1', '0']) {
      clock.advance(const Duration(seconds: 1));
      await tester.pump(const Duration(seconds: 1));
      expect(find.text(expected), findsOneWidget);
    }
    expect(clock.now(), until);
  });

  testWidgets('a clock that does not move wakes at most once a second', (
    tester,
  ) async {
    final clock = FakeClock();
    var builds = 0;
    await tester.pumpWidget(
      Directionality(
        textDirection: TextDirection.ltr,
        child: CountdownBuilder(
          until: clock.now().add(const Duration(milliseconds: 2500)),
          now: clock.now,
          builder: (context, seconds) {
            builds++;
            return Text('$seconds');
          },
        ),
      ),
    );
    await tester.pump(const Duration(seconds: 5));
    expect(find.text('3'), findsOneWidget);
    expect(builds, lessThanOrEqualTo(7));
  });
}
