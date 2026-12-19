/// Prepares photos for the upload form (API_NOTES.md 8.1 step 1).
library;

import 'dart:io';
import 'dart:isolate';

import 'package:image/image.dart' as img;

/// A file ready for `POST /media/uploads`.
final class UploadFile {
  /// Creates an upload file.
  const UploadFile({
    required this.file,
    required this.contentType,
    required this.byteSize,
  });

  /// The bytes to send (never log its path).
  final File file;

  /// One of `image/jpeg`, `image/png`, `image/webp`, `image/heic`.
  final String contentType;

  /// Exact size of [file] in bytes.
  final int byteSize;
}

/// Re-encodes photos to JPEG.
abstract interface class ImageReencoder {
  /// Writes a JPEG copy of [source] with the longest edge at most
  /// [maxEdge] into the temporary directory.
  Future<File> toJpeg(File source, {int maxEdge = 4096, int quality = 85});

  /// Returns [source] unchanged when the API accepts it, otherwise a JPEG
  /// copy (unsupported type or larger than 15 MiB).
  Future<UploadFile> prepare(File source);
}

/// [ImageReencoder] on the `image` package, in a background isolate.
final class PackageImageReencoder implements ImageReencoder {
  /// Creates the encoder.
  const PackageImageReencoder();

  /// Largest file the API accepts.
  static const int maxBytes = 15728640;

  @override
  Future<File> toJpeg(
    File source, {
    int maxEdge = 4096,
    int quality = 85,
  }) async {
    final path = source.path;
    final target =
        '${Directory.systemTemp.path}/circuif_upload_${DateTime.now().microsecondsSinceEpoch}.jpg';
    await Isolate.run(() async {
      final decoded = img.decodeImage(await File(path).readAsBytes());
      if (decoded == null) {
        throw const FormatException('unsupported image');
      }
      var image = decoded;
      final longest = image.width > image.height ? image.width : image.height;
      if (longest > maxEdge) {
        image = image.width >= image.height
            ? img.copyResize(image, width: maxEdge)
            : img.copyResize(image, height: maxEdge);
      }
      await File(target).writeAsBytes(img.encodeJpg(image, quality: quality));
    });
    return File(target);
  }

  @override
  Future<UploadFile> prepare(File source) async {
    final head = await _head(source);
    final type = sniffContentType(head);
    final size = await source.length();
    if (type != null && size <= maxBytes && size > 0) {
      return UploadFile(file: source, contentType: type, byteSize: size);
    }
    final jpeg = await toJpeg(source);
    return UploadFile(
      file: jpeg,
      contentType: 'image/jpeg',
      byteSize: await jpeg.length(),
    );
  }

  static Future<List<int>> _head(File file) async {
    final raf = await file.open();
    try {
      return await raf.read(16);
    } finally {
      await raf.close();
    }
  }
}

/// Detects an upload content type from the first bytes, or `null` when the
/// API does not accept the format.
String? sniffContentType(List<int> head) {
  bool at(int offset, List<int> bytes) {
    if (head.length < offset + bytes.length) {
      return false;
    }
    for (var i = 0; i < bytes.length; i++) {
      if (head[offset + i] != bytes[i]) {
        return false;
      }
    }
    return true;
  }

  if (at(0, const [0xFF, 0xD8, 0xFF])) {
    return 'image/jpeg';
  }
  if (at(0, const [0x89, 0x50, 0x4E, 0x47])) {
    return 'image/png';
  }
  if (at(0, 'RIFF'.codeUnits) && at(8, 'WEBP'.codeUnits)) {
    return 'image/webp';
  }
  if (at(4, 'ftyp'.codeUnits) &&
      (at(8, 'heic'.codeUnits) ||
          at(8, 'heix'.codeUnits) ||
          at(8, 'mif1'.codeUnits) ||
          at(8, 'msf1'.codeUnits) ||
          at(8, 'heif'.codeUnits))) {
    return 'image/heic';
  }
  return null;
}
