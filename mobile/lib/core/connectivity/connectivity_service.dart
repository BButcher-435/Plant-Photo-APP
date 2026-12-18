/// Whether the device has a network connection (SCREENS.md C3).
library;

import 'dart:async';

import 'package:connectivity_plus/connectivity_plus.dart';

/// Reports whether the device is connected to a network. A connection does
/// not guarantee that the server is reachable; "offline" means the system
/// reports no network at all. Errors of the platform count as online so a
/// broken report never hides content behind an offline state.
abstract interface class ConnectivityService {
  /// The current state. Never throws.
  Future<bool> isOnline();

  /// Every change of the state (duplicates may be repeated).
  Stream<bool> get changes;
}

/// Whether the platform results describe a usable network.
bool isOnlineResult(List<ConnectivityResult> results) =>
    results.any((result) => result != ConnectivityResult.none);

/// [ConnectivityService] on the `connectivity_plus` package.
final class PluginConnectivityService implements ConnectivityService {
  /// Creates the service on [connectivity] (the plugin by default).
  PluginConnectivityService([Connectivity? connectivity])
    : _connectivity = connectivity ?? Connectivity();

  final Connectivity _connectivity;

  @override
  Future<bool> isOnline() async {
    try {
      return isOnlineResult(await _connectivity.checkConnectivity());
    } on Exception {
      return true;
    }
  }

  @override
  Stream<bool> get changes => _connectivity.onConnectivityChanged
      .map(isOnlineResult)
      .transform(
        StreamTransformer<bool, bool>.fromHandlers(
          handleError: (error, stackTrace, sink) => sink.add(true),
        ),
      );
}

/// [ConnectivityService] that never reports offline (desktop test builds,
/// where the platform report is not available).
final class AlwaysOnlineConnectivityService implements ConnectivityService {
  /// Creates the service.
  const AlwaysOnlineConnectivityService();

  @override
  Future<bool> isOnline() async => true;

  @override
  Stream<bool> get changes => const Stream<bool>.empty();
}

/// [ConnectivityService] switched by hand (tests).
final class FakeConnectivityService implements ConnectivityService {
  /// Creates the service, online unless [startOnline] is `false`.
  FakeConnectivityService({bool startOnline = true}) : _online = startOnline;

  bool _online;
  final StreamController<bool> _changes = StreamController<bool>.broadcast();

  /// The current state.
  bool get online => _online;

  /// Changes the state and reports it.
  set online(bool value) {
    _online = value;
    _changes.add(value);
  }

  @override
  Future<bool> isOnline() async => _online;

  @override
  Stream<bool> get changes => _changes.stream;
}
