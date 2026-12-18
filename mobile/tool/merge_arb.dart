// Merges the per-owner ARB parts in `lib/l10n/parts/*.arb` into the
// gen-l10n template `lib/l10n/app_tr.arb`.
//
// Rules:
// - The prefix of a part is its file name without `.arb` (`feed.arb` ->
//   `feed`). Every message key of the part must start with that prefix
//   followed by an upper-case letter or a digit (`feedEmptyTitle`).
// - `@key` metadata entries must belong to a message key of the same part.
// - A key defined in two parts is an error.
// - The output has `"@@locale": "tr"` first, then the message keys sorted,
//   each followed by its metadata entry. It is written atomically (temporary
//   file in the same directory, then rename).
//
// Usage: `dart run tool/merge_arb.dart [--parts <dir>] [--out <file>]`.
// Exits with code 1 and a list of problems when a rule is broken.

import 'dart:convert';
import 'dart:io';

/// Result of [mergeArbParts]: the merged ARB map or the list of problems.
final class ArbMergeResult {
  const ArbMergeResult._(this.merged, this.errors);

  /// The merged ARB content; empty when [errors] is not empty.
  final Map<String, Object?> merged;

  /// Human-readable problems (file and key); empty on success.
  final List<String> errors;

  /// Whether the merge succeeded.
  bool get isOk => errors.isEmpty;
}

/// Merges ARB parts given as `file name -> JSON text`.
///
/// Pure function (no file access) so it can be unit tested.
ArbMergeResult mergeArbParts(Map<String, String> partsByFileName) {
  final errors = <String>[];
  final messages = <String, Object?>{};
  final metadata = <String, Object?>{};
  final owner = <String, String>{};

  final fileNames = partsByFileName.keys.toList()..sort();
  for (final fileName in fileNames) {
    if (!fileName.endsWith('.arb')) {
      errors.add('$fileName: not an .arb file');
      continue;
    }
    final prefix = fileName.substring(0, fileName.length - 4);
    final Object? decoded;
    try {
      decoded = jsonDecode(partsByFileName[fileName]!);
    } on FormatException catch (e) {
      errors.add('$fileName: invalid JSON (${e.message})');
      continue;
    }
    if (decoded is! Map<String, Object?>) {
      errors.add('$fileName: the top level must be a JSON object');
      continue;
    }
    final localKeys = decoded.keys.where((k) => !k.startsWith('@')).toSet();
    for (final entry in decoded.entries) {
      final key = entry.key;
      if (key.startsWith('@@')) {
        if (key == '@@locale' && entry.value != 'tr') {
          errors.add('$fileName: @@locale must be "tr"');
        }
        continue;
      }
      if (key.startsWith('@')) {
        final target = key.substring(1);
        if (!localKeys.contains(target)) {
          errors.add('$fileName: metadata $key has no message $target');
        } else if (entry.value is! Map) {
          errors.add('$fileName: metadata $key must be an object');
        } else {
          metadata[key] = entry.value;
        }
        continue;
      }
      if (!hasPrefix(key, prefix)) {
        errors.add('$fileName: key $key does not start with prefix $prefix');
        continue;
      }
      if (entry.value is! String) {
        errors.add('$fileName: message $key must be a string');
        continue;
      }
      final previous = owner[key];
      if (previous != null) {
        errors.add('$fileName: duplicate key $key (also in $previous)');
        continue;
      }
      owner[key] = fileName;
      messages[key] = entry.value;
    }
  }

  if (errors.isNotEmpty) {
    return ArbMergeResult._(const {}, errors);
  }
  final merged = <String, Object?>{'@@locale': 'tr'};
  final sortedKeys = messages.keys.toList()..sort();
  for (final key in sortedKeys) {
    merged[key] = messages[key];
    final meta = metadata['@$key'];
    if (meta != null) {
      merged['@$key'] = meta;
    }
  }
  return ArbMergeResult._(merged, const []);
}

/// Whether [key] is `prefix` followed by an upper-case letter or a digit.
bool hasPrefix(String key, String prefix) {
  if (!key.startsWith(prefix) || key.length == prefix.length) {
    return false;
  }
  final next = key.codeUnitAt(prefix.length);
  final isUpper = next >= 0x41 && next <= 0x5A;
  final isDigit = next >= 0x30 && next <= 0x39;
  return isUpper || isDigit;
}

/// Encodes merged ARB content with two-space indentation and a final newline.
String encodeArb(Map<String, Object?> merged) =>
    '${const JsonEncoder.withIndent('  ').convert(merged)}\n';

/// Writes [content] to [target] through a temporary file and a rename.
void writeAtomically(File target, String content) {
  final temp = File('${target.path}.tmp');
  temp.writeAsStringSync(content, flush: true);
  temp.renameSync(target.path);
}

void main(List<String> args) {
  var partsDir = 'lib/l10n/parts';
  var outPath = 'lib/l10n/app_tr.arb';
  for (var i = 0; i < args.length; i++) {
    if (args[i] == '--parts' && i + 1 < args.length) {
      partsDir = args[++i];
    } else if (args[i] == '--out' && i + 1 < args.length) {
      outPath = args[++i];
    }
  }
  final dir = Directory(partsDir);
  if (!dir.existsSync()) {
    stderr.writeln('merge_arb: directory $partsDir not found');
    exitCode = 1;
    return;
  }
  final parts = <String, String>{};
  for (final entity in dir.listSync()) {
    if (entity is File && entity.path.endsWith('.arb')) {
      final name = entity.uri.pathSegments.last;
      parts[name] = entity.readAsStringSync();
    }
  }
  final result = mergeArbParts(parts);
  if (!result.isOk) {
    for (final error in result.errors) {
      stderr.writeln('merge_arb: $error');
    }
    exitCode = 1;
    return;
  }
  writeAtomically(File(outPath), encodeArb(result.merged));
  final count = result.merged.keys.where((k) => !k.startsWith('@')).length;
  stdout.writeln(
    'merge_arb: ${parts.length} parts, $count messages -> $outPath',
  );
}
