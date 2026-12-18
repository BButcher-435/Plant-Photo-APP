import 'dart:io';

import 'package:circuif/core/media/image_reencoder.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/fake_api/repositories/fake_media_uploader.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import '../helpers/ui_harness.dart';

void main() {
  late Directory scratch;

  setUp(() async {
    scratch = await Directory.systemTemp.createTemp('circuif_keep_test');
  });

  tearDown(() async {
    if (scratch.existsSync()) {
      await scratch.delete(recursive: true);
    }
  });

  Future<UploadFile> photo(String name, List<int> bytes) async {
    final file = File('${scratch.path}/$name');
    await file.writeAsBytes(bytes);
    return UploadFile(
      file: file,
      contentType: 'image/jpeg',
      byteSize: bytes.length,
    );
  }

  test(
    'an upload is kept as its own copy and published as a file URL',
    () async {
      final upload = await photo('upload.jpg', [1, 2, 3, 4]);

      final url = await FakeMediaUploader.keepUpload('media-1', upload);

      expect(url, startsWith('file://'));
      expect(url, contains(FakeMediaUploader.storageFolderName));
      final kept = File(Uri.parse(url).toFilePath());
      expect(await kept.readAsBytes(), [1, 2, 3, 4]);

      // The flow deletes its temporary upload copy after submitting; the kept
      // photo must stay.
      await upload.file.delete();
      expect(kept.existsSync(), isTrue);
    },
  );

  test('a PNG upload keeps its extension', () async {
    final file = File('${scratch.path}/upload.png');
    await file.writeAsBytes([9, 9]);

    final url = await FakeMediaUploader.keepUpload(
      'media-2',
      UploadFile(file: file, contentType: 'image/png', byteSize: 2),
    );

    expect(url, endsWith('/media-2.png'));
  });

  testWidgets('RemoteImage shows a kept photo from its file URL', (
    tester,
  ) async {
    final file = File('${scratch.path}/kept.jpg');
    await tester.runAsync(() => file.writeAsBytes([0, 1, 2]));

    await tester.pumpWidget(
      localizedTestApp(
        Scaffold(
          body: SizedBox(
            height: 120,
            child: RemoteImage(url: Uri.file(file.path).toString()),
          ),
        ),
      ),
    );

    final image = tester.widget<Image>(find.byType(Image));
    expect(image.image, isA<FileImage>());
    expect((image.image as FileImage).file.path, file.path);
  });
}
