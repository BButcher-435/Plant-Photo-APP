/// Shared client state of posts: the latest known post objects, deleted
/// posts, the like/bookmark actions and the comment lists of a post.
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/logging/app_logger.dart';
import 'package:circuif/design_system/components/cursor_pager.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/feed/feed_providers.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/posts_providers.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Latest known state of posts across lists and detail screens.
@immutable
final class PostCacheState {
  /// Creates the state.
  const PostCacheState({
    this.posts = const {},
    this.deleted = const {},
    this.cards = const {},
    this.imageRefetches = const {},
  });

  /// Latest `PostOut` per post id (like, bookmark, edit, detail answers).
  final Map<String, PostOut> posts;

  /// Ids of posts deleted or found gone (404) in this session.
  final Set<String> deleted;

  /// Cards fetched again after an image of the post failed to load (an
  /// expired presigned URL): their media URLs replace the list's.
  final Map<String, PostCardOut> cards;

  /// Ids of posts fetched again for their images since the lists last
  /// loaded them; another image error of such a post does not ask again.
  final Set<String> imageRefetches;

  PostCacheState _copy({
    Map<String, PostOut>? posts,
    Set<String>? deleted,
    Map<String, PostCardOut>? cards,
    Set<String>? imageRefetches,
  }) => PostCacheState(
    posts: posts ?? this.posts,
    deleted: deleted ?? this.deleted,
    cards: cards ?? this.cards,
    imageRefetches: imageRefetches ?? this.imageRefetches,
  );
}

/// Keeps [PostCacheState]; cleared at every sign-in and sign-out.
class PostCache extends Notifier<PostCacheState> {
  @override
  PostCacheState build() {
    ref.watch(sessionGenerationProvider);
    return const PostCacheState();
  }

  /// Stores the newest state of [post].
  void remember(PostOut post) {
    state = state._copy(posts: {...state.posts, post.id: post});
  }

  /// Claims the one image refetch of [postId]; `false` when the post was
  /// fetched again for its images since the lists last loaded it.
  bool claimImageRefetch(String postId) {
    if (state.imageRefetches.contains(postId)) {
      return false;
    }
    state = state._copy(imageRefetches: {...state.imageRefetches, postId});
    return true;
  }

  /// Stores a card the server has just answered (post detail, edit): the
  /// newest post and image URLs. It replaces a card fetched again for its
  /// images, which would otherwise shadow these fresher URLs, and releases
  /// the image refetch of the post.
  void rememberFresh(PostCardOut card) {
    final id = card.id;
    state = state._copy(
      posts: {...state.posts, id: card.post},
      cards: state.cards.containsKey(id) ? {...state.cards, id: card} : null,
      imageRefetches: state.imageRefetches.contains(id)
          ? ({...state.imageRefetches}..remove(id))
          : null,
    );
  }

  /// Stores a card fetched again for fresh image URLs (and its post).
  void rememberCard(PostCardOut card) {
    state = state._copy(
      posts: {...state.posts, card.id: card.post},
      cards: {...state.cards, card.id: card},
    );
  }

  /// Takes the server state of [posts] that a list just loaded or
  /// refreshed for every post already cached, so an older local copy (an
  /// earlier like, bookmark, comment count, edit or detail answer) never
  /// shadows newer data. Posts for which [busy] is true (a like or bookmark
  /// request still running) keep their optimistic state.
  ///
  /// The lists' fresh image URLs also replace a card fetched again for its
  /// images, and such a post may be fetched again once more.
  void rememberLoaded(
    Iterable<PostOut> posts, {
    bool Function(String postId)? busy,
  }) {
    Map<String, PostOut>? next;
    Map<String, PostCardOut>? cards;
    Set<String>? refetches;
    for (final post in posts) {
      if (state.cards.containsKey(post.id)) {
        (cards ??= {...state.cards}).remove(post.id);
      }
      if (state.imageRefetches.contains(post.id)) {
        (refetches ??= {...state.imageRefetches}).remove(post.id);
      }
      if (!state.posts.containsKey(post.id) || (busy?.call(post.id) ?? false)) {
        continue;
      }
      (next ??= {...state.posts})[post.id] = post;
    }
    if (next != null || cards != null || refetches != null) {
      state = state._copy(posts: next, cards: cards, imageRefetches: refetches);
    }
  }

  /// Marks [postId] as gone.
  void markDeleted(String postId) {
    state = state._copy(deleted: {...state.deleted, postId});
  }
}

/// The post cache.
final postCacheProvider = NotifierProvider<PostCache, PostCacheState>(
  PostCache.new,
);

/// Optimistic like and bookmark toggles, deletion and list bookkeeping.
class PostActions {
  /// Creates the actions on [_ref].
  PostActions(this._ref);

