/// Picking a photo from the gallery.
library;

import 'dart:io';

import 'package:circuif/core/media/fixture_file.dart';
import 'package:image_picker/image_picker.dart';

/// Picks one photo from the device gallery.
abstract interface class GalleryPicker {
  /// The picked file, or `null` when the user cancelled.
  Future<File?> pick();
}

/// [GalleryPicker] on `image_picker`, without resizing or recompression so
/// the EXIF block stays intact.
final class ImagePickerGallery implements GalleryPicker {
  /// Creates the picker.
  ImagePickerGallery([ImagePicker? picker]) : _picker = picker ?? ImagePicker();

  final ImagePicker _picker;

  @override
  Future<File?> pick() async {
    final picked = await _picker.pickImage(source: ImageSource.gallery);
    return picked == null ? null : File(picked.path);
  }
}

/// Fake-mode [GalleryPicker]: a copy of a bundled fixture photo.
final class FakeGalleryPicker implements GalleryPicker {
  /// Creates the picker; [asset] defaults to the fixture with EXIF GPS.
  FakeGalleryPicker({this.asset = FixtureFiles.withGps});

  /// Bundled asset to return.
  String asset;

  /// When true [pick] returns `null` (user cancelled).
  bool cancel = false;

  @override
  Future<File?> pick() async =>
      cancel ? null : copyAssetToTemp(asset, 'gallery');
}
