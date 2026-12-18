/// The raw position of a photo or the device.
library;

/// A raw GPS fix. PRIVATE DATA: it exists only in `lib/core/location/`,
/// `lib/core/media/` and `lib/features/upload/`, lives only in memory, is
/// sent only in `POST /observations` and is never logged, shown as numbers,
/// cached or written to disk.
final class RawGpsFix {
  /// Creates a fix.
  const RawGpsFix({
    required this.latitude,
    required this.longitude,
    this.altitudeM,
    this.accuracyM,
  });

  /// WGS84 latitude in degrees.
  final double latitude;

  /// WGS84 longitude in degrees.
  final double longitude;

  /// Measured GPS altitude in metres.
  final double? altitudeM;

  /// Horizontal uncertainty in metres.
  final double? accuracyM;

  /// Whether the values are finite and in range.
  bool get isValid =>
      latitude.isFinite &&
      longitude.isFinite &&
      latitude >= -90 &&
      latitude <= 90 &&
      longitude >= -180 &&
      longitude <= 180 &&
      !(latitude == 0 && longitude == 0);

  @override
  String toString() => 'RawGpsFix(redacted)';
}
