/// Posts, likes, bookmarks, comments and saved items.
library;

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/posts/domain/post_models.dart';

/// The social content API of Phase 4 (API_NOTES_PHASE4.md section 4).
///
/// Errors are `ApiException`s: 404 when the post or comment is gone or not
/// visible, 422 `content_rejected` (moderation), 422 `invalid_parent` for a
/// reply to a reply, 409 `media_already_used` for a reused upload.
abstract interface class PostRepository {
  /// `POST /posts`. The answer can be `held` ("İncelemede").
  Future<PostCardOut> create(PostCreate body);

  /// `GET /posts/{post_id}`.
  Future<PostCardOut> get(String postId);

  /// `PATCH /posts/{post_id}`.
  Future<PostCardOut> update(String postId, PostUpdate update);

  /// `DELETE /posts/{post_id}` (idempotent).
  Future<void> delete(String postId);

  /// `PUT /posts/{post_id}/like`.
  Future<LikeStateOut> like(String postId);

  /// `DELETE /posts/{post_id}/like`.
  Future<void> unlike(String postId);

  /// `PUT /posts/{post_id}/bookmark`.
  Future<BookmarkStateOut> bookmark(String postId);

  /// `DELETE /posts/{post_id}/bookmark`.
  Future<void> unbookmark(String postId);

  /// `GET /posts/{post_id}/comments`: top-level comments, oldest first.
  Future<CursorPage<CommentOut>> comments(
    String postId, {
    String? cursor,
    int limit = 20,
  });

  /// `GET /comments/{comment_id}/replies`: replies, oldest first.
  Future<CursorPage<CommentOut>> replies(
    String commentId, {
    String? cursor,
    int limit = 20,
  });

  /// `POST /posts/{post_id}/comments`.
  Future<CommentOut> createComment(String postId, CommentCreate body);

  /// `DELETE /comments/{comment_id}`.
  Future<void> deleteComment(String commentId);

  /// `GET /me/saved`, newest first.
  Future<CursorPage<SavedItemOut>> saved({
    SavedKind kind = SavedKind.all,
    String? cursor,
    int limit = 20,
  });

  /// `DELETE /me/saved/{bookmark_id}`.
  Future<void> deleteSaved(String bookmarkId);

  /// `GET /users/{user_id}/posts`, newest first.
  Future<CursorPage<PostCardOut>> userPosts(
    String userId, {
    PostKind? kind,
    String? cursor,
    int limit = 20,
  });
}
