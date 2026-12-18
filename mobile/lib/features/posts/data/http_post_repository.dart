/// HTTP implementation of [PostRepository].
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/posts/data/post_operations.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/domain/post_repository.dart';

/// [PostRepository] over [ApiClient].
final class HttpPostRepository implements PostRepository {
  /// Creates the repository.
  HttpPostRepository(this._client);

  final ApiClient _client;

  Map<String, String> _post(String postId) => {'post_id': postId};

  @override
  Future<PostCardOut> create(PostCreate body) async => PostCardOut.fromJson(
    // Re-sending the same photo list answers 200 with the same post, so a
    // photo post is safe to retry; a note is not.
    await _client.sendJson(
      PostOperations.create,
      body: body.toJson(),
      retryable: body.kind == PostKind.photo,
    ),
  );

  @override
  Future<PostCardOut> get(String postId) async => PostCardOut.fromJson(
    await _client.getJson(PostOperations.get, path: _post(postId)),
  );

  @override
  Future<PostCardOut> update(String postId, PostUpdate update) async =>
      PostCardOut.fromJson(
        await _client.sendJson(
          PostOperations.update,
          path: _post(postId),
          body: update.toJson(),
        ),
      );

  @override
  Future<void> delete(String postId) =>
      _client.sendVoid(PostOperations.delete, path: _post(postId));

  @override
  Future<LikeStateOut> like(String postId) async => LikeStateOut.fromJson(
    await _client.sendJson(PostOperations.like, path: _post(postId)),
  );

  @override
  Future<void> unlike(String postId) =>
      _client.sendVoid(PostOperations.unlike, path: _post(postId));

  @override
  Future<BookmarkStateOut> bookmark(String postId) async =>
      BookmarkStateOut.fromJson(
        await _client.sendJson(PostOperations.bookmark, path: _post(postId)),
      );

  @override
  Future<void> unbookmark(String postId) =>
      _client.sendVoid(PostOperations.unbookmark, path: _post(postId));

  @override
  Future<CursorPage<CommentOut>> comments(
    String postId, {
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      PostOperations.comments,
      path: _post(postId),
      query: {'cursor': cursor, 'limit': limit},
    ),
    CommentOut.fromJson,
  );

  @override
  Future<CursorPage<CommentOut>> replies(
    String commentId, {
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      PostOperations.replies,
      path: {'comment_id': commentId},
      query: {'cursor': cursor, 'limit': limit},
    ),
    CommentOut.fromJson,
  );

  @override
  Future<CommentOut> createComment(String postId, CommentCreate body) async =>
      CommentOut.fromJson(
        await _client.sendJson(
          PostOperations.createComment,
          path: _post(postId),
          body: body.toJson(),
        ),
      );

  @override
  Future<void> deleteComment(String commentId) => _client.sendVoid(
    PostOperations.deleteComment,
    path: {'comment_id': commentId},
  );

  @override
  Future<CursorPage<SavedItemOut>> saved({
    SavedKind kind = SavedKind.all,
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      PostOperations.saved,
      query: {'kind': kind.wire, 'cursor': cursor, 'limit': limit},
    ),
    SavedItemOut.fromJson,
  );

  @override
  Future<void> deleteSaved(String bookmarkId) => _client.sendVoid(
    PostOperations.deleteSaved,
    path: {'bookmark_id': bookmarkId},
  );

  @override
  Future<CursorPage<PostCardOut>> userPosts(
    String userId, {
    PostKind? kind,
    String? cursor,
    int limit = 20,
  }) async => CursorPage.fromJson(
    await _client.getJson(
      PostOperations.userPosts,
      path: {'user_id': userId},
      query: {'kind': kind?.wire, 'cursor': cursor, 'limit': limit},
    ),
    PostCardOut.fromJson,
  );
}
