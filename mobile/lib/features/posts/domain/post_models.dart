/// Post, comment, like, bookmark and saved-item DTOs (Phase 4 social API).
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/user.dart';

/// `PostKind`.
enum PostKind {
  observation('observation'),
  photo('photo'),
  note('note'),
  unknown('');

  const PostKind(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static PostKind fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `ContentStatus`: moderation state of a post or comment.
enum ContentStatus {
  published('published'),
  held('held'),
  removed('removed'),
  unknown('');

  const ContentStatus(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static ContentStatus fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// Who may see a new or edited post (`PostCreate.visibility`).
enum PostVisibility {
  public('public'),
  followers('followers');

  const PostVisibility(this.wire);

  /// JSON value.
  final String wire;
}

/// `PostOut`: a post with counters and the viewer's like/bookmark state.
final class PostOut {
  /// Creates a post.
  const PostOut({
    required this.id,
    required this.kind,
    required this.createdAt,
    required this.editedAt,
    required this.visibility,
    required this.body,
    required this.likeCount,
    required this.commentCount,
    required this.bookmarkCount,
    required this.likedByMe,
    required this.bookmarkedByMe,
    required this.status,
    required this.moderationReason,
  });

  /// Parses a `PostOut` document.
  factory PostOut.fromJson(Map<String, Object?> json) => PostOut(
    id: json.str('id'),
    kind: PostKind.fromWire(json.strOrNull('kind')),
    createdAt: json.time('created_at'),
    editedAt: json.timeOrNull('edited_at'),
    visibility: ContentVisibility.fromWire(json.strOrNull('visibility')),
    body: json.strOrNull('body'),
    likeCount: json.integer('like_count'),
    commentCount: json.integer('comment_count'),
    bookmarkCount: json.integer('bookmark_count'),
    likedByMe: json.boolean('liked_by_me'),
    bookmarkedByMe: json.boolean('bookmarked_by_me'),
    status: json['status'] == null
        ? null
        : ContentStatus.fromWire(json.strOrNull('status')),
    moderationReason: json.strOrNull('moderation_reason'),
  );

  /// `id`.
  final String id;

  /// `kind`.
  final PostKind kind;

  /// `created_at`.
  final DateTime createdAt;

  /// `edited_at`.
  final DateTime? editedAt;

  /// `visibility`.
  final ContentVisibility visibility;

  /// `body`: caption of a photo post, text of a note.
  final String? body;

  /// `like_count`.
  final int likeCount;

  /// `comment_count`.
  final int commentCount;

  /// `bookmark_count`.
  final int bookmarkCount;

  /// `liked_by_me`.
  final bool likedByMe;

  /// `bookmarked_by_me`.
  final bool bookmarkedByMe;

  /// `status` (author only; `null` for other viewers).
  final ContentStatus? status;

  /// `moderation_reason` (author only).
  final String? moderationReason;

  /// Whether the post waits for a moderator ("İncelemede").
  bool get isHeld => status == ContentStatus.held;

  /// Whether a moderator removed the post.
  bool get isRemoved => status == ContentStatus.removed;

  /// A copy with some fields replaced.
  PostOut copyWith({
    DateTime? editedAt,
    ContentVisibility? visibility,
    String? body,
    bool clearBody = false,
    int? likeCount,
    int? commentCount,
    int? bookmarkCount,
    bool? likedByMe,
    bool? bookmarkedByMe,
  }) => PostOut(
    id: id,
    kind: kind,
    createdAt: createdAt,
    editedAt: editedAt ?? this.editedAt,
    visibility: visibility ?? this.visibility,
    body: clearBody ? null : (body ?? this.body),
    likeCount: likeCount ?? this.likeCount,
    commentCount: commentCount ?? this.commentCount,
    bookmarkCount: bookmarkCount ?? this.bookmarkCount,
    likedByMe: likedByMe ?? this.likedByMe,
    bookmarkedByMe: bookmarkedByMe ?? this.bookmarkedByMe,
    status: status,
    moderationReason: moderationReason,
  );

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'id': id,
    'kind': kind.wire,
    'created_at': utcIso(createdAt),
    'edited_at': editedAt == null ? null : utcIso(editedAt!),
    'visibility': visibility.wire,
    'body': body,
    'like_count': likeCount,
    'comment_count': commentCount,
    'bookmark_count': bookmarkCount,
    'liked_by_me': likedByMe,
    'bookmarked_by_me': bookmarkedByMe,
    'status': status?.wire,
    'moderation_reason': moderationReason,
  };
}

/// `PostMediaOut`: one photo of a photo post (presigned URLs).
final class PostMediaOut {
  /// Creates a photo.
  const PostMediaOut({
    required this.position,
    required this.thumbUrl,
    required this.displayUrl,
    required this.width,
    required this.height,
    required this.expiresAt,
  });

  /// Parses a `PostMediaOut` document.
  factory PostMediaOut.fromJson(Map<String, Object?> json) => PostMediaOut(
    position: json.integer('position'),
    thumbUrl: json.strOrNull('thumb_url'),
    displayUrl: json.strOrNull('display_url'),
    width: json.integerOrNull('width'),
    height: json.integerOrNull('height'),
    expiresAt: json.timeOrNull('expires_at'),
  );

  /// `position`.
  final int position;

  /// `thumb_url`.
  final String? thumbUrl;

  /// `display_url`.
  final String? displayUrl;

  /// `width`.
  final int? width;

  /// `height`.
  final int? height;

  /// `expires_at` of the presigned URLs.
  final DateTime? expiresAt;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'position': position,
    'thumb_url': thumbUrl,
    'display_url': displayUrl,
    'width': width,
    'height': height,
    'expires_at': expiresAt == null ? null : utcIso(expiresAt!),
  };
}

/// `PostObservationOut`: the verified observation an observation post
/// shares (public location only).
final class PostObservationOut {
  /// Creates the shared observation.
  const PostObservationOut({
    required this.id,
    required this.species,
    required this.categoryCode,
    required this.observedAt,
    required this.verifiedAt,
    required this.media,
    required this.location,
  });

  /// Parses a `PostObservationOut` document.
  factory PostObservationOut.fromJson(Map<String, Object?> json) =>
      PostObservationOut(
        id: json.str('id'),
        species: json['species'] == null
            ? null
            : ObservationSpeciesOut.fromJson(json.obj('species')),
        categoryCode: json.strOrNull('category_code'),
        observedAt: json.time('observed_at'),
        verifiedAt: json.timeOrNull('verified_at'),
        media: ObservationMediaOut.fromJson(json.obj('media')),
        location: ObservationLocationOut.fromJson(json.obj('location')),
      );

  /// `id` of the observation.
  final String id;

  /// `species`.
  final ObservationSpeciesOut? species;

  /// `category_code`.
  final String? categoryCode;

  /// `observed_at`.
  final DateTime observedAt;

  /// `verified_at`.
  final DateTime? verifiedAt;

  /// `media`.
  final ObservationMediaOut media;

  /// `location`.
  final ObservationLocationOut location;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'id': id,
    'species': species?.toJson(),
    'category_code': categoryCode,
    'observed_at': utcIso(observedAt),
    'verified_at': verifiedAt == null ? null : utcIso(verifiedAt!),
    'media': media.toJson(),
    'location': location.toJson(),
  };
}

/// `PostCardOut` (and the identical `FeedItemOut`): a post as lists render
/// it.
final class PostCardOut {
  /// Creates a card.
  const PostCardOut({
    required this.post,
    required this.author,
    required this.observation,
    required this.media,
  });

