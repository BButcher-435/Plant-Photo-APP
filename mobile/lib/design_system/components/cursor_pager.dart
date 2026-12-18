import 'dart:async';

import 'package:circuif/core/api/cursor_page.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Loads one page: `cursor == null` asks for the first page.
typedef PageFetcher<T> = Future<CursorPage<T>> Function(String? cursor);

/// State of a cursor-paginated list held by [CursorPager].
@immutable
final class PagedState<T> {
  /// Creates a state; use [PagedState.initial] for the first load.
  const PagedState({
    required this.items,
    required this.nextCursor,
    required this.hasLoaded,
    this.isLoadingFirst = false,
    this.isLoadingMore = false,
    this.isRefreshing = false,
    this.firstError,
    this.moreError,
    this.refreshError,
  });

  /// The state before the first page arrived.
  const PagedState.initial()
    : items = const [],
      nextCursor = null,
      hasLoaded = false,
      isLoadingFirst = true,
      isLoadingMore = false,
      isRefreshing = false,
      firstError = null,
      moreError = null,
      refreshError = null;

  /// Items of all loaded pages, deduplicated by id, in API order.
  final List<T> items;

  /// Cursor of the next page; `null` on the last page.
  final String? nextCursor;

  /// Whether the first page has been loaded at least once.
  final bool hasLoaded;

  /// The first page is loading and nothing is shown yet.
  final bool isLoadingFirst;

  /// The next page is loading (footer spinner).
  final bool isLoadingMore;

  /// A pull-to-refresh is running; [items] stay visible.
  final bool isRefreshing;

  /// The first page failed; nothing was loaded (full-screen error).
  final Object? firstError;

  /// The next page failed (inline retry row below the list).
  final Object? moreError;

  /// A refresh failed after data was loaded (offline banner, data kept).
  final Object? refreshError;

  /// Whether another page can be requested.
  bool get hasMore => hasLoaded && nextCursor != null;

  /// Whether the list is loaded and has no items.
  bool get isEmpty => hasLoaded && items.isEmpty;

  /// Copies the state; nullable fields are replaced as given.
  PagedState<T> copyWith({
    List<T>? items,
    String? nextCursor,
    bool clearCursor = false,
    bool? hasLoaded,
    bool? isLoadingFirst,
    bool? isLoadingMore,
    bool? isRefreshing,
    Object? firstError,
    Object? moreError,
    Object? refreshError,
    bool clearErrors = false,
  }) {
    return PagedState<T>(
      items: items ?? this.items,
      nextCursor: clearCursor ? null : (nextCursor ?? this.nextCursor),
      hasLoaded: hasLoaded ?? this.hasLoaded,
      isLoadingFirst: isLoadingFirst ?? this.isLoadingFirst,
      isLoadingMore: isLoadingMore ?? this.isLoadingMore,
      isRefreshing: isRefreshing ?? this.isRefreshing,
      firstError: clearErrors ? firstError : (firstError ?? this.firstError),
      moreError: clearErrors ? moreError : (moreError ?? this.moreError),
      refreshError: clearErrors
          ? refreshError
          : (refreshError ?? this.refreshError),
    );
  }
}

/// Generic notifier for cursor-paginated lists (TASK.md 6.3).
///
/// - loads the first page when first watched,
/// - [loadMore] appends the next page (the list view calls it when the user
///   is within 3 items of the end), skipping items whose id is already
///   present,
/// - [retry] repeats the failed request (first page or next page),
/// - [refresh] reloads page 1 and keeps the old items if it fails,
/// - an error for which [isUnavailable] answers `true` (the API no longer
///   shows this list to the viewer, e.g. 404 after a block) drops the
///   loaded items, whether it came from a refresh or a next page, and puts
///   the pager back into the first-load error state.
///
/// Declare one provider per list. The fetcher factory runs inside `build`,
/// so `ref.watch` calls in it (repository, session generation) rebuild the
/// list from page 1 when they change:
///
/// ```dart
/// final myListProvider = NotifierProvider.autoDispose<
///     CursorPager<PostOut>, PagedState<PostOut>>(
///   () => CursorPager(
///     fetcher: (ref) {
///       final repo = ref.watch(postRepositoryProvider);
///       return (cursor) => repo.list(cursor: cursor);
///     },
///     idOf: (post) => post.id,
///   ),
/// );
/// ```
class CursorPager<T> extends Notifier<PagedState<T>> {
  /// Creates a pager; [idOf] identifies items for deduplication.
  CursorPager({
    required PageFetcher<T> Function(Ref ref) fetcher,
    required this.idOf,
    this.isUnavailable,
  }) : _fetcherFactory = fetcher;