  final Ref _ref;
  final Set<String> _pending = {};

  PostCache get _cache => _ref.read(postCacheProvider.notifier);

  /// Whether a like or bookmark request for [postId] is running.
  bool isPending(String postId) =>
      _pending.contains('like:$postId') ||
      _pending.contains('bookmark:$postId');

  /// Likes or unlikes [current]; updates `like_count` and `liked_by_me` at
  /// once and rolls back on error (then rethrows).
  Future<void> toggleLike(PostOut current) async {
    if (!_pending.add('like:${current.id}')) {
      return;
    }
    final liked = !current.likedByMe;
    _cache.remember(
      current.copyWith(
        likedByMe: liked,
        likeCount: (current.likeCount + (liked ? 1 : -1)).clamp(0, 1 << 30),
      ),
    );
    final repo = _ref.read(postRepositoryProvider);
    try {
      if (liked) {
        final result = await repo.like(current.id);
        _cache.remember(
          _latest(current)
              .copyWith(likedByMe: result.liked, likeCount: result.likeCount),
        );
      } else {
        await repo.unlike(current.id);
      }
    } on Object {
      _cache.remember(
        _latest(
          current,
        ).copyWith(likedByMe: current.likedByMe, likeCount: current.likeCount),
      );
      rethrow;
    } finally {
      _pending.remove('like:${current.id}');
    }
  }

  /// Bookmarks or removes the bookmark of [current], optimistically.
  Future<void> toggleBookmark(PostOut current) async {
    if (!_pending.add('bookmark:${current.id}')) {
      return;
    }
    final bookmarked = !current.bookmarkedByMe;
    _cache.remember(
      current.copyWith(
        bookmarkedByMe: bookmarked,
        bookmarkCount: (current.bookmarkCount + (bookmarked ? 1 : -1)).clamp(
          0,
          1 << 30,
        ),
      ),
    );
    final repo = _ref.read(postRepositoryProvider);
    try {
      if (bookmarked) {
        final result = await repo.bookmark(current.id);
        _cache.remember(
          _latest(current).copyWith(
            bookmarkedByMe: result.bookmarked,
            bookmarkCount: result.bookmarkCount,
          ),
        );
      } else {
        await repo.unbookmark(current.id);
      }
    } on Object {
      _cache.remember(
        _latest(current).copyWith(
          bookmarkedByMe: current.bookmarkedByMe,
          bookmarkCount: current.bookmarkCount,
        ),
      );
      rethrow;
    } finally {
      _pending.remove('bookmark:${current.id}');
    }
  }

  PostOut _latest(PostOut fallback) =>
      _ref.read(postCacheProvider).posts[fallback.id] ?? fallback;

  /// Changes the cached comment count of [post] by [delta].
  void adjustComments(PostOut post, int delta) {
    final latest = _latest(post);
    _cache.remember(
      latest.copyWith(
        commentCount: (latest.commentCount + delta).clamp(0, 1 << 30),
      ),
    );
  }

  /// Deletes an own post and drops it from every list.
  Future<void> delete(String postId) async {
    await _ref.read(postRepositoryProvider).delete(postId);
    forget(postId);
  }

  /// Fetches [postId] again after one of its images failed to load (an
  /// expired presigned URL), at most once until a list loads the post
  /// again: the card then shows the fresh URLs. A 404 drops the post; other
  /// failures keep the placeholder.
  Future<void> refetchAfterImageError(String postId) async {
    if (!_cache.claimImageRefetch(postId)) {
      return;
    }
    try {
      final card = await _ref.read(postRepositoryProvider).get(postId);
      _cache.rememberCard(card);
    } on ProblemException catch (e) {
      if (e.status == 404) {
        forget(postId);
      } else {
        AppLogger.warn('post refetch after an image error failed', e);
      }
    } on ApiException catch (e) {
      AppLogger.warn('post refetch after an image error failed', e);
    }
  }

  /// Drops [postId] from the lists (deleted or answered 404).
  void forget(String postId) {
    _cache.markDeleted(postId);
    for (final tab in FeedTab.values) {
      final provider = feedPagerProvider(tab);
      if (_ref.read(provider.exists)) {
        _ref.read(provider.notifier).removeWhere((c) => c.id == postId);
      }
    }
  }

  /// Puts a new post at the top of the home feed.
  void created(PostCardOut card) {
    _cache.remember(card.post);
    final provider = feedPagerProvider(FeedTab.home);
    if (_ref.read(provider.exists)) {
      _ref.read(provider.notifier).prepend(card);
    }
  }

