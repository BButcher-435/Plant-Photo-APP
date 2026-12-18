/// The user's "near me" choices and the in-memory `near` cell
/// (TASK.md P2, P11; API_NOTES.md 11.3).
library;

import 'dart:async';

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/h3/h3_providers.dart';
import 'package:circuif/core/location/coarse_location.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:circuif/core/permissions/permission_rationale.dart';
import 'package:circuif/core/permissions/system_settings.dart';
import 'package:circuif/fake_api/fake_coarse_location.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// The coarse location service.
final coarseLocationServiceProvider = Provider<CoarseLocationService>((ref) {
  final h3 = ref.watch(h3ServiceProvider);
  if (Env.useFakeApi) {
    return FakeCoarseLocationService(h3);
  }
  return GeolocatorCoarseLocationService(h3);
});

/// State of [NearbyController].
final class NearbyState {
  /// Creates a state.
  const NearbyState({
    this.enabled = false,
    this.cell,
    this.computedAt,
    this.failure,
    this.busy = false,
  });

  /// Whether the user turned the feed's "Yakınımda" on (and the location
  /// was granted). Only then do the feeds and the map's nearby sheet send
  /// the cell as `near`; "Konumuma git" alone never turns it on.
  final bool enabled;

  /// The last computed cell (memory only), from "Yakınımda" or from
  /// "Konumuma git".
  final NearCell? cell;

  /// When [cell] was computed.
  final DateTime? computedAt;

  /// Why the last attempt gave no cell.
  final LocationFailure? failure;

  /// Whether a position is being read.
  final bool busy;
}

/// Holds the user's resolution-6 cell. The device is read only after a
/// user action ("Yakınımda", "Konumuma git") or, while "Yakınımda" is on,
/// for a request when the cell is older than [refreshInterval] and the
/// app is in the foreground, and on resume. A cell younger than
/// [refreshInterval] is reused. Nothing is written to disk; the cell is
/// dropped at sign-in, sign-out and opt-out.
class NearbyController extends Notifier<NearbyState> {
  /// Smallest interval between two position reads.
  static const Duration refreshInterval = Duration(minutes: 5);

  Future<NearCell?>? _pending;

  /// Bumped at every opt-out and rebuild: a read started before is
  /// dropped when it completes.
  int _generation = 0;

  /// When a background refresh last found no position; the next one waits
  /// [refreshInterval].
  DateTime? _missedAt;

  @override
  NearbyState build() {
    ref.watch(sessionGenerationProvider);
    _generation++;
    _pending = null;
    _missedAt = null;
    final lifecycle = AppLifecycleListener(onResume: _onResume);
    ref.onDispose(lifecycle.dispose);
    return const NearbyState();
  }

  DateTime get _now => ref.read(clockProvider).now();

  bool _recent(DateTime? at) =>
      at != null && _now.difference(at) < refreshInterval;

  bool get _fresh => state.cell != null && _recent(state.computedAt);

  /// The device is read only while the app is in the foreground (P2).
  static bool get _foreground {
    final lifecycle = WidgetsBinding.instance.lifecycleState;
    return lifecycle == null || lifecycle == AppLifecycleState.resumed;
  }

  void _onResume() {
    if (state.enabled && !_fresh) {
      unawaited(current());
    }
  }

  /// Turns the feed's "Yakınımda" on (the caller explained the location
  /// use first when the system prompt is pending) and returns the cell, or
  /// `null` with [NearbyState.failure] set. A cell younger than
  /// [refreshInterval] is reused without reading the device.
  Future<NearCell?> enable() async {
    final generation = _generation;
    final cell = await locate();
    if (cell == null || !ref.mounted || generation != _generation) {
      return null;
    }
    state = NearbyState(
      enabled: true,
      cell: cell,
      computedAt: state.computedAt ?? _now,
    );
    return cell;
  }

  /// The user's cell for "Konumuma git" without turning "Yakınımda" on:
  /// the held cell while younger than [refreshInterval], else one new
  /// read. `null` with [NearbyState.failure] set when none could be read.
  Future<NearCell?> locate() {
    if (_fresh) {
      return Future<NearCell?>.value(state.cell);
    }
    return _read();
  }

  /// The cell for a request while "Yakınımda" is on, else `null`. Never
  /// shows a permission prompt and never waits for the device while a
  /// cell is held: a cell older than [refreshInterval] is returned and a
  /// new one is read in the background, only in the foreground. A
  /// withdrawn permission turns "Yakınımda" off; a read that finds no
  /// position keeps it on with the previous cell and is retried after
  /// [refreshInterval].
  Future<NearCell?> current() async {
    if (!state.enabled) {
      return null;
    }
    if (_fresh || !_foreground) {
      return state.cell;
    }
    final generation = _generation;
    final prompt = await ref
        .read(coarseLocationServiceProvider)
        .needsPermissionPrompt();
    if (!ref.mounted || generation != _generation || !state.enabled) {
      return null;
    }
    if (prompt) {
      disable();
      return null;
    }
    final held = state.cell;
    if (_fresh || _recent(_missedAt)) {
      return held;
    }
    if (held == null) {
      return _read();
    }
    unawaited(_read());
    return held;
  }

