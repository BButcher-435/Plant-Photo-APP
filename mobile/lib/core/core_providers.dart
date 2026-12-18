/// Providers of the core services.
///
/// Fake or real implementations are chosen with `if (Env.useFakeApi)` on the
/// const define so fake code is tree-shaken from real builds. Tests override
/// these providers (see `coreFakeOverrides` in
/// `lib/fake_api/fake_overrides.dart`).
library;

import 'dart:io';

import 'package:circuif/app/env.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/token_store.dart';
import 'package:circuif/core/media/camera_capture.dart';
import 'package:circuif/core/media/exif_reader.dart';
import 'package:circuif/core/media/gallery_picker.dart';
import 'package:circuif/core/media/image_reencoder.dart';
import 'package:circuif/core/media/media_uploader.dart';
import 'package:circuif/core/media/temporary_files.dart';
import 'package:circuif/core/time/clock.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/repositories/fake_media_uploader.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The wall and monotonic clock.
final clockProvider = Provider<Clock>((ref) => SystemClock());

/// The fake world (fake mode only). The app uses 250 ms latency plus
/// jitter; tests override it with a zero-latency backend on a `FakeClock`.
final fakeBackendProvider = Provider<FakeBackend>(
  (ref) => FakeBackend(
    clock: ref.watch(clockProvider),
    latency: const Duration(milliseconds: 250),
  ),
);

/// Refresh token storage: secure storage on Android and iOS, memory in
/// fake mode and on desktop test builds.
final tokenStoreProvider = Provider<TokenStore>((ref) {
  if (Env.useFakeApi) {
    return InMemoryTokenStore();
  }
  return (Platform.isAndroid || Platform.isIOS)
      ? SecureTokenStore()
      : InMemoryTokenStore();
});

/// The API client for `Env.apiBaseUrl`.
final apiClientProvider = Provider<ApiClient>(
  (ref) => ApiClient(
    baseUrl: Env.apiBaseUrl,
    gate: () => ref.read(accessTokenGateProvider),
  ),
);

/// Photo uploads (presigned form flow).
final mediaUploaderProvider = Provider<MediaUploader>((ref) {
  if (Env.useFakeApi) {
    return FakeMediaUploader(
      ref.watch(fakeBackendProvider),
      ref.read(accessTokenGateProvider),
      keepFiles: Env.useDeviceMedia,
    );
  }
  return HttpMediaUploader(ref.watch(apiClientProvider));
});

/// Gallery access: the device's own whenever [Env.useDeviceMedia].
final galleryPickerProvider = Provider<GalleryPicker>((ref) {
  if (!Env.useDeviceMedia) {
    return FakeGalleryPicker();
  }
  return ImagePickerGallery();
});

/// A new camera session per use (dispose it when done): the device camera
/// whenever [Env.useDeviceMedia].
final cameraCaptureProvider = Provider.autoDispose<CameraCapture>((ref) {
  if (!Env.useDeviceMedia) {
    return FakeCameraCapture();
  }
  return DeviceCameraCapture();
});

/// EXIF reading.
final exifReaderProvider = Provider<ExifReader>(
  (ref) => const PackageExifReader(),
);

/// JPEG re-encoding and upload preparation.
final imageReencoderProvider = Provider<ImageReencoder>(
  (ref) => const PackageImageReencoder(),
);

/// Clean-up of temporary photo copies (camera, gallery, re-encoded).
final temporaryFilesProvider = Provider<TemporaryFiles>(
  (ref) => TemporaryFiles(),
);