  /// Replaces an edited post in the lists.
  void updated(PostCardOut card) {
    _cache.rememberFresh(card);
    for (final tab in FeedTab.values) {
      final provider = feedPagerProvider(tab);
      if (_ref.read(provider.exists)) {
        final pager = _ref.read(provider.notifier);
        if (_ref.read(provider).items.any((c) => c.id == card.id)) {
          pager.updateItem(card);
        }
      }
    }
  }
}

/// The post actions.
final postActionsProvider = Provider<PostActions>(PostActions.new);

/// Wraps the page [fetch] of a post list (feed, profile posts, saved items)
/// so each loaded page refreshes [postCacheProvider] with the server state
/// of its posts ([postOf] picks the post of an item, `null` for none).
PageFetcher<T> refreshingPostCache<T>(
  Ref ref,
  PageFetcher<T> fetch,
  PostOut? Function(T item) postOf,
) => (cursor) async {
  final page = await fetch(cursor);
  if (ref.mounted) {
    ref.read(postCacheProvider.notifier).rememberLoaded([
      for (final item in page.items) ?postOf(item),
    ], busy: ref.read(postActionsProvider).isPending);
  }
  return page;
};

/// No automatic provider retry: the screens offer "Tekrar dene" and a 404
/// must not be repeated.
Duration? noRetry(int retryCount, Object error) => null;

/// One post (detail screen); remembered in the cache when it arrives.
final postDetailProvider = FutureProvider.autoDispose
    .family<PostCardOut, String>((ref, postId) async {
      final card = await ref.watch(postRepositoryProvider).get(postId);
      if (ref.mounted) {
        ref.read(postCacheProvider.notifier).rememberFresh(card);
      }
      return card;
    }, retry: noRetry);

/// Top-level comments of a post with local insert and removal.
class CommentsPager extends CursorPager<CommentOut> {
  /// Creates the pager for [postId].
  CommentsPager(String postId)
    : super(
        fetcher: (ref) {
          final repo = ref.watch(postRepositoryProvider);
          return (cursor) => repo.comments(postId, cursor: cursor);
        },
        idOf: (comment) => comment.id,
      );

  /// Appends a new top-level comment (comments are oldest first). When
  /// more pages exist the comment appears once the list reaches its end.
  void append(CommentOut comment) {
    if (state.hasMore || state.items.any((c) => c.id == comment.id)) {
      return;
    }
    state = state.copyWith(items: [...state.items, comment]);
  }
}

/// The top-level comments of a post.
final commentsPagerProvider = NotifierProvider.autoDispose
    .family<CommentsPager, PagedState<CommentOut>, String>(CommentsPager.new);

/// All replies of one top-level comment, oldest first.
class RepliesController extends AsyncNotifier<List<CommentOut>> {
  /// Creates the controller for [commentId].
  RepliesController(this.commentId);

  /// The top-level comment.
  final String commentId;

  @override
  Future<List<CommentOut>> build() async {
    final repo = ref.watch(postRepositoryProvider);
    final items = <CommentOut>[];
    String? cursor;
    for (var page = 0; page < 10; page++) {
      final CursorPage<CommentOut> result = await repo.replies(
        commentId,
        cursor: cursor,
        limit: 50,
      );
      items.addAll(result.items);
      cursor = result.nextCursor;
      if (cursor == null) {
        break;
      }
    }
    return items;
  }

  /// Adds a reply created by the user.
  void add(CommentOut reply) {
    final current = state.value;
    if (current == null || current.any((c) => c.id == reply.id)) {
      return;
    }
    state = AsyncData([...current, reply]);
  }

  /// Removes a deleted reply.
  void remove(String replyId) {
    final current = state.value;
    if (current == null) {
      return;
    }
    state = AsyncData([
      for (final c in current)
        if (c.id != replyId) c,
    ]);
  }
}

/// Replies of a top-level comment.
final repliesProvider = AsyncNotifierProvider.autoDispose
    .family<RepliesController, List<CommentOut>, String>(
      RepliesController.new,
      retry: noRetry,
    );

/// Holds a value per screen (expanded threads, the reply target).
class ValueHolder<T> extends Notifier<T> {
  /// Creates the holder with [initial].
  ValueHolder(this.initial);

  /// The initial value.
  final T initial;

  @override
  T build() => initial;

  /// Replaces the value.
  void set(T value) => state = value;
}

/// The comment the composer of a post replies to (`null`: new top-level
/// comment).
final replyTargetProvider = NotifierProvider.autoDispose
    .family<ValueHolder<CommentOut?>, CommentOut?, String>(
      (postId) => ValueHolder<CommentOut?>(null),
    );

/// Top-level comment ids whose replies are shown, per post.
final expandedThreadsProvider = NotifierProvider.autoDispose
    .family<ValueHolder<Set<String>>, Set<String>, String>(
      (postId) => ValueHolder<Set<String>>(const {}),
    );
