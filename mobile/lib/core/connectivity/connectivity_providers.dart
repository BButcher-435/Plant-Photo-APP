/// Providers of the network state.
library;

import 'dart:async';
import 'dart:io';

import 'package:circuif/core/connectivity/connectivity_service.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The platform report on Android and iOS (also in fake mode: the network
/// state is a fact of the device); always online elsewhere (desktop test
/// builds). Tests override it with a [FakeConnectivityService].
final connectivityServiceProvider = Provider<ConnectivityService>((ref) {
  if (Platform.isAndroid || Platform.isIOS) {
    return PluginConnectivityService();
  }
  return const AlwaysOnlineConnectivityService();
});

/// Whether the device is online. Starts as online until the first report;
/// listen to it for the offline-to-online transition (visible lists refresh
/// then).
final onlineProvider = NotifierProvider<OnlineController, bool>(
  OnlineController.new,
);

/// Follows [ConnectivityService.changes] after one initial check.
class OnlineController extends Notifier<bool> {
  @override
  bool build() {
    final service = ref.watch(connectivityServiceProvider);
    var changed = false;
    final subscription = service.changes.listen((online) {
      changed = true;
      state = online;
    });
    ref.onDispose(subscription.cancel);
    unawaited(
      service.isOnline().then((online) {
        if (ref.mounted && !changed) {
          state = online;
        }
      }),
    );
    return true;
  }
}
