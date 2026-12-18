import 'dart:async';

import 'package:circuif/core/connectivity/connectivity_providers.dart';
import 'package:circuif/core/connectivity/connectivity_service.dart';
import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mocktail/mocktail.dart';

class _MockConnectivity extends Mock implements Connectivity {}

/// Answers the initial check only when [release] completes.
final class _SlowService implements ConnectivityService {
  final Completer<bool> release = Completer<bool>();
  final StreamController<bool> controller = StreamController<bool>.broadcast();

  @override
  Future<bool> isOnline() => release.future;

  @override
  Stream<bool> get changes => controller.stream;

  Future<void> dispose() => controller.close();
}

Future<void> _settle() => Future<void>.delayed(Duration.zero);

void main() {
  group('isOnlineResult', () {
    test('any network counts as online, only none is offline', () {
      expect(isOnlineResult([ConnectivityResult.wifi]), isTrue);
      expect(isOnlineResult([ConnectivityResult.mobile]), isTrue);
      expect(
        isOnlineResult([ConnectivityResult.none, ConnectivityResult.vpn]),
        isTrue,
      );
      expect(isOnlineResult([ConnectivityResult.none]), isFalse);
      expect(isOnlineResult(const []), isFalse);
    });
  });

  group('PluginConnectivityService', () {
    test('maps the platform report and its changes', () async {
      final plugin = _MockConnectivity();
      final changes = StreamController<List<ConnectivityResult>>();
      when(plugin.checkConnectivity)
          .thenAnswer((_) async => [ConnectivityResult.none]);
      when(() => plugin.onConnectivityChanged)
          .thenAnswer((_) => changes.stream);
      final service = PluginConnectivityService(plugin);

      expect(await service.isOnline(), isFalse);
      final seen = <bool>[];
      final sub = service.changes.listen(seen.add);
      changes
        ..add([ConnectivityResult.wifi])
        ..add([ConnectivityResult.none]);
      await _settle();
      expect(seen, [true, false]);
      await sub.cancel();
      await changes.close();
    });

    test('platform errors count as online', () async {
      final plugin = _MockConnectivity();
      final changes = StreamController<List<ConnectivityResult>>();
      when(plugin.checkConnectivity).thenThrow(Exception('no plugin'));
      when(() => plugin.onConnectivityChanged)
          .thenAnswer((_) => changes.stream);
      final service = PluginConnectivityService(plugin);

      expect(await service.isOnline(), isTrue);
      final seen = <bool>[];
      final sub = service.changes.listen(seen.add);
      changes.addError(Exception('broken'));
      await _settle();
      expect(seen, [true]);
      await sub.cancel();
      await changes.close();
    });
  });

  group('onlineProvider', () {
    test('starts online, then follows the check and the changes', () async {
      final service = FakeConnectivityService(startOnline: false);
      final container = ProviderContainer(
        overrides: [connectivityServiceProvider.overrideWithValue(service)],
      );
      addTearDown(container.dispose);
      final seen = <bool>[];
      container.listen<bool>(
        onlineProvider,
        (_, next) => seen.add(next),
        fireImmediately: true,
      );
      await _settle();
      expect(container.read(onlineProvider), isFalse);

      service.online = true;
      await _settle();
      service.online = false;
      await _settle();
      expect(seen, [true, false, true, false]);
    });

    test('a change before the initial check wins over its answer', () async {
      final service = _SlowService();
      addTearDown(service.dispose);
      final container = ProviderContainer(
        overrides: [connectivityServiceProvider.overrideWithValue(service)],
      );
      addTearDown(container.dispose);
      container.listen<bool>(onlineProvider, (_, _) {});

      service.controller.add(false);
      await _settle();
      service.release.complete(true);
      await _settle();
      expect(container.read(onlineProvider), isFalse);
    });

    test('desktop and test builds never report offline', () async {
      const service = AlwaysOnlineConnectivityService();
      expect(await service.isOnline(), isTrue);
      expect(await service.changes.isEmpty, isTrue);
      final container = ProviderContainer();
      addTearDown(container.dispose);
      expect(
        container.read(connectivityServiceProvider),
        isA<AlwaysOnlineConnectivityService>(),
      );
    });
  });
}
