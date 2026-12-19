/// The only logging entry point of the app.
library;

import 'dart:developer' as developer;

import 'package:flutter/foundation.dart';

/// Writes short diagnostic lines with `dart:developer` in debug and profile
/// builds and nothing in release builds.
///
/// Never pass tokens, e-mails, passwords, coordinates, H3 cells, EXIF data,
/// photo paths, presigned URLs, query strings or bodies. Exceptions are
/// logged by type and problem code only.
abstract final class AppLogger {
  /// Replaces the output for tests; `null` restores `dart:developer`.
  static void Function(String line)? sink;

  /// Logs an informational line.
  static void info(String message) => _write('INFO', message);

  /// Logs a warning with the runtime type of [error] (never its content).
  static void warn(String message, [Object? error]) => _write(
    'WARN',
    error == null ? message : '$message (${_describe(error)})',
  );

  static String _describe(Object error) {
    final text = error.toString();
    // ApiException subclasses print only type and code; other errors are
    // reduced to their type so no payload can leak.
    return text.startsWith(RegExp(r'[A-Za-z]+Exception\(')) ||
            text.endsWith('Exception')
        ? text
        : error.runtimeType.toString();
  }

  static void _write(String level, String message) {
    if (kReleaseMode) {
      return;
    }
    final out = sink;
    if (out != null) {
      out('$level $message');
      return;
    }
    developer.log(message, name: 'circuif', level: level == 'WARN' ? 900 : 800);
  }
}
