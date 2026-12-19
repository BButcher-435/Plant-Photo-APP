import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// Security properties of the Android manifests and resources: no backup
/// or device transfer of app data, a single exported component (the
/// launcher activity, no deep links), no cleartext HTTP in release builds.
void main() {
  final main = File('android/app/src/main/AndroidManifest.xml')
      .readAsStringSync();
  final debug = File('android/app/src/debug/AndroidManifest.xml')
      .readAsStringSync();
  final profile = File('android/app/src/profile/AndroidManifest.xml')
      .readAsStringSync();

  String attr(String xml, String name) {
    final match = RegExp('android:$name="([^"]*)"').firstMatch(xml);
    return match?.group(1) ?? '';
  }

  test('app data is neither backed up nor transferred to another device', () {
    expect(attr(main, 'allowBackup'), 'false');
    expect(attr(main, 'fullBackupContent'), 'false');
    expect(attr(main, 'dataExtractionRules'), '@xml/data_extraction_rules');

    final rules = File('android/app/src/main/res/xml/data_extraction_rules.xml')
        .readAsStringSync();
    for (final section in ['cloud-backup', 'device-transfer']) {
      final body = RegExp(
        '<$section>(.*?)</$section>',
        dotAll: true,
      ).firstMatch(rules)?.group(1);
      expect(body, isNotNull, reason: section);
      for (final domain in [
        'root',
        'file',
        'database',
        'sharedpref',
        'external',
      ]) {
        expect(
          body,
          contains('<exclude domain="$domain" path="."/>'),
          reason: '$section $domain',
        );
      }
      expect(body, isNot(contains('<include')), reason: section);
    }
  });

  test('only the launcher activity is exported, without deep links', () {
    final exported = RegExp('android:exported="true"').allMatches(main).length;
    expect(exported, 1);
    final activity = RegExp(
      r'<activity\b(.*?)</activity>',
      dotAll: true,
    ).allMatches(main).toList();
    expect(activity, hasLength(1));
    final body = activity.single.group(1)!;
    expect(attr(body, 'name'), '.MainActivity');
    expect(attr(body, 'exported'), 'true');
    final filters = RegExp(
      r'<intent-filter\b.*?</intent-filter>',
      dotAll: true,
    ).allMatches(body).map((m) => m.group(0)!).toList();
    expect(filters, hasLength(1));
    expect(filters.single, contains('android.intent.action.MAIN'));
    expect(filters.single, contains('android.intent.category.LAUNCHER'));
    expect(body, isNot(contains('android.intent.action.VIEW')));
    expect(body, isNot(contains('BROWSABLE')));
    expect(body, isNot(contains('<data ')));
    for (final tag in ['<service', '<receiver', '<provider']) {
      expect(main, isNot(contains(tag)), reason: tag);
    }
  });

  test('release builds allow no cleartext HTTP', () {
    for (final xml in [main, profile]) {
      expect(xml, isNot(contains('usesCleartextTraffic')));
      expect(xml, isNot(contains('networkSecurityConfig')));
    }
    // Debug only: cleartext to the local development hosts, nothing else.
    expect(
      attr(debug, 'networkSecurityConfig'),
      '@xml/network_security_config',
    );
    final config = File(
      'android/app/src/debug/res/xml/network_security_config.xml',
    ).readAsStringSync();
    expect(
      config,
      contains('<base-config cleartextTrafficPermitted="false"/>'),
    );
    final hosts = RegExp(r'<domain [^>]*>([^<]+)</domain>')
        .allMatches(config)
        .map((m) => m.group(1))
        .toSet();
    expect(hosts, {'localhost', '127.0.0.1', '10.0.2.2'});
    expect(config, isNot(contains('includeSubdomains="true"')));
  });
}
