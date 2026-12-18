/// Coarse device location for `near` (TASK.md P2, API_NOTES.md 11.3).
library;

import 'dart:async';

import 'package:circuif/core/h3/h3_service.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:geolocator/geolocator.dart';

/// Result of [CoarseLocationService.currentNearCell].
sealed class NearCellResult {
  const NearCellResult();
}

/// The device's resolution-6 cell.
final class NearCellFound extends NearCellResult {
  /// Creates the result.
  const NearCellFound(this.cell);

  /// The cell.
  final NearCell cell;
}

/// No cell (permission refused, service off, no fix or no H3 library).
final class NearCellFailed extends NearCellResult {
  /// Creates the result.
  const NearCellFailed(this.reason);

  /// Why.
  final LocationFailure reason;
}

/// Low-accuracy position converted at once into a [NearCell]. The public
/// API has no coordinate type: the position never leaves
/// [currentNearCell], is not stored, cached or logged.
abstract interface class CoarseLocationService {
  /// Whether [currentNearCell] would show the system permission prompt
  /// (the app explains first). Never throws.
  Future<bool> needsPermissionPrompt();

  /// Asks for the permission when needed, reads one low-accuracy position
  /// and returns only its resolution-6 cell. Never throws.
  Future<NearCellResult> currentNearCell();
}

/// [CoarseLocationService] on `geolocator`: [LocationAccuracy.low] first.
///
/// A low-power fix uses network location only; devices without it (the
/// Android emulator, phones with network location off) give none, so the
/// read then takes the last known position when it is recent, and finally
/// one high-accuracy fix with the remaining time. Whatever the accuracy,
/// the position is converted to its resolution-6 cell in
/// [currentNearCell] and only the cell leaves it.
final class GeolocatorCoarseLocationService implements CoarseLocationService {
  /// Creates the service. The permission check is the one of the capture
  /// flow ([DeviceLocationService.needsPermissionPrompt]).
  const GeolocatorCoarseLocationService(
    this._h3, {
    this._permission = const GeolocatorLocationService(),
  });

  final H3Service _h3;
  final DeviceLocationService _permission;

  /// Time allowed for the low-power fix.
  static const Duration lowPowerLimit = Duration(seconds: 8);

  /// Oldest last known position that is still used.
  static const Duration lastKnownMaxAge = Duration(minutes: 10);

  /// Time allowed for the final high-accuracy fix.
  static const Duration fallbackLimit = Duration(seconds: 12);

  @override
  Future<bool> needsPermissionPrompt() => _permission.needsPermissionPrompt();

  @override
  Future<NearCellResult> currentNearCell() async {
    try {
      if (!await Geolocator.isLocationServiceEnabled()) {
        return const NearCellFailed(LocationFailure.serviceDisabled);
      }
      final permission = await ensureLocationPermission();
      if (permission == LocationPermission.denied) {
        return const NearCellFailed(LocationFailure.denied);
      }
      if (permission == LocationPermission.deniedForever) {
        return const NearCellFailed(LocationFailure.deniedForever);
      }
      Position position;
      try {
        position = await Geolocator.getCurrentPosition(
          locationSettings: const LocationSettings(
            accuracy: LocationAccuracy.low,
            timeLimit: lowPowerLimit,
          ),
        );
      } on TimeoutException {
        position = await _fallbackPosition();
      } on LocationServiceDisabledException {
        // The service is on (checked above): only network location is off.
        position = await _fallbackPosition();
      }
      final cell = NearCell.forPoint(
        position.latitude,
        position.longitude,
        _h3,
      );
      return cell == null
          ? const NearCellFailed(LocationFailure.unavailable)
          : NearCellFound(cell);
    } on TimeoutException {
      return const NearCellFailed(LocationFailure.unavailable);
    } on PermissionDeniedException {
      return const NearCellFailed(LocationFailure.denied);
    } on LocationServiceDisabledException {
      return const NearCellFailed(LocationFailure.serviceDisabled);
    } on Exception {
      return const NearCellFailed(LocationFailure.unavailable);
    }
  }

  /// The last known position when younger than [lastKnownMaxAge], else
  /// one high-accuracy fix within [fallbackLimit] (throws
  /// [TimeoutException] without one).
  Future<Position> _fallbackPosition() async {
    Position? last;
    try {
      last = await Geolocator.getLastKnownPosition();
    } on Exception {
      last = null;
    }
    if (last != null &&
        DateTime.now().difference(last.timestamp).abs() <= lastKnownMaxAge) {
      return last;
    }
    return Geolocator.getCurrentPosition(
      locationSettings: const LocationSettings(
        accuracy: LocationAccuracy.high,
        timeLimit: fallbackLimit,
      ),
    );
  }
}