  /// Parses a `PostCardOut` or `FeedItemOut` document.
  factory PostCardOut.fromJson(Map<String, Object?> json) => PostCardOut(
    post: PostOut.fromJson(json.obj('post')),
    author: PublicUserOut.fromJsonOrNull(json['author']),
    observation: json['observation'] == null
        ? null
        : PostObservationOut.fromJson(json.obj('observation')),
    media: json['media'] == null
        ? const []
        : json.list('media', PostMediaOut.fromJson),
  );

  /// `post`.
  final PostOut post;

  /// `author` (`null` for unavailable accounts).
  final PublicUserOut? author;

  /// `observation` (observation posts only).
  final PostObservationOut? observation;

  /// `media` (photo posts only), in display order.
  final List<PostMediaOut> media;

  /// The post id.
  String get id => post.id;

  /// A copy with [post] replaced.
  PostCardOut withPost(PostOut post) => PostCardOut(
    post: post,
    author: author,
    observation: observation,
    media: media,
  );

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'post': post.toJson(),
    'author': author?.toJson(),
    'observation': observation?.toJson(),
    'media': [for (final m in media) m.toJson()],
  };
}

/// `PostCreate` body of `POST /posts`.
final class PostCreate {
  /// A photo post with 1-4 uploaded photos and an optional caption.
  const PostCreate.photo({
    required List<String> this.mediaIds,
    this.body,
    this.visibility = PostVisibility.public,
  }) : kind = PostKind.photo;