  final PageFetcher<T> Function(Ref ref) _fetcherFactory;

  /// Identity of an item, used for deduplication and [updateItem].
  final Object Function(T item) idOf;

  /// Whether a failed refresh or next page means the list is no longer
  /// viewable; the loaded items are then dropped instead of kept.
  final bool Function(Object error)? isUnavailable;
  late PageFetcher<T> _fetch;
  int _generation = 0;

  @override
  PagedState<T> build() {
    _fetch = _fetcherFactory(ref);
    final generation = ++_generation;
    unawaited(_loadFirst(generation));
    return PagedState<T>.initial();
  }

  Future<void> _loadFirst(int generation) async {
    try {
      final page = await _fetch(null);
      if (!ref.mounted || generation != _generation) {
        return;
      }
      state = PagedState<T>(
        items: _dedup(const [], page.items),
        nextCursor: page.nextCursor,
        hasLoaded: true,
      );
    } on Object catch (error) {
      if (!ref.mounted || generation != _generation) {
        return;
      }
      state = PagedState<T>(
        items: const [],
        nextCursor: null,
        hasLoaded: false,
        firstError: error,
      );
    }
  }

  /// Loads the next page; does nothing while a request runs, after an
  /// unresolved next-page error, or on the last page.
  Future<void> loadMore() async {
    final current = state;
    if (!current.hasMore ||
        current.isLoadingMore ||
        current.isRefreshing ||
        current.moreError != null) {
      return;
    }
    final generation = _generation;
    state = current.copyWith(isLoadingMore: true);
    try {
      final page = await _fetch(current.nextCursor);
      if (!ref.mounted || generation != _generation) {
        return;
      }
      state = PagedState<T>(
        items: _dedup(state.items, page.items),
        nextCursor: page.nextCursor,
        hasLoaded: true,
      );
    } on Object catch (error) {
      if (!ref.mounted || generation != _generation) {
        return;
      }
      state =
          _dropIfUnavailable(error) ??
          state.copyWith(isLoadingMore: false, moreError: error);
    }
  }

  /// Repeats the failed request: the first page after a first-load error,
  /// otherwise the next page after a next-page error.
  Future<void> retry() async {
    final current = state;
    if (current.firstError != null || !current.hasLoaded) {
      final generation = ++_generation;
      state = PagedState<T>.initial();
      await _loadFirst(generation);
      return;
    }
    if (current.moreError != null) {
      state = current.copyWith(clearErrors: true);
      await loadMore();
    }
  }

  /// Reloads page 1 (pull to refresh). On failure the loaded items stay and
  /// [PagedState.refreshError] is set.
  Future<void> refresh() async {
    if (!state.hasLoaded) {
      await retry();
      return;
    }
    final generation = ++_generation;
    state = state.copyWith(isRefreshing: true, clearErrors: true);
    try {
      final page = await _fetch(null);
      if (!ref.mounted || generation != _generation) {
        return;
      }
      state = PagedState<T>(
        items: _dedup(const [], page.items),
        nextCursor: page.nextCursor,
        hasLoaded: true,
      );
    } on Object catch (error) {
      if (!ref.mounted || generation != _generation) {
        return;
      }
      state =
          _dropIfUnavailable(error) ??
          state.copyWith(isRefreshing: false, refreshError: error);
    }
  }

  PagedState<T>? _dropIfUnavailable(Object error) {
    final check = isUnavailable;
    if (check == null || !check(error)) {
      return null;
    }
    return PagedState<T>(
      items: const [],
      nextCursor: null,
      hasLoaded: false,
      firstError: error,
    );
  }

  /// Replaces the item with the same id as [item] (optimistic updates).
  void updateItem(T item) {
    final id = idOf(item);
    state = state.copyWith(
      items: [for (final it in state.items) idOf(it) == id ? item : it],
    );
  }

  /// Inserts [item] at the top unless an item with its id exists.
  void prepend(T item) {
    final id = idOf(item);
    if (state.items.any((it) => idOf(it) == id)) {
      updateItem(item);
      return;
    }
    state = state.copyWith(items: [item, ...state.items]);
  }

  /// Removes the items matching [test] (deleted content).
  void removeWhere(bool Function(T item) test) {
    state = state.copyWith(
      items: [
        for (final it in state.items)
          if (!test(it)) it,
      ],
    );
  }

  List<T> _dedup(List<T> existing, List<T> incoming) {
    final seen = <Object>{for (final it in existing) idOf(it)};
    final result = [...existing];
    for (final item in incoming) {
      if (seen.add(idOf(item))) {
        result.add(item);
      }
    }
    return result;
  }
}
