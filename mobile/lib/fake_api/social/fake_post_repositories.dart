/// Fake [PostRepository] and [FeedRepository] on [FakeSocialStore].
library;

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_paging.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/feed/data/feed_operations.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/posts/data/post_operations.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/domain/post_repository.dart';

/// [FeedRepository] answering from the fake world.
final class FakeFeedRepository implements FeedRepository {
  /// Creates the repository.
  FakeFeedRepository(this._store, this._gate);

  final FakeSocialStore _store;
  final AccessTokenGate _gate;

  FakeBackend get _backend => _store.backend;

  @override
  Future<CursorPage<PostCardOut>> page(
    FeedTab tab, {
    String? cursor,
    int limit = 20,
    NearCell? near,
  }) => _gate.authorized((token) async {
    final op = tab == FeedTab.home
        ? FeedOperations.home
        : FeedOperations.explore;
    await _backend.call(op.id);
    final user = _backend.userForToken(token);
    final page = fakePage(
      _store.feed(tab, user.id),
      scope: '${op.id}|${user.id}',
      cursor: cursor,
      limit: limit,
    );
    return CursorPage(
      items: [for (final p in page.items) _store.card(p, user.id)],
      nextCursor: page.nextCursor,
    );
  });
}

/// [PostRepository] answering from the fake world.
final class FakePostRepository implements PostRepository {
  /// Creates the repository.
  FakePostRepository(this._store, this._gate);

  final FakeSocialStore _store;
  final AccessTokenGate _gate;

  FakeBackend get _backend => _store.backend;

  @override
  Future<PostCardOut> create(PostCreate body) =>
      _gate.authorized((token) async {
        await _backend.call(PostOperations.create.id);
        final user = _backend.userForToken(token);
        final (post, _) = _store.createPost(user, body);
        return _store.card(post, user.id);
      });

  @override
  Future<PostCardOut> get(String postId) => _gate.authorized((token) async {
    await _backend.call(PostOperations.get.id);
    final user = _backend.userForToken(token);
    return _store.card(_store.requireVisiblePost(postId, user.id), user.id);
  });

  @override
  Future<PostCardOut> update(String postId, PostUpdate update) =>
      _gate.authorized((token) async {
        await _backend.call(PostOperations.update.id);
        final user = _backend.userForToken(token);
        return _store.card(_store.updatePost(user, postId, update), user.id);
      });

  @override
  Future<void> delete(String postId) => _gate.authorized((token) async {
    await _backend.call(PostOperations.delete.id);
    _store.deletePost(_backend.userForToken(token), postId);
  });

  @override
  Future<LikeStateOut> like(String postId) => _gate.authorized((token) async {
    await _backend.call(PostOperations.like.id);
    final post = _store.setLike(
      _backend.userForToken(token),
      postId,
      liked: true,
    );
    return LikeStateOut(liked: true, likeCount: post.likes.length);
  });

  @override
  Future<void> unlike(String postId) => _gate.authorized((token) async {
    await _backend.call(PostOperations.unlike.id);
    _store.setLike(_backend.userForToken(token), postId, liked: false);
  });

  @override
  Future<BookmarkStateOut> bookmark(String postId) =>
      _gate.authorized((token) async {
        await _backend.call(PostOperations.bookmark.id);
        final post = _store.setBookmark(
          _backend.userForToken(token),
          postId,
          bookmarked: true,
        );
        return BookmarkStateOut(
          bookmarked: true,
          bookmarkCount: post.bookmarks.length,
        );
      });

  @override
  Future<void> unbookmark(String postId) => _gate.authorized((token) async {
    await _backend.call(PostOperations.unbookmark.id);
    _store.setBookmark(_backend.userForToken(token), postId, bookmarked: false);
  });

  @override
  Future<CursorPage<CommentOut>> comments(
    String postId, {
    String? cursor,
    int limit = 20,
  }) => _gate.authorized((token) async {
    await _backend.call(PostOperations.comments.id);
    final user = _backend.userForToken(token);
    _store.requireVisiblePost(postId, user.id);
    final page = fakePage(
      _store.topLevelComments(postId),
      scope: 'comments|$postId',
      cursor: cursor,
      limit: limit,
    );
    return CursorPage(
      items: [for (final c in page.items) _store.commentOut(c, user.id)],
      nextCursor: page.nextCursor,
    );
  });

  @override
  Future<CursorPage<CommentOut>> replies(
    String commentId, {
    String? cursor,
    int limit = 20,
  }) => _gate.authorized((token) async {
    await _backend.call(PostOperations.replies.id);
    final user = _backend.userForToken(token);
    final page = fakePage(
      _store.repliesOf(commentId, user.id),
      scope: 'replies|$commentId',
      cursor: cursor,
      limit: limit,
    );
    return CursorPage(
      items: [for (final c in page.items) _store.commentOut(c, user.id)],
      nextCursor: page.nextCursor,
    );
  });

  @override
  Future<CommentOut> createComment(String postId, CommentCreate body) =>
      _gate.authorized((token) async {
        await _backend.call(PostOperations.createComment.id);
        final user = _backend.userForToken(token);
        return _store.commentOut(
          _store.createComment(user, postId, body),
          user.id,
        );
      });

  @override
  Future<void> deleteComment(String commentId) =>
      _gate.authorized((token) async {
        await _backend.call(PostOperations.deleteComment.id);
        _store.deleteComment(_backend.userForToken(token), commentId);
      });

  @override
  Future<CursorPage<SavedItemOut>> saved({
    SavedKind kind = SavedKind.all,
    String? cursor,
    int limit = 20,
  }) => _gate.authorized((token) async {
    await _backend.call(PostOperations.saved.id);
    final user = _backend.userForToken(token);
    return fakePage(
      _store.saved(user, kind),
      scope: 'saved|${user.id}|${kind.wire}',
      cursor: cursor,
      limit: limit,
    );
  });

  @override
  Future<void> deleteSaved(String bookmarkId) =>
      _gate.authorized((token) async {
        await _backend.call(PostOperations.deleteSaved.id);
        _store.deleteSaved(_backend.userForToken(token), bookmarkId);
      });

  @override
  Future<CursorPage<PostCardOut>> userPosts(
    String userId, {
    PostKind? kind,
    String? cursor,
    int limit = 20,
  }) => _gate.authorized((token) async {
    await _backend.call(PostOperations.userPosts.id);
    final user = _backend.userForToken(token);
    _backend.requireUserById(userId);
    final page = fakePage(
      _store.postsOf(userId, user.id, kind: kind),
      scope: 'user-posts|$userId|${kind?.wire}',
      cursor: cursor,
      limit: limit,
    );
    return CursorPage(
      items: [for (final p in page.items) _store.card(p, user.id)],
      nextCursor: page.nextCursor,
    );
  });
}
