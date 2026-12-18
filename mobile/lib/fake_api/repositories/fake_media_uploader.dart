/// Fake [MediaUploader] on [FakeBackend].
library;

import 'dart:io';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/core_operations.dart';
import 'package:circuif/core/media/image_reencoder.dart';
import 'package:circuif/core/media/media_uploader.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/upload.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fixtures/world_seed.dart';
import 'package:dio/dio.dart';

/// Uploads into the fake world. Nothing leaves the device. With [keepFiles]
/// (fake mode on a phone, where the camera and the gallery are real) the
/// uploaded photo is copied into the app's own fake storage folder and
/// published as a `file://` URL, so the user sees their own photo; otherwise
/// (desktop, tests) it is published as a bundled fixture image.
final class FakeMediaUploader extends MediaUploaderBase {
  /// Creates the uploader.
  FakeMediaUploader(this._backend, this._gate, {this.keepFiles = false})
    : super(_backend.clock.now);

  final FakeBackend _backend;
  final AccessTokenGate _gate;
  int _counter = 0;

  /// Whether uploaded photos are kept and shown (see the class comment).
  final bool keepFiles;

  /// Name of the fake storage folder inside the app's temporary directory.
  static const String storageFolderName = 'circuif_fake_storage';

  /// The fake world starts afresh with every app start, so the photos kept
  /// by an earlier run are removed once per process.
  static bool _storageReset = false;

  /// Copies [file] into the fake storage folder as [mediaId] and returns its
  /// `file://` URL.
  static Future<String> keepUpload(String mediaId, UploadFile file) async {
    final folder = Directory('${Directory.systemTemp.path}/$storageFolderName');
    if (!_storageReset) {
      _storageReset = true;
      if (folder.existsSync()) {
        await folder.delete(recursive: true);
      }
    }
    await folder.create(recursive: true);
    final extension = switch (file.contentType) {
      'image/png' => 'png',
      'image/webp' => 'webp',
      'image/heic' => 'heic',
      _ => 'jpg',
    };
    final kept = await file.file.copy('${folder.path}/$mediaId.$extension');
    return Uri.file(kept.path).toString();
  }

  /// Storage URL of fake forms.
  static const String storageUrl = 'fake://storage/circuif-originals';

  @override
  Future<UploadResponse> requestUpload(UploadRequest request) =>
      _gate.authorized((token) async {
        await _backend.call(CoreOperations.mediaUpload.id);
        final user = _backend.userForToken(token);
        final media = _backend.createUpload(
          user,
          request.purpose,
          request.contentType,
          request.byteSize,
        );
        return UploadResponse.fromJson({
          'media_id': media.id,
          'upload': {
            'url': storageUrl,
            'fields': {'key': media.id, 'Content-Type': request.contentType},
            'expires_at': utcIso(media.expiresAt),
          },
          'max_bytes': request.byteSize,
        });
      });

  @override
  Future<void> sendToStorage(
    PresignedForm form,
    UploadFile file, {
    UploadProgress? onProgress,
    CancelToken? cancelToken,
  }) async {
    await _backend.call('storage.post');
    final mediaId = form.fields['key'] ?? '';
    final purpose = _backend.media[mediaId]?.purpose;
    _counter++;
    final keptUrl = keepFiles && _backend.media.containsKey(mediaId)
        ? await keepUpload(mediaId, file)
        : null;
    _backend.completeUpload(
      mediaId,
      displayUrl:
          keptUrl ??
          switch (purpose) {
            UploadPurpose.avatar => fixtureImageUrl(
              'avatar_${(_counter % 3) + 1}',
            ),
            UploadPurpose.post || UploadPurpose.message => fixtureImageUrl(
              'post_${(_counter % 6) + 1}',
            ),
            UploadPurpose.observation || null => null,
          },
    );
    onProgress?.call(file.byteSize, file.byteSize);
  }
}
