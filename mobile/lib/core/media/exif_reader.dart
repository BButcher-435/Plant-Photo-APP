/// Reads the capture metadata of a photo.
library;

import 'dart:io';

import 'package:circuif/core/location/raw_gps_fix.dart';
import 'package:exif/exif.dart';

/// The metadata the upload flow uses.
final class PhotoMetadata {
  /// Creates metadata.
  const PhotoMetadata({this.gps, this.takenAt, this.hasOffset = false});

  /// EXIF GPS position (private data, see [RawGpsFix]).
  final RawGpsFix? gps;

  /// `DateTimeOriginal`, in UTC when an offset was present, otherwise the
  /// wall-clock value interpreted in the device time zone.
  final DateTime? takenAt;

  /// Whether `OffsetTimeOriginal` was present.
  final bool hasOffset;

  /// No metadata.
  static const PhotoMetadata empty = PhotoMetadata();
}

/// Extracts [PhotoMetadata] from image files.
abstract interface class ExifReader {
  /// Reads [file]; unreadable or missing EXIF gives [PhotoMetadata.empty].
  Future<PhotoMetadata> read(File file);
}

/// [ExifReader] on the `exif` package (used in the app and in tests).
final class PackageExifReader implements ExifReader {
  /// Creates the reader.
  const PackageExifReader();

  @override
  Future<PhotoMetadata> read(File file) async {
    final Map<String, IfdTag> tags;
    try {
      tags = await readExifFromBytes(await file.readAsBytes());
    } on FormatException {
      return PhotoMetadata.empty;
    } on FileSystemException {
      return PhotoMetadata.empty;
    }
    return parseTags(tags);
  }

  /// Parses decoded EXIF tags (separate for tests).
  static PhotoMetadata parseTags(Map<String, IfdTag> tags) {
    final lat = _degrees(tags['GPS GPSLatitude']);
    final lng = _degrees(tags['GPS GPSLongitude']);
    RawGpsFix? gps;
    if (lat != null && lng != null) {
      final latSign = tags['GPS GPSLatitudeRef']?.printable.trim() == 'S'
          ? -1
          : 1;
      final lngSign = tags['GPS GPSLongitudeRef']?.printable.trim() == 'W'
          ? -1
          : 1;
      final altitude = _ratio(tags['GPS GPSAltitude']);
      final altitudeBelow =
          tags['GPS GPSAltitudeRef']?.values.length == 1 &&
          tags['GPS GPSAltitudeRef']!.values.firstAsInt() == 1;
      final fix = RawGpsFix(
        latitude: lat * latSign,
        longitude: lng * lngSign,
        altitudeM: altitude == null
            ? null
            : (altitudeBelow ? -altitude : altitude),
        accuracyM: _ratio(tags['GPS GPSHPositioningError']),
      );
      gps = fix.isValid ? fix : null;
    }
    final original = tags['EXIF DateTimeOriginal']?.printable.trim();
    final offset = tags['EXIF OffsetTimeOriginal']?.printable.trim();
    DateTime? takenAt;
    var hasOffset = false;
    final match = RegExp(r'^(\d{4}):(\d{2}):(\d{2}) (\d{2}):(\d{2}):(\d{2})$')
        .firstMatch(original ?? '');
    if (match != null) {
      final iso =
          '${match[1]}-${match[2]}-${match[3]}T${match[4]}:${match[5]}:${match[6]}';
      if (offset != null && RegExp(r'^[+-]\d{2}:\d{2}$').hasMatch(offset)) {
        takenAt = DateTime.tryParse('$iso$offset')?.toUtc();
        hasOffset = takenAt != null;
      }
      takenAt ??= DateTime.tryParse(iso)?.toUtc();
    }
    return PhotoMetadata(gps: gps, takenAt: takenAt, hasOffset: hasOffset);
  }

  static double? _ratio(IfdTag? tag) {
    final values = tag?.values.toList();
    if (values == null || values.isEmpty) {
      return null;
    }
    return _num(values.first);
  }

  static double? _degrees(IfdTag? tag) {
    final values = tag?.values.toList();
    if (values == null || values.length < 3) {
      return null;
    }
    final d = _num(values[0]);
    final m = _num(values[1]);
    final s = _num(values[2]);
    if (d == null || m == null || s == null) {
      return null;
    }
    return d + m / 60 + s / 3600;
  }

  static double? _num(Object? value) => switch (value) {
    final Ratio r when r.denominator != 0 => r.numerator / r.denominator,
    final num n => n.toDouble(),
    _ => null,
  };
}