  Future<NearCell?> _read() {
    final running = _pending;
    if (running != null) {
      return running;
    }
    final future = _compute(_generation);
    _pending = future;
    return future.whenComplete(() {
      if (identical(_pending, future)) {
        _pending = null;
      }
    });
  }

  Future<NearCell?> _compute(int generation) async {
    state = NearbyState(
      enabled: state.enabled,
      cell: state.cell,
      computedAt: state.computedAt,
      busy: true,
    );
    final result = await ref
        .read(coarseLocationServiceProvider)
        .currentNearCell();
    if (!ref.mounted || generation != _generation) {
      return null;
    }
    switch (result) {
      case NearCellFound(:final cell):
        _missedAt = null;
        state = NearbyState(
          enabled: state.enabled,
          cell: cell,
          computedAt: _now,
        );
        return cell;
      case NearCellFailed(:final reason)
          when reason == LocationFailure.denied ||
              reason == LocationFailure.deniedForever:
        // The permission is gone: "Yakınımda" turns off, the cell is
        // forgotten.
        _missedAt = null;
        state = NearbyState(failure: reason);
        return null;
      case NearCellFailed(reason: LocationFailure.serviceDisabled):
        // No cell is sent while the location service is off; the opt-in
        // stays for when it is back.
        state = NearbyState(
          enabled: state.enabled,
          failure: LocationFailure.serviceDisabled,
        );
        return null;
      case NearCellFailed(:final reason):
        // No fix this time (indoors, timeout): the opt-in and the previous
        // cell stay.
        _missedAt = _now;
        state = NearbyState(
          enabled: state.enabled,
          cell: state.cell,
          computedAt: state.computedAt,
          failure: reason,
        );
        return null;
    }
  }

  /// Turns "Yakınımda" off and forgets the cell.
  void disable() {
    _generation++;
    _pending = null;
    _missedAt = null;
    state = const NearbyState();
  }
}

/// The "near me" opt-in and cell.
final nearbyProvider = NotifierProvider<NearbyController, NearbyState>(
  NearbyController.new,
);

/// Turkish text for a failed coarse location read.
String nearbyFailureMessage(AppLocalizations l10n, LocationFailure failure) =>
    switch (failure) {
      LocationFailure.denied => l10n.nearbyDenied,
      LocationFailure.deniedForever => l10n.nearbyDeniedForever,
      LocationFailure.serviceDisabled => l10n.nearbyServiceDisabled,
      LocationFailure.unavailable => l10n.nearbyUnavailable,
    };

/// Which user action asks for the cell.
enum NearbyRequest {
  /// The feed's "Yakınımda" chip: turns the option on.
  feed,

  /// The map's "Konumuma git": only reads the cell.
  map,
}

/// Runs a "near me" user action: the "Neden konum?" sheet for [request]
/// first when the system prompt is still pending (P11), then the coarse
/// cell. `null` when the user declined or no cell could be read; a failure
/// is shown in a snackbar (`nearby.failure`) with the way to the system
/// settings after a permanent refusal or when the location service is
/// off. Denial never blocks anything else.
Future<NearCell?> requestNearby(
  BuildContext context,
  WidgetRef ref, {
  required NearbyRequest request,
}) async {
  final controller = ref.read(nearbyProvider.notifier);
  final service = ref.read(coarseLocationServiceProvider);
  if (await service.needsPermissionPrompt()) {
    if (!context.mounted ||
        !await showLocationRationale(
          context,
          purpose: switch (request) {
            NearbyRequest.feed => LocationPurpose.nearbyFeed,
            NearbyRequest.map => LocationPurpose.nearbyMap,
          },
        )) {
      return null;
    }
  }
  final cell = switch (request) {
    NearbyRequest.feed => await controller.enable(),
    NearbyRequest.map => await controller.locate(),
  };
  final failure = ref.read(nearbyProvider).failure;
  if (cell == null && failure != null && context.mounted) {
    _showFailure(context, ref.read(systemSettingsOpenerProvider), failure);
  }
  return cell;
}

void _showFailure(
  BuildContext context,
  SystemSettingsOpener settings,
  LocationFailure failure,
) {
  final l10n = AppLocalizations.of(context);
  final messenger = ScaffoldMessenger.maybeOf(context);
  if (messenger == null) {
    return;
  }
  Future<void> open(Future<bool> Function() page) async {
    if (!await page()) {
      messenger
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(content: Text(l10n.permissionSettingsUnavailable)),
        );
    }
  }

  final action = switch (failure) {
    LocationFailure.deniedForever => SnackBarAction(
      key: const ValueKey('nearby.failure.settings'),
      label: l10n.permissionOpenAppSettings,
      onPressed: () => unawaited(open(settings.openAppSettings)),
    ),
    LocationFailure.serviceDisabled => SnackBarAction(
      key: const ValueKey('nearby.failure.settings'),
      label: l10n.permissionOpenLocationSettings,
      onPressed: () => unawaited(open(settings.openLocationSettings)),
    ),
    LocationFailure.denied || LocationFailure.unavailable => null,
  };
  messenger
    ..hideCurrentSnackBar()
    ..showSnackBar(
      SnackBar(
        key: const ValueKey('nearby.failure'),
        content: Text(nearbyFailureMessage(l10n, failure)),
        action: action,
      ),
    );
}
