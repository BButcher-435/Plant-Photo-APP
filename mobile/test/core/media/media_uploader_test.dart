import 'dart:io';
import 'dart:math';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/media/exif_reader.dart';
import 'package:circuif/core/media/image_reencoder.dart';
import 'package:circuif/core/media/media_uploader.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../helpers/fake_http_adapter.dart';

final class _Gate implements AccessTokenGate {
  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) =>
      call('api-token');
}

void main() {
  late FakeHttpAdapter api;
  late FakeHttpAdapter storage;
  late HttpMediaUploader uploader;
  late int intents;
  late List<int> storageStatuses;

  setUp(() {
    intents = 0;
    storageStatuses = [204];
    api = FakeHttpAdapter((r) {
      intents++;
      return CannedResponse.json(201, {
        'media_id': 'media-$intents',
        'upload': {
          'url': 'http://10.0.2.2:9000/circuif-originals',
          'fields': {
            'key': 'uploads/$intents',
            'Content-Type': 'image/jpeg',
            'policy': 'p',
            'x-amz-signature': 's',
          },
          'expires_at': '2099-01-01T00:00:00Z',
        },
        'max_bytes': 10,
      });
    });
    storage = FakeHttpAdapter(
      (_) => CannedResponse(
        storageStatuses.length > 1
            ? storageStatuses.removeAt(0)
            : storageStatuses.first,
      ),
    );
    final client = ApiClient(
      baseUrl: 'http://10.0.2.2:8000',
      gate: _Gate.new,
      dio: Dio()..httpClientAdapter = api,
      random: Random(1),
      logRequests: false,
    );
    final storageDio = HttpMediaUploader.createStorageDio()
      ..httpClientAdapter = storage;
    uploader = HttpMediaUploader(client, storageDio: storageDio);
  });

  Future<UploadFile> fixture() => const PackageImageReencoder().prepare(
    File('assets/fixtures/upload/without_gps.jpg'),
  );

  test('intent carries purpose, type and exact size; storage has no auth', () async {
    final file = await fixture();
    final progress = <int>[];
    final id = await uploader.upload(
      file,
      UploadPurpose.post,
      onProgress: (sent, _) => progress.add(sent),
    );
    expect(id, 'media-1');
    final intent = api.requests.single;
    expect(intent.uri.path, '/api/v1/media/uploads');
    expect(intent.headers['Authorization'], 'Bearer api-token');
    expect(
      intent.body,
      '{"purpose":"post","content_type":"image/jpeg","byte_size":${file.byteSize}}',
    );
    final post = storage.requests.single;
    expect(post.uri.toString(), 'http://10.0.2.2:9000/circuif-originals');
    expect(
      post.headers.keys.map((k) => k.toLowerCase()),
      isNot(contains('authorization')),
    );
    final keyAt = post.body.indexOf('name="key"');
    final signatureAt = post.body.indexOf('name="x-amz-signature"');
    final fileAt = post.body.indexOf('name="file"');
    expect(keyAt, greaterThan(-1));
    expect(signatureAt, greaterThan(keyAt));
    expect(fileAt, greaterThan(signatureAt));
    expect(progress, isNotEmpty);
  });

  test('a storage 403 gets one new intent', () async {
    storageStatuses = [403, 204];
    final id = await uploader.upload(await fixture(), UploadPurpose.message);
    expect(id, 'media-2');
    expect(intents, 2);
    expect(storage.requests, hasLength(2));
  });

  test('a second 403 surfaces as StorageUploadException', () async {
    storageStatuses = [403];
    await expectLater(
      uploader.upload(await fixture(), UploadPurpose.avatar),
      throwsA(
        isA<StorageUploadException>().having((e) => e.status, 'status', 403),
      ),
    );
  });

  test('content type sniffing', () {
    expect(sniffContentType(const [0xFF, 0xD8, 0xFF, 0xE0]), 'image/jpeg');
    expect(sniffContentType(const [0x89, 0x50, 0x4E, 0x47, 0x0D]), 'image/png');
    expect(
      sniffContentType([...'RIFF'.codeUnits, 0, 0, 0, 0, ...'WEBP'.codeUnits]),
      'image/webp',
    );
    expect(
      sniffContentType([0, 0, 0, 24, ...'ftyp'.codeUnits, ...'heic'.codeUnits]),
      'image/heic',
    );
    expect(sniffContentType('GIF89a'.codeUnits), isNull);
  });

  test('EXIF of the GPS fixture is read; the other has none', () async {
    const reader = PackageExifReader();
    final meta = await reader.read(File('assets/fixtures/upload/with_gps.jpg'));
    expect(meta.gps, isNotNull);
    expect(meta.gps!.latitude, closeTo(38.5536, 1e-3));
    expect(meta.gps!.longitude, closeTo(27.4180, 1e-3));
    expect(meta.gps.toString(), 'RawGpsFix(redacted)');
    expect(meta.takenAt, DateTime.utc(2026, 4, 11, 7, 15));
    expect(meta.hasOffset, isTrue);
    final none = await reader.read(
      File('assets/fixtures/upload/without_gps.jpg'),
    );
    expect(none.gps, isNull);
  });

  test('oversized or unsupported images are re-encoded to JPEG', () async {
    final dir = await Directory.systemTemp.createTemp('reenc');
    addTearDown(() => dir.delete(recursive: true));
    final gif = File('${dir.path}/x.gif')
      ..writeAsBytesSync([
        ...'GIF89a'.codeUnits,
        1,
        0,
        1,
        0,
        0x80,
        0,
        0,
        0,
        0,
        0,
        0xff,
        0xff,
        0xff,
        0x21,
        0xf9,
        4,
        1,
        0,
        0,
        0,
        0,
        0x2c,
        0,
        0,
        0,
        0,
        1,
        0,
        1,
        0,
        0,
        2,
        2,
        0x44,
        1,
        0,
        0x3b,
      ]);
    final prepared = await const PackageImageReencoder().prepare(gif);
    expect(prepared.contentType, 'image/jpeg');
    expect(prepared.byteSize, prepared.file.lengthSync());
    expect(prepared.file.path, isNot(gif.path));
  });
}
