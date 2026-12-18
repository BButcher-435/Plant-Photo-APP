// NearbyController: the feed opt-in and the map's "Konumuma git" are
// separate, a held cell younger than 5 minutes is reused by every path, the
// device is not read in the background, and a refresh that finds no
// position neither turns "Yakınımda" off nor holds the feed request.

import 'dart:async';

import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/h3/h3_providers.dart';
import 'package:circuif/core/location/coarse_location.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/location/nearby.dart';
import 'package:circuif/core/time/clock.dart';
import 'package:circuif/fake_api/fake_coarse_location.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import '../../helpers/test_h3_service.dart';

/// A location service whose reads wait for [release].
final class _GatedLocation implements CoarseLocationService {
  _GatedLocation(this._inner);

  final FakeCoarseLocationService _inner;
  Completer<void>? gate;

  @override
  Future<bool> needsPermissionPrompt() => _inner.needsPermissionPrompt();

  @override
  Future<NearCellResult> currentNearCell() async {
    final result = _inner.currentNearCell();
    final wait = gate;
    if (wait != null) {
      await wait.future;
    }
    return result;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const h3 = TestH3Service();
  late FakeClock clock;
  late FakeCoarseLocationService location;
  late ProviderContainer container;

  ProviderContainer build(CoarseLocationService service) => ProviderContainer(
    overrides: [
      clockProvider.overrideWithValue(clock),
      h3ServiceProvider.overrideWithValue(h3),
      coarseLocationServiceProvider.overrideWithValue(service),
    ],
  );

  setUp(() {
    clock = FakeClock();
    location = FakeCoarseLocationService(h3);
    container = build(location);
  });

  tearDown(() => container.dispose());

  NearbyController controller() => container.read(nearbyProvider.notifier);
  NearbyState state() => container.read(nearbyProvider);

  test('"Konumuma git" reads the cell without turning "Yakınımda" on; a '
      'second tap within 5 minutes reads nothing', () async {
    expect((await controller().locate())?.value, spilCell6);
    expect(state().enabled, isFalse);
    expect(await controller().current(), isNull, reason: 'feed sends none');

    clock.advance(const Duration(minutes: 4));
    expect((await controller().locate())?.value, spilCell6);
    expect(location.calls, 1);

    // Turning "Yakınımda" on reuses the fresh cell too.
    expect((await controller().enable())?.value, spilCell6);
    expect(state().enabled, isTrue);
    expect(location.calls, 1);

    clock.advance(const Duration(minutes: 2));
    expect((await controller().locate())?.value, spilCell6);
    expect(location.calls, 2);
  });

  testWidgets('P2: no device read while the app is in the background', (
    tester,
  ) async {
    await controller().enable();
    clock.advance(const Duration(minutes: 6));
    tester.binding
      ..handleAppLifecycleStateChanged(AppLifecycleState.inactive)
      ..handleAppLifecycleStateChanged(AppLifecycleState.hidden)
      ..handleAppLifecycleStateChanged(AppLifecycleState.paused);
    expect((await controller().current())?.value, spilCell6);
    expect(location.calls, 1, reason: 'the older cell, no read');

    tester.binding
      ..handleAppLifecycleStateChanged(AppLifecycleState.hidden)
      ..handleAppLifecycleStateChanged(AppLifecycleState.inactive)
      ..handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pump();
    expect(location.calls, 2, reason: 'refreshed on resume');
  });

  test('a refresh without a fix keeps "Yakınımda" and the cell and is not '
      'retried for 5 minutes', () async {
    await controller().enable();
    clock.advance(const Duration(minutes: 6));
    location.failure = LocationFailure.unavailable;
    expect((await controller().current())?.value, spilCell6);
    await pumpEventQueue();
    expect(location.calls, 2);
    expect(state().enabled, isTrue);
    expect(state().cell?.value, spilCell6);
    expect(state().failure, LocationFailure.unavailable);

    clock.advance(const Duration(minutes: 1));
    expect((await controller().current())?.value, spilCell6);
    expect(location.calls, 2);

    // The location service switched off: no cell is sent, the opt-in stays.
    clock.advance(const Duration(minutes: 5));
    location.failure = LocationFailure.serviceDisabled;
    await controller().current();
    await pumpEventQueue();
    expect(state().enabled, isTrue);
    expect(state().cell, isNull);
    expect(await controller().current(), isNull);

    // Back on: the next request reads a cell again.
    location.failure = null;
    expect((await controller().current())?.value, spilCell6);
    expect(state().enabled, isTrue);

    // A refused permission is the only failure that turns it off.
    clock.advance(const Duration(minutes: 6));
    location.failure = LocationFailure.denied;
    await controller().current();
    await pumpEventQueue();
    expect(state().enabled, isFalse);
    expect(state().cell, isNull);
  });

  test('a feed request does not wait for a slow refresh', () async {
    final gated = _GatedLocation(location);
    container.dispose();
    container = build(gated);
    await controller().enable();
    clock.advance(const Duration(minutes: 6));
    gated.gate = Completer<void>();
    final cell = await controller().current().timeout(
      const Duration(seconds: 1),
    );
    expect(cell?.value, spilCell6, reason: 'the held cell, at once');
    expect(state().busy, isTrue);
    gated.gate!.complete();
    await pumpEventQueue();
    expect(state().busy, isFalse);
    expect(location.calls, 2);
  });

  test('turning "Yakınımda" off during a read drops its result', () async {
    final gated = _GatedLocation(location)..gate = Completer<void>();
    container.dispose();
    container = build(gated);
    final pending = controller().enable();
    controller().disable();
    gated.gate!.complete();
    expect(await pending, isNull);
    expect(state().enabled, isFalse);
    expect(state().cell, isNull);
    // A new opt-in is not tied to the dropped read.
    gated.gate = null;
    expect((await controller().enable())?.value, spilCell6);
  });
}
