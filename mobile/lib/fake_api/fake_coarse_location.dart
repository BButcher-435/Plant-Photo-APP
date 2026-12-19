/// Fake-mode [CoarseLocationService] with a fixture position.
library;

import 'package:circuif/core/h3/h3_service.dart';
import 'package:circuif/core/location/coarse_location.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/location/near_cell.dart';

/// Fake-mode and test [CoarseLocationService]: a fixed position (default
/// Spil Dağı, 38.6191, 27.4289, the point of SCREENS.md S05-6) converted
/// with the given [H3Service], or [failure] when set.
final class FakeCoarseLocationService implements CoarseLocationService {
  /// Creates the service.
  FakeCoarseLocationService(
    this._h3, {
    this.failure,
    this.permissionPromptPending = false,
    this._latitude = 38.6191,
    this._longitude = 27.4289,
  });

  final H3Service _h3;
  final double _latitude;
  final double _longitude;

  /// When set, [currentNearCell] fails with this reason.
  LocationFailure? failure;

  /// Whether the permission has not been asked yet; the next
  /// [currentNearCell] "shows the prompt" and clears it.
  bool permissionPromptPending;

  /// Number of [currentNearCell] calls (tests).
  int calls = 0;

  @override
  Future<bool> needsPermissionPrompt() async => permissionPromptPending;

  @override
  Future<NearCellResult> currentNearCell() async {
    calls++;
    permissionPromptPending = false;
    final reason = failure;
    if (reason != null) {
      return NearCellFailed(reason);
    }
    final cell = NearCell.forPoint(_latitude, _longitude, _h3);
    return cell == null
        ? const NearCellFailed(LocationFailure.unavailable)
        : NearCellFound(cell);
  }
}