  /// A note (text only).
  const PostCreate.note({
    required String this.body,
    this.visibility = PostVisibility.public,
  }) : kind = PostKind.note,
       mediaIds = null;

  /// `kind` (`photo` or `note`).
  final PostKind kind;

  /// `media_ids` (photo posts).
  final List<String>? mediaIds;

  /// `body`.
  final String? body;

  /// `visibility`.
  final PostVisibility visibility;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'kind': kind.wire,
    if (mediaIds != null) 'media_ids': mediaIds,
    if (body != null) 'body': body,
    'visibility': visibility.wire,
  };
}

/// `PostUpdate` body of `PATCH /posts/{post_id}` (at least one field).
final class PostUpdate {
  /// Creates the update. [setBody] sends `body` (a `null` [body] clears a
  /// caption).
  const PostUpdate({this.setBody = false, this.body, this.visibility});

  /// Whether `body` is part of the update.
  final bool setBody;

  /// New `body`.
  final String? body;

  /// New `visibility`.
  final PostVisibility? visibility;

  /// Whether the update changes nothing (422 `empty_update`).
  bool get isEmpty => !setBody && visibility == null;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    if (setBody) 'body': body,
    if (visibility != null) 'visibility': visibility!.wire,
  };
}

/// `LikeStateOut`.
final class LikeStateOut {
  /// Creates the state.
  const LikeStateOut({required this.liked, required this.likeCount});

  /// Parses a `LikeStateOut` document.
  factory LikeStateOut.fromJson(Map<String, Object?> json) => LikeStateOut(
    liked: json.boolean('liked'),
    likeCount: json.integer('like_count'),
  );

  /// `liked`.
  final bool liked;

  /// `like_count`.
  final int likeCount;

  /// The JSON document.
  Map<String, Object?> toJson() => {'liked': liked, 'like_count': likeCount};
}

/// `BookmarkStateOut`.
final class BookmarkStateOut {
  /// Creates the state.
  const BookmarkStateOut({
    required this.bookmarked,
    required this.bookmarkCount,
  });

  /// Parses a `BookmarkStateOut` document.
  factory BookmarkStateOut.fromJson(Map<String, Object?> json) =>
      BookmarkStateOut(
        bookmarked: json.boolean('bookmarked'),
        bookmarkCount: json.integer('bookmark_count'),
      );

  /// `bookmarked`.
  final bool bookmarked;

  /// `bookmark_count`.
  final int bookmarkCount;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'bookmarked': bookmarked,
    'bookmark_count': bookmarkCount,
  };
}

/// `CommentOut`.
final class CommentOut {
  /// Creates a comment.
  const CommentOut({
    required this.id,
    required this.postId,
    required this.parentId,
    required this.author,
    required this.body,
    required this.createdAt,
    required this.replyCount,
    required this.status,
    required this.canDelete,
  });

  /// Parses a `CommentOut` document.
  factory CommentOut.fromJson(Map<String, Object?> json) => CommentOut(
    id: json.str('id'),
    postId: json.str('post_id'),
    parentId: json.strOrNull('parent_id'),
    author: PublicUserOut.fromJsonOrNull(json['author']),
    body: json.str('body'),
    createdAt: json.time('created_at'),
    replyCount: json.integerOrNull('reply_count'),
    status: json['status'] == null
        ? null
        : ContentStatus.fromWire(json.strOrNull('status')),
    canDelete: json.boolean('can_delete'),
  );

  /// `id`.
  final String id;

  /// `post_id`.
  final String postId;

  /// `parent_id` (`null` for top-level comments).
  final String? parentId;

  /// `author`.
  final PublicUserOut? author;

  /// `body`.
  final String body;

  /// `created_at`.
  final DateTime createdAt;

  /// `reply_count` (top-level comments only).
  final int? replyCount;

  /// `status` (the caller's own comments only).
  final ContentStatus? status;

  /// `can_delete`.
  final bool canDelete;

  /// Whether this is a top-level comment.
  bool get isTopLevel => parentId == null;

