import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import '../../tool/merge_arb.dart';

void main() {
  group('mergeArbParts', () {
    test('merges parts with @@locale first and sorted keys', () {
      final result = mergeArbParts({
        'feed.arb': jsonEncode({
          'feedTitle': 'Akış',
          '@feedTitle': {'description': 'Title'},
          'feedEmpty': 'Boş',
        }),
        'common.arb': jsonEncode({'commonOk': 'Tamam'}),
      });
      expect(result.isOk, isTrue);
      expect(result.merged.keys.toList(), [
        '@@locale',
        'commonOk',
        'feedEmpty',
        'feedTitle',
        '@feedTitle',
      ]);
      expect(result.merged['@@locale'], 'tr');
    });

    test('rejects a key without the file prefix', () {
      final result = mergeArbParts({
        'feed.arb': jsonEncode({'mapTitle': 'Harita'}),
      });
      expect(result.isOk, isFalse);
      expect(result.errors.single, contains('mapTitle'));
    });

    test('rejects a prefix that is not followed by an upper-case letter', () {
      final result = mergeArbParts({
        'feed.arb': jsonEncode({'feedback': 'Geri bildirim'}),
      });
      expect(result.isOk, isFalse);
    });

    test('rejects a duplicate key across parts', () {
      final result = mergeArbParts({
        'common.arb': jsonEncode({'commonOk': 'Tamam'}),
        'common2.arb': jsonEncode({'commonOk': 'Peki'}),
      });
      expect(result.isOk, isFalse);
    });

    test('rejects metadata without a message and invalid JSON', () {
      expect(
        mergeArbParts({
          'feed.arb': jsonEncode({
            '@feedTitle': {'description': 'x'},
          }),
        }).isOk,
        isFalse,
      );
      expect(mergeArbParts({'feed.arb': '{'}).isOk, isFalse);
    });

    test('hasPrefix accepts upper-case letters and digits only', () {
      expect(hasPrefix('feedTitle', 'feed'), isTrue);
      expect(hasPrefix('feed2Title', 'feed'), isTrue);
      expect(hasPrefix('feed', 'feed'), isFalse);
      expect(hasPrefix('feeds', 'feed'), isFalse);
    });

    test('writeAtomically replaces the target and leaves no temp file', () {
      final dir = Directory.systemTemp.createTempSync('merge_arb_test');
      addTearDown(() => dir.deleteSync(recursive: true));
      final target = File('${dir.path}/app_tr.arb')..writeAsStringSync('old');
      writeAtomically(target, encodeArb({'@@locale': 'tr'}));
      expect(jsonDecode(target.readAsStringSync()), {'@@locale': 'tr'});
      expect(File('${target.path}.tmp').existsSync(), isFalse);
    });

    test('the project parts merge without errors', () {
      final parts = <String, String>{
        for (final f in Directory(
          'lib/l10n/parts',
        ).listSync().whereType<File>())
          if (f.path.endsWith('.arb'))
            f.uri.pathSegments.last: f.readAsStringSync(),
      };
      final result = mergeArbParts(parts);
      expect(result.errors, isEmpty);
    });
  });
}
