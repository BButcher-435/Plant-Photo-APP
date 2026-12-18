import 'package:flutter_test/flutter_test.dart';

import '../../tool/check_forbidden.dart';

String _rev(String s) => String.fromCharCodes(s.runes.toList().reversed);

List<String> _categories(String path, String content) =>
    scanText(path, content).map((f) => f.category).toList();

void main() {
  test('stores at least twelve attribution names', () {
    expect(attributionWords.length, greaterThanOrEqualTo(12));
  });

  test('finds attribution terms but allows toolchain headers', () {
    final name = _rev('edualc');
    expect(_categories('README.md', 'Built with $name.'), ['attribution']);
    expect(
      _categories(
        'pubspec.lock',
        '# ${_rev('yb detareneg')} pub. Do not edit.',
      ),
      isEmpty,
    );
    expect(
      _categories(
        'android/x.java',
        ' * This file is ${_rev('yb detareneg')} the Flutter tool',
      ),
      isEmpty,
    );
  });

  test('finds placeholders and suppressions only in code directories', () {
    final marker = _rev('ODOT');
    expect(_categories('lib/a.dart', '// $marker later'), ['placeholder']);
    expect(_categories('linux/CMakeLists.txt', '# $marker later'), isEmpty);
    expect(_categories('test/a_test.dart', '// ignore: x'), ['suppression']);
    expect(
      _categories('lib/l10n/generated/app_localizations.dart', '// ignore: x'),
      isEmpty,
    );
  });

  test('finds print calls in lib outside the logger', () {
    expect(_categories('lib/a.dart', "  print('x');"), ['print']);
    expect(
      _categories('lib/core/logging/app_logger.dart', "debugPrint('x');"),
      isEmpty,
    );
  });

  test('finds coordinate-like literals outside fixtures', () {
    expect(_categories('lib/a.dart', 'final lat = 38.5536;'), ['coordinate']);
    expect(_categories('lib/fake_api/seed.dart', 'lat: 38.5536,'), isEmpty);
    expect(_categories('lib/a.dart', 'opacity: 0.85,'), isEmpty);
  });

  test('finds secrets and telemetry packages', () {
    expect(_categories('lib/a.dart', "const apiKey = 'abcdefgh12345';"), [
      'secret',
    ]);
    expect(
      _categories(
        'lib/a.dart',
        "static const accountPassword = '/account/password';",
      ),
      isEmpty,
    );
    expect(_categories('pubspec.yaml', '  firebase_core: ^3.0.0'), [
      'telemetry',
    ]);
    expect(_categories('pubspec.yaml', '  dio: ^5.0.0'), isEmpty);
  });

  test('finds attribution terms in commit messages', () {
    final log = 'mobile: M1\n\n${_rev('yb-derohtua-oc')}: someone\n';
    expect(scanHistory(log).single.category, 'history');
  });
}
