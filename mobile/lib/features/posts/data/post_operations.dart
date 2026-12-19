/// API operations of posts, likes, bookmarks, comments and saved items.
library;

import 'package:circuif/core/api/api_operation.dart';

/// `/posts`, `/comments`, `/me/saved` and `/users/{user_id}/posts`
/// operations.
abstract final class PostOperations {
  /// `POST /posts`.
  static const ApiOperation create = ApiOperation(
    'posts.create',
    'POST',
    '/posts',
  );

  /// `GET /posts/{post_id}`.
  static const ApiOperation get = ApiOperation(
    'posts.get',
    'GET',
    '/posts/{post_id}',
  );

  /// `PATCH /posts/{post_id}`.
  static const ApiOperation update = ApiOperation(
    'posts.update',
    'PATCH',
    '/posts/{post_id}',
  );

  /// `DELETE /posts/{post_id}`.
  static const ApiOperation delete = ApiOperation(
    'posts.delete',
    'DELETE',
    '/posts/{post_id}',
  );

  /// `PUT /posts/{post_id}/like`.
  static const ApiOperation like = ApiOperation(
    'posts.like',
    'PUT',
    '/posts/{post_id}/like',
  );

  /// `DELETE /posts/{post_id}/like`.
  static const ApiOperation unlike = ApiOperation(
    'posts.unlike',
    'DELETE',
    '/posts/{post_id}/like',
  );

  /// `PUT /posts/{post_id}/bookmark`.
  static const ApiOperation bookmark = ApiOperation(
    'posts.bookmark',
    'PUT',
    '/posts/{post_id}/bookmark',
  );

  /// `DELETE /posts/{post_id}/bookmark`.
  static const ApiOperation unbookmark = ApiOperation(
    'posts.unbookmark',
    'DELETE',
    '/posts/{post_id}/bookmark',
  );

  /// `GET /posts/{post_id}/comments` (top-level comments, oldest first).
  static const ApiOperation comments = ApiOperation(
    'posts.comments',
    'GET',
    '/posts/{post_id}/comments',
  );

  /// `POST /posts/{post_id}/comments`.
  static const ApiOperation createComment = ApiOperation(
    'posts.createComment',
    'POST',
    '/posts/{post_id}/comments',
  );

  /// `GET /comments/{comment_id}/replies` (oldest first).
  static const ApiOperation replies = ApiOperation(
    'comments.replies',
    'GET',
    '/comments/{comment_id}/replies',
  );

  /// `DELETE /comments/{comment_id}`.
  static const ApiOperation deleteComment = ApiOperation(
    'comments.delete',
    'DELETE',
    '/comments/{comment_id}',
  );

  /// `GET /me/saved`.
  static const ApiOperation saved = ApiOperation(
    'saved.list',
    'GET',
    '/me/saved',
  );

  /// `DELETE /me/saved/{bookmark_id}`.
  static const ApiOperation deleteSaved = ApiOperation(
    'saved.delete',
    'DELETE',
    '/me/saved/{bookmark_id}',
  );

  /// `GET /users/{user_id}/posts`.
  static const ApiOperation userPosts = ApiOperation(
    'posts.ofUser',
    'GET',
    '/users/{user_id}/posts',
  );
}