  /// A copy with a new [replyCount].
  CommentOut withReplyCount(int replyCount) => CommentOut(
    id: id,
    postId: postId,
    parentId: parentId,
    author: author,
    body: body,
    createdAt: createdAt,
    replyCount: replyCount,
    status: status,
    canDelete: canDelete,
  );

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'id': id,
    'post_id': postId,
    'parent_id': parentId,
    'author': author?.toJson(),
    'body': body,
    'created_at': utcIso(createdAt),
    'reply_count': replyCount,
    'status': status?.wire,
    'can_delete': canDelete,
  };
}

/// `CommentCreate` body of `POST /posts/{post_id}/comments`.
final class CommentCreate {
  /// Creates the body; [parentId] must be a top-level comment.
  const CommentCreate({required this.body, this.parentId});

  /// `body` (1-2000 characters).
  final String body;

  /// `parent_id`.
  final String? parentId;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'body': body,
    if (parentId != null) 'parent_id': parentId,
  };
}

/// `kind` filter of `GET /me/saved`.
enum SavedKind {
  all('all'),
  post('post'),
  species('species'),
  unknown('');

  const SavedKind(this.wire);

  /// JSON value.
  final String wire;

  /// Parses a response value.
  static SavedKind fromWire(String? wire) =>
      enumByWire(values, wire, (v) => v.wire, unknown);
}

/// `SavedSpeciesOut`: a saved encyclopedia card.
final class SavedSpeciesOut {
  /// Creates the card.
  const SavedSpeciesOut({
    required this.id,
    required this.scientificName,
    required this.commonNameTr,
    required this.commonNameEn,
    required this.categoryCode,
    required this.isEndemic,
    required this.isProtected,
    required this.coverUrl,
  });

  /// Parses a `SavedSpeciesOut` document.
  factory SavedSpeciesOut.fromJson(Map<String, Object?> json) =>
      SavedSpeciesOut(
        id: json.str('id'),
        scientificName: json.str('scientific_name'),
        commonNameTr: json.strOrNull('common_name_tr'),
        commonNameEn: json.strOrNull('common_name_en'),
        categoryCode: json.str('category_code'),
        isEndemic: json.boolean('is_endemic'),
        isProtected: json.boolean('is_protected'),
        coverUrl: json.strOrNull('cover_url'),
      );

  /// `id` of the species.
  final String id;

  /// `scientific_name`.
  final String scientificName;

  /// `common_name_tr`.
  final String? commonNameTr;

  /// `common_name_en`.
  final String? commonNameEn;

  /// `category_code`.
  final String categoryCode;

  /// `is_endemic`.
  final bool isEndemic;

  /// `is_protected`.
  final bool isProtected;

  /// `cover_url`.
  final String? coverUrl;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'id': id,
    'scientific_name': scientificName,
    'common_name_tr': commonNameTr,
    'common_name_en': commonNameEn,
    'category_code': categoryCode,
    'is_endemic': isEndemic,
    'is_protected': isProtected,
    'cover_url': coverUrl,
  };
}

/// `SavedItemOut`: one saved post or species card.
final class SavedItemOut {
  /// Creates the item.
  const SavedItemOut({
    required this.id,
    required this.kind,
    required this.savedAt,
    required this.available,
    required this.post,
    required this.species,
  });

  /// Parses a `SavedItemOut` document.
  factory SavedItemOut.fromJson(Map<String, Object?> json) => SavedItemOut(
    id: json.str('id'),
    kind: SavedKind.fromWire(json.strOrNull('kind')),
    savedAt: json.time('saved_at'),
    available: json.boolean('available'),
    post: json['post'] == null ? null : PostCardOut.fromJson(json.obj('post')),
    species: json['species'] == null
        ? null
        : SavedSpeciesOut.fromJson(json.obj('species')),
  );

  /// `id`: the bookmark id (`DELETE /me/saved/{bookmark_id}`).
  final String id;

  /// `kind` (`post` or `species`).
  final SavedKind kind;

  /// `saved_at`.
  final DateTime savedAt;

  /// `available`: false when the target is no longer visible.
  final bool available;

  /// `post`.
  final PostCardOut? post;

  /// `species`.
  final SavedSpeciesOut? species;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'id': id,
    'kind': kind.wire,
    'saved_at': utcIso(savedAt),
    'available': available,
    'post': post?.toJson(),
    'species': species?.toJson(),
  };
}
