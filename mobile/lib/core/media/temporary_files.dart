/// Clean-up of the app's own temporary photo copies (TASK.md P5).
library;

import 'dart:io';

import 'package:path_provider/path_provider.dart';

/// Deletes temporary photo files the app owns: camera captures, the copies
/// the gallery picker makes and re-encoded upload copies. Gallery copies keep
/// their EXIF block (GPS included), so they are removed as soon as a flow is
/// done with them.
///
/// A file is deleted only when it lies under one of the app's temporary
/// roots: Dart's `Directory.systemTemp` (re-encoded copies, fake-mode
/// fixtures) and the platform cache directory (on Android the camera and
/// image_picker plugins write to `Context.getCacheDir()`, which is not
/// `Directory.systemTemp` there). A path outside them, for example an
/// original that a desktop file dialog returned, is never touched.
final class TemporaryFiles {
  /// Creates the cleaner; [roots] replaces the platform roots (tests).
  TemporaryFiles({Future<List<String>> Function()? roots})
    : _loadRoots = roots ?? platformTemporaryRoots;

  final Future<List<String>> Function() _loadRoots;
  Future<List<String>>? _roots;

  /// Dart's temporary directory and the platform cache directory.
  static Future<List<String>> platformTemporaryRoots() async {
    final roots = [Directory.systemTemp.path];
    try {
      roots.add((await getTemporaryDirectory()).path);
    } on Exception {
      // No platform cache directory here (tests, desktop without the
      // plugin): only Dart's temporary directory counts.
      return roots;
    }
    return roots;
  }

  /// Whether [file] lies under one of the temporary roots.
  Future<bool> owns(File file) async {
    final roots = await (_roots ??= _loadRoots());
    final path = file.path;
    if (path.contains('${Platform.pathSeparator}..')) {
      return false;
    }
    for (final root in roots) {
      final prefix = root.endsWith(Platform.pathSeparator)
          ? root
          : '$root${Platform.pathSeparator}';
      if (path.startsWith(prefix)) {
        return true;
      }
    }
    return false;
  }

  /// Deletes every file of [files] the app owns; missing files and file
  /// system errors are skipped (the platform clears its cache eventually).
  Future<void> delete(Iterable<File?> files) async {
    final paths = <String>{};
    for (final file in files) {
      if (file == null || !paths.add(file.path) || !await owns(file)) {
        continue;
      }
      try {
        if (file.existsSync()) {
          await file.delete();
        }
      } on FileSystemException {
        continue;
      }
    }
  }
}
