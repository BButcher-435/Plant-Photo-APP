import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// Every `ApiOperation('<id>', '<METHOD>', '<path>'[, auth: AuthMode.x])`
/// constant under `lib/` must exist in openapi_phase4.json with the same
/// method and path (below `/api/v1`), declare `auth: AuthMode.none` exactly
/// when the operation has no `security`, and use a unique id. No other code
/// may build API paths.
final _operation = RegExp(
  r"ApiOperation\(\s*'([^']+)',\s*'([A-Z]+)',\s*'([^']+)'\s*(?:,\s*auth:\s*AuthMode\.(\w+))?",
);

void main() {
  final doc = jsonDecode(
    File('test/fixtures/openapi_phase4.json').readAsStringSync(),
  ) as Map<String, Object?>;
  final paths = (doc['paths']! as Map).cast<String, Object?>();

  final found =
      <({String file, String id, String method, String path, String? auth})>[];
  for (final entity in Directory('lib').listSync(recursive: true)) {
    if (entity is! File || !entity.path.endsWith('.dart')) {
      continue;
    }
    final text = entity.readAsStringSync();
    for (final m in _operation.allMatches(text)) {
      found.add((
        file: entity.path,
        id: m[1]!,
        method: m[2]!,
        path: m[3]!,
        auth: m[4],
      ));
    }
  }

  test('operations are declared', () {
    expect(found.length, greaterThanOrEqualTo(15));
  });

  test('every operation exists in openapi with method, path and auth', () {
    final problems = <String>[];
    for (final op in found) {
      final item = paths['/api/v1${op.path}'];
      if (item is! Map) {
        problems.add('${op.file}: ${op.id} unknown path ${op.path}');
        continue;
      }
      final spec = item[op.method.toLowerCase()];
      if (spec is! Map) {
        problems.add('${op.file}: ${op.id} no ${op.method} on ${op.path}');
        continue;
      }
      final secured = (spec['security'] as List?)?.isNotEmpty ?? false;
      final declaredNone = op.auth == 'none';
      if (secured == declaredNone) {
        problems.add(
          '${op.file}: ${op.id} auth mismatch (openapi security: $secured)',
        );
      }
    }
    expect(problems, isEmpty, reason: problems.join('\n'));
  });

  test('operation ids are unique', () {
    final ids = <String, String>{};
    final duplicates = <String>[];
    for (final op in found) {
      final previous = ids[op.id];
      if (previous != null) {
        duplicates.add('${op.id}: $previous and ${op.file}');
      }
      ids[op.id] = op.file;
    }
    expect(duplicates, isEmpty, reason: duplicates.join('\n'));
  });

  test('no code builds /api/v1 paths by hand', () {
    final offenders = <String>[];
    for (final entity in Directory('lib').listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) {
        continue;
      }
      if (entity.path.endsWith('core/api/api_client.dart') ||
          entity.path.endsWith('app/env.dart')) {
        continue;
      }
      final text = entity.readAsStringSync();
      if (text.contains("'/api/v1") || text.contains('"/api/v1')) {
        offenders.add(entity.path);
      }
    }
    expect(offenders, isEmpty);
  });
}
