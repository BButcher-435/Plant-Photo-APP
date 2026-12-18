import 'dart:io';

import 'package:circuif/core/media/gallery_picker.dart';
import 'package:circuif/core/media/temporary_files.dart';
import 'package:circuif/features/upload/upload_providers.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../features/upload/capture_test_helpers.dart';

/// A directory that stands in for the platform cache directory. It lies in
/// the project's tool folder, not under `Directory.systemTemp`, like
/// Android's `Context.getCacheDir()` (Dart's temp folder is the code cache
/// there).
Directory _appCache() {
  final dir = Directory(
    '${Directory.current.path}/.dart_tool/circuif_test_cache_'
    '${DateTime.now().microsecondsSinceEpoch}',
  )..createSync(recursive: true);
  addTearDown(() {
    if (dir.existsSync()) {
      dir.deleteSync(recursive: true);
    }
  });
  return dir;
}

File _write(Directory dir, String name) =>
    File('${dir.path}/$name')..writeAsBytesSync(const [0xFF, 0xD8, 0xFF]);

/// Hands out a copy in [dir], like image_picker on Android.
final class _CacheGalleryPicker implements GalleryPicker {
  _CacheGalleryPicker(this.dir);

  final Directory dir;
  final List<File> handedOut = [];

  @override
  Future<File?> pick() async {
    final source = File('assets/fixtures/upload/with_gps.jpg');
    final copy = File('${dir.path}/picked_${handedOut.length}.jpg')
      ..writeAsBytesSync(source.readAsBytesSync());
    handedOut.add(copy);
    return copy;
  }
}

Future<void> _gone(File file) async {
  for (var i = 0; i < 100 && file.existsSync(); i++) {
    await Future<void>.delayed(const Duration(milliseconds: 10));
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test(
    'files under an app temporary root are deleted, others are kept',
    () async {
      final cache = _appCache();
      final outside = _appCache();
      final cleaner = TemporaryFiles(roots: () async => [cache.path]);
      final owned = _write(cache, 'camera.jpg');
      final nested = File('${cache.path}/picker/uuid/photo.jpg')
        ..createSync(recursive: true);
      final foreign = _write(outside, 'original.jpg');
      final outsideName = outside.path.split('/').last;
      final sneaky = File('${cache.path}/../$outsideName/original.jpg');

      expect(await cleaner.owns(owned), isTrue);
      expect(await cleaner.owns(foreign), isFalse);
      expect(await cleaner.owns(sneaky), isFalse);

      await cleaner.delete([owned, nested, foreign, sneaky, null, owned]);

      expect(owned.existsSync(), isFalse);
      expect(nested.existsSync(), isFalse);
      expect(foreign.existsSync(), isTrue);
    },
  );

  test('a root prefix does not match a sibling folder', () async {
    final cache = _appCache();
    final sibling = Directory('${cache.path}-other')..createSync();
    addTearDown(() => sibling.deleteSync(recursive: true));
    final cleaner = TemporaryFiles(roots: () async => [cache.path]);
    final file = _write(sibling, 'photo.jpg');
    await cleaner.delete([file]);
    expect(file.existsSync(), isTrue);
  });

  test('the platform roots include Dart\'s temporary folder', () async {
    final roots = await TemporaryFiles.platformTemporaryRoots();
    expect(roots, contains(Directory.systemTemp.path));
  });

  test('P5: a gallery copy in the platform cache folder is deleted on '
      'discard and after a submit', () async {
    final cache = _appCache();
    final picker = _CacheGalleryPicker(cache);
    final h = await CaptureHarness.create(
      gallery: picker,
      temporaryFiles: TemporaryFiles(roots: () async => [cache.path]),
    );
    addTearDown(h.container.dispose);
    final controller = h.container.read(captureControllerProvider.notifier);

    await controller.pickFromGallery();
    final discarded = picker.handedOut.single;
    expect(discarded.existsSync(), isTrue);
    controller.discard();
    await _gone(discarded);
    expect(discarded.existsSync(), isFalse);

    await controller.pickFromGallery();
    final submitted = picker.handedOut.last;
    expect(await controller.submit(), isNotNull);
    await _gone(submitted);
    expect(submitted.existsSync(), isFalse);
    expect(cache.listSync(recursive: true), isEmpty);
  });
}
