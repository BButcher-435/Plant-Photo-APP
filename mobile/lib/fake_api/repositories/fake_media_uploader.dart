/// Fake [MediaUploader] on [FakeBackend].
library;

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

/// Uploads into the fake world. Nothing leaves the device: the "stored"
/// file is published as a bundled fixture image.
final class FakeMediaUploader extends MediaUploaderBase {
  /// Creates the uploader.
  FakeMediaUploader(this._backend, this._gate) : super(_backend.clock.now);

  final FakeBackend _backend;
  final AccessTokenGate _gate;
  int _counter = 0;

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
    _backend.completeUpload(
      mediaId,
      displayUrl: switch (purpose) {
        UploadPurpose.avatar => fixtureImageUrl('avatar_${(_counter % 3) + 1}'),
        UploadPurpose.post ||
        UploadPurpose.message => fixtureImageUrl('post_${(_counter % 6) + 1}'),
        UploadPurpose.observation || null => null,
      },
    );
    onProgress?.call(file.byteSize, file.byteSize);
  }
}
