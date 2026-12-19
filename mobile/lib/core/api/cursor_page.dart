/// `CursorPage[T]`: `{items, next_cursor}`.
library;

import 'package:circuif/core/models/json_read.dart';

/// One page of a cursor-paginated list. `nextCursor == null` means the last
/// page. Cursors are opaque: never parse, change, persist or share them.
final class CursorPage<T> {
  /// Creates a page.
  const CursorPage({required this.items, this.nextCursor});

  /// Parses a page, using [parseItem] for each entry of `items`. A missing
  /// `next_cursor` key means `null`.
  factory CursorPage.fromJson(
    Map<String, Object?> json,
    T Function(Map<String, Object?> json) parseItem,
  ) => CursorPage(
    items: json.list('items', parseItem),
    nextCursor: json.strOrNull('next_cursor'),
  );

  /// An empty last page.
  const CursorPage.empty() : items = const [], nextCursor = null;

  /// The items in API order.
  final List<T> items;

  /// Cursor of the next page, or `null` on the last page.
  final String? nextCursor;

  /// Whether another page exists.
  bool get hasMore => nextCursor != null;
}
