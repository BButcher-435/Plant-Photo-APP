/// Opaque cursors for fake lists.
library;

import 'dart:convert';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';

/// Pages [items] like the server: opaque cursors bound to [scope]
/// (endpoint plus viewer plus filters). A cursor of another scope, or a
/// malformed one, is 422 `invalid_cursor`.
CursorPage<T> fakePage<T>(
  List<T> items, {
  required String scope,
  String? cursor,
  int limit = 20,
  int maxLimit = 100,
}) {
  if (limit < 1 || limit > maxLimit) {
    throw const ProblemException(
      status: 422,
      code: 'request_validation_failed',
    );
  }
  var offset = 0;
  if (cursor != null) {
    offset = decodeFakeCursor(cursor, scope);
  }
  final end = (offset + limit).clamp(0, items.length);
  final slice = offset >= items.length ? <T>[] : items.sublist(offset, end);
  final next = end < items.length ? encodeFakeCursor(scope, end) : null;
  return CursorPage(items: slice, nextCursor: next);
}

/// Encodes an offset for [scope].
String encodeFakeCursor(String scope, int offset) =>
    base64Url.encode(utf8.encode('$scope|$offset'));

/// Decodes a cursor of [scope]; throws 422 `invalid_cursor` otherwise.
int decodeFakeCursor(String cursor, String scope) {
  try {
    final text = utf8.decode(base64Url.decode(cursor));
    final bar = text.lastIndexOf('|');
    if (bar > 0 && text.substring(0, bar) == scope) {
      final offset = int.parse(text.substring(bar + 1));
      if (offset >= 0) {
        return offset;
      }
    }
  } on FormatException {
    throw _invalidCursor;
  }
  throw _invalidCursor;
}

const ProblemException _invalidCursor = ProblemException(
  status: 422,
  code: 'invalid_cursor',
);
