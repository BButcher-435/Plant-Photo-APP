/// The `near` parameter (TASK.md P1, API_NOTES.md 11).
library;

import 'package:circuif/core/h3/h3_service.dart';

/// Resolution of every `near` cell (API_NOTES.md 11.2).
const int kNearResolution = 6;

/// One H3 cell at resolution [kNearResolution]: the only form in which a
/// read request (feed, discoverable, recent) carries a position.
///
/// Its only way in is [NearCell.parse]/[NearCell.tryParse], which validate
/// the string with [H3Service.isValidCell] and [H3Service.resolutionOf].
/// Kept in memory only; never logged or written to disk. [toString] does
/// not reveal the cell.
final class NearCell {
  const NearCell._(this.value);

  /// Validates [cell]; throws [FormatException] when it is not a valid
  /// resolution-6 cell.
  factory NearCell.parse(String cell, H3Service h3) {
    final parsed = NearCell.tryParse(cell, h3);
    if (parsed == null) {
      throw const FormatException('not a resolution-6 H3 cell');
    }
    return parsed;
  }

  /// Validates [cell]; `null` when it is not a valid resolution-6 cell.
  static NearCell? tryParse(String cell, H3Service h3) {
    final normalised = cell.toLowerCase();
    if (!h3.isValidCell(normalised) ||
        h3.resolutionOf(normalised) != kNearResolution) {
      return null;
    }
    return NearCell._(normalised);
  }

  /// The cell computed directly at resolution 6 for a point (never via a
  /// finer cell and its parent). The point must not outlive the caller.
  static NearCell? forPoint(double latitude, double longitude, H3Service h3) {
    final cell = h3.latLngToCell(latitude, longitude, kNearResolution);
    return cell == null ? null : tryParse(cell, h3);
  }

  /// The lowercase hexadecimal cell sent as `near`.
  final String value;

  @override
  bool operator ==(Object other) => other is NearCell && other.value == value;

  @override
  int get hashCode => value.hashCode;

  @override
  String toString() => 'NearCell(<redacted>)';
}
