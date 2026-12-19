// Generates the fixture photos of fake mode and tests (TASK.md 6.6):
// 480 x 600 JPEGs (quality 72) with an abstract "photo-like" composition
// per category: a vertical gradient in the category placeholder colours,
// three soft light ellipses and mild seeded noise.
//
// Also writes `assets/fixtures/upload/with_gps.jpg` (EXIF GPS, original date
// and offset) and `assets/fixtures/upload/without_gps.jpg` (no EXIF).
//
// Usage: `dart run tool/gen_fixture_images.dart`. Deterministic output.

import 'dart:io';
import 'dart:math';

import 'package:circuif/fake_api/fixture_images.dart';
import 'package:image/image.dart' as img;

const int _width = 480;
const int _height = 600;
const int _quality = 72;

/// Placeholder gradient (top, bottom) per category (DESIGN_SYSTEM.md 2.9).
const Map<String, List<int>> _categoryColors = {
  'plant': [0xCDE9DA, 0x4E8C6F],
  'flower': [0xEDE9FE, 0x8B5CF6],
  'tree': [0xCDE9DA, 0x1B5E43],
  'animal': [0xFDE7C2, 0xB45309],
  'insect': [0xD6F1FC, 0x0B6B8A],
  'rock': [0xEFE6DC, 0x7C6A58],
  'mountain': [0xDFE6E2, 0x43564D],
};

const List<String> _cycle = [
  'plant',
  'flower',
  'tree',
  'animal',
  'insect',
  'rock',
  'mountain',
];

void main() {
  final imagesDir = Directory('assets/fixtures/images')
    ..createSync(recursive: true);
  final uploadDir = Directory('assets/fixtures/upload')
    ..createSync(recursive: true);

  var seed = 42;
  FixtureImages.speciesCategories.forEach((key, category) {
    _write('${imagesDir.path}/species_$key.jpg', _compose(category, seed++));
  });
  final extras = [
    ...FixtureImages.posts,
    ...FixtureImages.avatars,
    ...FixtureImages.events,
  ];
  for (var i = 0; i < extras.length; i++) {
    final category = _cycle[i % _cycle.length];
    _write('${imagesDir.path}/${extras[i]}.jpg', _compose(category, seed++));
  }

  final withGps = _compose('flower', 7)..exif = _uploadExif();
  _write('${uploadDir.path}/with_gps.jpg', withGps);
  _write('${uploadDir.path}/without_gps.jpg', _compose('tree', 8));
  stdout.writeln('gen_fixture_images: ${extras.length + 17} files written');
}

void _write(String path, img.Image image) {
  File(path).writeAsBytesSync(img.encodeJpg(image, quality: _quality));
}

/// EXIF of the GPS upload fixture: 38.5536 N, 27.4180 E as degrees,
/// minutes and seconds; `DateTimeOriginal` 2026:04:11 10:15:00 with offset
/// +03:00.
img.ExifData _uploadExif() {
  final exif = img.ExifData();
  exif.exifIfd['DateTimeOriginal'] = img.IfdValueAscii('2026:04:11 10:15:00');
  exif.exifIfd['OffsetTimeOriginal'] = img.IfdValueAscii('+03:00');
  exif.gpsIfd['GPSLatitudeRef'] = img.IfdValueAscii('N');
  exif.gpsIfd['GPSLatitude'] = img.IfdValueRational.list([
    img.Rational(38, 1),
    img.Rational(33, 1),
    img.Rational(1296, 100),
  ]);
  exif.gpsIfd['GPSLongitudeRef'] = img.IfdValueAscii('E');
  exif.gpsIfd['GPSLongitude'] = img.IfdValueRational.list([
    img.Rational(27, 1),
    img.Rational(25, 1),
    img.Rational(480, 100),
  ]);
  return exif;
}

img.Image _compose(String category, int seed) {
  final random = Random(seed);
  final colors = _categoryColors[category] ?? _categoryColors['mountain']!;
  final top = colors[0];
  final bottom = colors[1];
  final image = img.Image(width: _width, height: _height);

  final lights = [
    for (var i = 0; i < 3; i++)
      (
        cx: random.nextDouble() * _width,
        cy: random.nextDouble() * _height * 0.8,
        rx: 80 + random.nextDouble() * 140,
        ry: 60 + random.nextDouble() * 120,
        strength: 0.25 + random.nextDouble() * 0.3,
      ),
  ];

  for (var y = 0; y < _height; y++) {
    final t = y / (_height - 1);
    final baseR = _lerp((top >> 16) & 0xFF, (bottom >> 16) & 0xFF, t);
    final baseG = _lerp((top >> 8) & 0xFF, (bottom >> 8) & 0xFF, t);
    final baseB = _lerp(top & 0xFF, bottom & 0xFF, t);
    for (var x = 0; x < _width; x++) {
      var light = 0.0;
      for (final l in lights) {
        final dx = (x - l.cx) / l.rx;
        final dy = (y - l.cy) / l.ry;
        final d = dx * dx + dy * dy;
        if (d < 4) {
          light += l.strength * exp(-d * 1.5);
        }
      }
      final noise = (random.nextDouble() - 0.5) * 10;
      image.setPixelRgb(
        x,
        y,
        _channel(baseR + (255 - baseR) * light + noise),
        _channel(baseG + (255 - baseG) * light + noise),
        _channel(baseB + (255 - baseB) * light + noise),
      );
    }
  }
  return image;
}

double _lerp(int a, int b, double t) => a + (b - a) * t;

int _channel(double v) => v.clamp(0, 255).round();
