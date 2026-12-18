/// The presigned upload flow (API_NOTES.md section 8, Phase 4 notes 3).
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/core_operations.dart';
import 'package:circuif/core/media/image_reencoder.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/upload.dart';
import 'package:dio/dio.dart';

/// Upload progress: bytes sent of total.
typedef UploadProgress = void Function(int sent, int total);

/// Uploads photos for observations, posts, messages and avatars.
///
/// Use [upload] for the whole flow; it returns the `media_id` to pass to
/// `POST /observations` (`media_id`), `POST /posts` (`media_ids`),
/// `POST /messages/...` (`media_id`) or `PUT /account/avatar`. A media id is
/// single-use: after 409 `media_already_used` upload again.
abstract interface class MediaUploader {
  /// Step 2: `POST /media/uploads`.
  Future<UploadResponse> requestUpload(UploadRequest request);

  /// Step 3: the multipart POST to storage (no `Authorization`). Non-2xx
  /// answers throw [StorageUploadException].
  Future<void> sendToStorage(
    PresignedForm form,
    UploadFile file, {
    UploadProgress? onProgress,
    CancelToken? cancelToken,
  });

  /// Steps 2 and 3. A storage 403 (expired form or signature) gets one new
  /// intent; transient storage failures are resent while the form is valid.
  Future<String> upload(
    UploadFile file,
    UploadPurpose purpose, {
    UploadProgress? onProgress,
    CancelToken? cancelToken,
  });
}

/// Shared implementation of [MediaUploader.upload].
abstract base class MediaUploaderBase implements MediaUploader {
  /// Creates the base; [now] gives the current UTC time.
  MediaUploaderBase(this._now);

  final DateTime Function() _now;

  @override
  Future<String> upload(
    UploadFile file,
    UploadPurpose purpose, {
    UploadProgress? onProgress,
    CancelToken? cancelToken,
  }) async {
    final request = UploadRequest(
      purpose: purpose,
      contentType: file.contentType,
      byteSize: file.byteSize,
    );
    var intent = await requestUpload(request);
    var newIntentUsed = false;
    var resends = 0;
    while (true) {
      try {
        await sendToStorage(
          intent.upload,
          file,
          onProgress: onProgress,
          cancelToken: cancelToken,
        );
        return intent.mediaId;
      } on StorageUploadException catch (e) {
        if (e.status == 403 && !newIntentUsed) {
          newIntentUsed = true;
          intent = await requestUpload(request);
          continue;
        }
        if (e.status >= 500 && resends < 2 && _formStillValid(intent)) {
          resends++;
          continue;
        }
        rethrow;
      } on ApiException catch (e) {
        final transient = e is NetworkException || e is ApiTimeoutException;
        if (transient && resends < 2 && _formStillValid(intent)) {
          resends++;
          continue;
        }
        rethrow;
      }
    }
  }

  bool _formStillValid(UploadResponse intent) =>
      intent.upload.expiresAt.isAfter(_now().add(const Duration(seconds: 10)));
}

/// [MediaUploader] over the API and a separate storage client.
final class HttpMediaUploader extends MediaUploaderBase {
  /// Creates the uploader. [storageDio] must have no base URL, no
  /// interceptors and no `Authorization` header; [createStorageDio] builds
  /// one with the storage timeouts.
  HttpMediaUploader(this._api, {Dio? storageDio, DateTime Function()? now})
    : _storage = storageDio ?? createStorageDio(),
      super(now ?? () => DateTime.now().toUtc());

  final ApiClient _api;
  final Dio _storage;

  /// A dio client for presigned storage POSTs: connect 10 s, send 120 s,
  /// receive 30 s; no base URL, no interceptors, no auth.
  static Dio createStorageDio() => Dio(
    BaseOptions(
      connectTimeout: const Duration(seconds: 10),
      sendTimeout: const Duration(seconds: 120),
      receiveTimeout: const Duration(seconds: 30),
    ),
  );

  @override
  Future<UploadResponse> requestUpload(UploadRequest request) async =>
      UploadResponse.fromJson(
        await _api.sendJson(CoreOperations.mediaUpload, body: request.toJson()),
      );

  @override
  Future<void> sendToStorage(
    PresignedForm form,
    UploadFile file, {
    UploadProgress? onProgress,
    CancelToken? cancelToken,
  }) async {
    final data = FormData()
      ..fields.addAll(form.fields.entries)
      ..files.add(
        MapEntry(
          'file',
          await MultipartFile.fromFile(
            file.file.path,
            filename: _filenameFor(file.contentType),
            contentType: DioMediaType.parse(file.contentType),
          ),
        ),
      );
    final Response<Object?> response;
    try {
      response = await _storage.post<Object?>(
        form.url,
        data: data,
        cancelToken: cancelToken,
        onSendProgress: onProgress,
        options: Options(
          responseType: ResponseType.plain,
          validateStatus: (_) => true,
        ),
      );
    } on DioException catch (e) {
      throw mapDioException(e);
    }
    final status = response.statusCode ?? 0;
    if (status < 200 || status >= 300) {
      throw StorageUploadException(status);
    }
  }

  static String _filenameFor(String contentType) => switch (contentType) {
    'image/png' => 'upload.png',
    'image/webp' => 'upload.webp',
    'image/heic' => 'upload.heic',
    _ => 'upload.jpg',
  };
}
