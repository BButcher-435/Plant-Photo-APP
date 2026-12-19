/// Upload intent DTOs (`POST /media/uploads`).
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/json_read.dart';

/// `UploadRequest` body.
final class UploadRequest {
  /// Creates the body.
  const UploadRequest({
    required this.purpose,
    required this.contentType,
    required this.byteSize,
  });

  /// `purpose`.
  final UploadPurpose purpose;

  /// `content_type` (`image/jpeg`, `image/png`, `image/webp`, `image/heic`).
  final String contentType;

  /// `byte_size`: exact size of the file that will be sent.
  final int byteSize;

  /// The request body.
  Map<String, Object?> toJson() => {
    'purpose': purpose.wire,
    'content_type': contentType,
    'byte_size': byteSize,
  };
}

/// `PresignedForm`: the storage form to POST the file to. Never log [url]
/// or [fields].
final class PresignedForm {
  /// Creates a form.
  const PresignedForm({
    required this.url,
    required this.fields,
    required this.expiresAt,
  });

  /// Parses a `PresignedForm` document.
  factory PresignedForm.fromJson(Map<String, Object?> json) => PresignedForm(
    url: json.str('url'),
    fields: json.obj('fields').map((k, v) => MapEntry(k, '$v')),
    expiresAt: json.time('expires_at'),
  );

  /// `url`.
  final String url;

  /// `fields`: every entry is sent unchanged, before the file.
  final Map<String, String> fields;

  /// `expires_at`.
  final DateTime expiresAt;
}

/// `UploadResponse`.
final class UploadResponse {
  /// Creates a response.
  const UploadResponse({
    required this.mediaId,
    required this.upload,
    required this.maxBytes,
  });

  /// Parses an `UploadResponse` document.
  factory UploadResponse.fromJson(Map<String, Object?> json) => UploadResponse(
    mediaId: json.str('media_id'),
    upload: PresignedForm.fromJson(json.obj('upload')),
    maxBytes: json.integer('max_bytes'),
  );

  /// `media_id`.
  final String mediaId;

  /// `upload`.
  final PresignedForm upload;

  /// `max_bytes`.
  final int maxBytes;
}
