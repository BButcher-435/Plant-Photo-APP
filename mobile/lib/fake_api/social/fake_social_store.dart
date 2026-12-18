/// Fake state of posts, comments, likes, bookmarks and feeds.
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_records.dart';
import 'package:circuif/fake_api/fixtures/world_seed.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/posts/domain/post_models.dart';

/// A bookmark of a post or species card.
final class FakeBookmark {
  /// Creates a bookmark.
  FakeBookmark(this.id, this.savedAt);

  /// Bookmark id (`SavedItemOut.id`).
  final String id;

  /// `saved_at`.
  final DateTime savedAt;
}

/// A fake post.
final class FakePost {
  /// Creates a post.
  FakePost({
    required this.id,
    required this.authorId,
    required this.kind,
    required this.createdAt,
    required this.visibility,
    required this.body,
    this.status = ContentStatus.published,
    this.observationId,
    this.mediaUrls = const [],
    this.moderationReason,
  });

  /// `id`.
  final String id;

  /// Author user id.
  final String authorId;

  /// `kind`.
  final PostKind kind;

  /// `created_at`.
  final DateTime createdAt;

  /// `edited_at`.
  DateTime? editedAt;

  /// `visibility` (`public` or `followers`).
  ContentVisibility visibility;

  /// `body`.
  String? body;

  /// Moderation `status`.
  ContentStatus status;

  /// `moderation_reason`.
  String? moderationReason;

  /// Shared observation (observation posts).
  final String? observationId;

  /// Published photo URLs (photo posts), in order.
  final List<String> mediaUrls;

  /// User ids that like the post.
  final Set<String> likes = {};

  /// Bookmarks by user id.
  final Map<String, FakeBookmark> bookmarks = {};

  /// Deleted by its author.
  bool deleted = false;
}

/// A fake comment.
final class FakeComment {
  /// Creates a comment.
  FakeComment({
    required this.id,
    required this.postId,
    required this.parentId,
    required this.authorId,
    required this.body,
    required this.createdAt,
  });

  /// `id`.
  final String id;

  /// `post_id`.
  final String postId;

  /// `parent_id`.
  final String? parentId;

  /// Author user id.
  final String authorId;

  /// `body`.
  final String body;

  /// `created_at`.
  final DateTime createdAt;

  /// Deleted.
  bool deleted = false;
}

/// The social part of the fake world, attached to one [FakeBackend].
///
/// Server rules it enforces: posts of inactive authors and posts of
/// observations that are no longer public disappear; `held` and `removed`
/// posts are visible to their author only; comments have two levels
/// (`invalid_parent` for a reply to a reply); likes and bookmarks are
/// idempotent set-states; texts with links are held for moderation and
/// texts with banned words are rejected (`content_rejected`). Observations
/// that become verified and public get an observation post.
///
/// Fake simplification: without a follow graph the home feed shows every
/// visible post, and `followers` posts are visible to their author only.
final class FakeSocialStore {
  FakeSocialStore._(this.backend) {
    _seed();
    backend
      ..addResetListener(_reset)
      ..statusListeners.add(_onObservationStatus);
  }

  /// The store of [backend] (created on first use).
  static FakeSocialStore of(FakeBackend backend) =>
      _stores[backend] ??= FakeSocialStore._(backend);

  static final Expando<FakeSocialStore> _stores = Expando();

  /// The core fake world.
  final FakeBackend backend;

  /// Posts by id, oldest first.
  final Map<String, FakePost> posts = {};

  /// Comments by id, oldest first.
  final Map<String, FakeComment> comments = {};

  final Map<String, String> _postByObservation = {};
  final Map<String, String> _postByMediaList = {};
  final Map<String, FakeBookmark> _speciesBookmarkIds = {};

  /// Words that make a text `content_rejected` (rule `spam`).
  static const Set<String> rejectedWords = {'kumar', 'bahis'};

  /// Longest post body.
  static const int maxPostBody = 5000;

  /// Longest comment body.
  static const int maxCommentBody = 2000;

  // ---------------------------------------------------------------- seed

  void _reset() {
    posts.clear();
    comments.clear();
    _postByObservation.clear();
    _postByMediaList.clear();
    _speciesBookmarkIds.clear();
    _seed();
  }

  void _seed() {
    final ids = backend.userIdsByKey;
    final demo = ids['demo']!;
    final expert = ids['expert']!;
    final elif = ids['elif']!;
    final can = ids['can']!;
    final now = backend.now;

    final observationPosts = <FakePost>[];
    final verified = backend.observations.values.where(_isShareable).toList()
      ..sort((a, b) => a.createdAt.compareTo(b.createdAt));
    for (final o in verified) {
      observationPosts.add(_createObservationPost(o));
    }

    FakePost add(
      String author,
      PostKind kind,
      Duration ago,
      String? body, {
      List<String> photos = const [],
      ContentStatus status = ContentStatus.published,
      String? reason,
    }) {
      final post = FakePost(
        id: backend.nextId(),
        authorId: author,
        kind: kind,
        createdAt: now.subtract(ago),
        visibility: ContentVisibility.public,
        body: body,
        status: status,
        moderationReason: reason,
        mediaUrls: [for (final p in photos) fixtureImageUrl(p)],
      );
      posts[post.id] = post;
      return post;
    }

    final fog = add(
      demo,
      PostKind.photo,
      const Duration(hours: 5),
      'Spil Dağı’nda sabah sisi. Zirveye çıkarken bulutların arasından ova göründü.',
      photos: const ['post_1', 'post_2'],
    );
    final walk = add(
      elif,
      PostKind.note,
      const Duration(hours: 9),
      'Bu hafta sonu Mogan Gölü çevresinde kuş gözlemi yürüyüşü yapacağız. Katılmak isteyen var mı?',
    );
    final meadow = add(
      expert,
      PostKind.photo,
      const Duration(days: 1, hours: 2),
      'Ege’de bahar: kekik ve adaçayı aynı yamaçta.',
      photos: const ['post_3'],
    );
    final tip = add(
      expert,
      PostKind.note,
      const Duration(days: 2),
      'Fotoğraf çekerken bitkinin yaprağını ve çiçeğini ayrı karelerde göstermek tür tanımını çok kolaylaştırıyor.',
    );
    final forest = add(
      can,
      PostKind.photo,
      const Duration(days: 3),
      null,
      photos: const ['post_4', 'post_5', 'post_6'],
    );
    final river = add(
      elif,
      PostKind.photo,
      const Duration(days: 4),
      'Dere kenarındaki çınarların altında serin bir mola.',
      photos: const ['post_7'],
    );
    add(
      demo,
      PostKind.note,
      const Duration(hours: 1),
      'Doğa yürüyüşü notlarımı paylaştım: https://ornek.example/notlar',
      status: ContentStatus.held,
    );

    void like(FakePost post, List<String> users) => post.likes.addAll(users);
    like(fog, [expert, elif, can]);
    like(walk, [demo, expert]);
    like(meadow, [demo, elif]);
    like(tip, [demo, elif, can]);
    like(forest, [elif]);
    like(river, [demo]);
    for (final (i, post) in observationPosts.indexed) {
      like(post, [
        if (i.isEven && post.authorId != demo) demo,
        if (i % 3 == 0 && post.authorId != expert) expert,
        if (post.authorId != elif) elif,
      ]);
    }
    meadow.bookmarks[demo] = FakeBookmark(
      backend.nextId(),
      now.subtract(const Duration(hours: 20)),
    );
    tip.bookmarks[demo] = FakeBookmark(
      backend.nextId(),
      now.subtract(const Duration(hours: 30)),
    );

    FakeComment comment(
      FakePost post,
      String author,
      Duration ago,
      String body, {
      FakeComment? parent,
    }) {
      final c = FakeComment(
        id: backend.nextId(),
        postId: post.id,
        parentId: parent?.id,
        authorId: author,
        body: body,
        createdAt: now.subtract(ago),
      );
      comments[c.id] = c;
      return c;
    }

    final c1 = comment(
      fog,
      expert,
      const Duration(hours: 4),
      'Muhteşem bir kare, renkler çok canlı!',
    );
    comment(
      fog,
      demo,
      const Duration(hours: 3, minutes: 30),
      'Teşekkürler! Gün doğumundan hemen sonraydı.',
      parent: c1,
    );
    comment(fog, elif, const Duration(hours: 3), 'Hangi patikadan çıktınız?');
    final c2 = comment(
      walk,
      demo,
      const Duration(hours: 8),
      'Ben gelirim, dürbünümü getireceğim.',
    );
    comment(
      walk,
      elif,
      const Duration(hours: 7),
      'Harika, sabah sekizde buluşuyoruz.',
      parent: c2,
    );
    comment(
      tip,
      can,
      const Duration(days: 1, hours: 20),
      'Çok faydalı bir ipucu, teşekkürler.',
    );
    if (observationPosts.isNotEmpty) {
      final first = observationPosts.last;
      final c3 = comment(
        first,
        expert,
        const Duration(hours: 6),
        'Tür tanımı doğru görünüyor, güzel gözlem.',
      );
      comment(
        first,
        elif,
        const Duration(hours: 5),
        'Bu yıl erken açmış.',
        parent: c3,
      );
    }
  }

  bool _isShareable(FakeObservation o) =>
      !o.deleted &&
      o.status == ObservationStatus.verified &&
      o.visibility == ContentVisibility.public &&
      (backend.users[o.ownerId]?.isActive ?? false);

  FakePost _createObservationPost(FakeObservation o) {
    final existing = _postByObservation[o.id];
    if (existing != null) {
      return posts[existing]!;
    }
    final post = FakePost(
      id: backend.nextId(),
      authorId: o.ownerId,
      kind: PostKind.observation,
      createdAt: o.verifiedAt ?? o.createdAt,
      visibility: ContentVisibility.public,
      body: o.note,
      observationId: o.id,
    );
    posts[post.id] = post;
    _postByObservation[o.id] = post.id;
    return post;
  }

  void _onObservationStatus(FakeObservation o, ObservationStatus previous) {
    if (_isShareable(o)) {
      _createObservationPost(o);
    }
  }

  // ---------------------------------------------------------------- reads

  /// Whether [viewerId] may see [post].
  bool canView(FakePost post, String viewerId) {
    if (post.deleted) {
      return false;
    }
    if (post.observationId != null) {
      final o = backend.observations[post.observationId];
      if (o == null || !_isShareable(o)) {
        return false;
      }
    }
    if (post.authorId == viewerId) {
      return true;
    }
    final author = backend.users[post.authorId];
    return (author?.isActive ?? false) &&
        post.status == ContentStatus.published &&
        post.visibility == ContentVisibility.public;
  }

  /// The post [postId] as [viewerId] may see it, else 404 `post_not_found`.
  FakePost requireVisiblePost(String postId, String viewerId) {
    final post = posts[postId];
    if (post == null || !canView(post, viewerId)) {
      throw const ProblemException(status: 404, code: 'post_not_found');
    }
    return post;
  }

  /// Number of live comments (both levels) of [postId].
  int commentCount(String postId) => comments.values
      .where((c) => c.postId == postId && !c.deleted && _parentAlive(c))
      .length;

  bool _parentAlive(FakeComment c) {
    if (c.parentId == null) {
      return true;
    }
    final parent = comments[c.parentId];
    return parent != null && !parent.deleted;
  }

  /// The `PostCardOut` of [post] for [viewerId].
  PostCardOut card(FakePost post, String viewerId) {
    final isAuthor = post.authorId == viewerId;
    final out = PostOut(
      id: post.id,
      kind: post.kind,
      createdAt: post.createdAt,
      editedAt: post.editedAt,
      visibility: post.visibility,
      body: post.body,
      likeCount: post.likes.length,
      commentCount: commentCount(post.id),
      bookmarkCount: post.bookmarks.length,
      likedByMe: post.likes.contains(viewerId),
      bookmarkedByMe: post.bookmarks.containsKey(viewerId),
      status: isAuthor ? post.status : null,
      moderationReason: isAuthor ? post.moderationReason : null,
    );
    PostObservationOut? observation;
    if (post.observationId != null) {
      final o = backend.observations[post.observationId]!;
      final full = ObservationOut.fromJson(backend.observationJson(o, null));
      observation = PostObservationOut(
        id: o.id,
        species: full.species,
        categoryCode: full.categoryCode,
        observedAt: full.observedAt,
        verifiedAt: full.verifiedAt,
        media: full.media,
        location: full.location,
      );
    }
    return PostCardOut(
      post: out,
      author: backend.publicUser(post.authorId),
      observation: observation,
      media: [
        for (final (i, url) in post.mediaUrls.indexed)
          PostMediaOut(
            position: i,
            thumbUrl: url,
            displayUrl: url,
            width: 480,
            height: 600,
            expiresAt: null,
          ),
      ],
    );
  }

  /// Posts of [tab] for [viewerId] in feed order.
  List<FakePost> feed(FeedTab tab, String viewerId) {
    final visible = posts.values.where((p) => canView(p, viewerId));
    switch (tab) {
      case FeedTab.home:
        return visible.toList()
          ..sort((a, b) => b.createdAt.compareTo(a.createdAt));
      case FeedTab.explore:
        int score(FakePost p) => p.likes.length * 2 + commentCount(p.id);
        return visible
            .where(
              (p) =>
                  p.authorId != viewerId && p.status == ContentStatus.published,
            )
            .toList()
          ..sort((a, b) {
            final byScore = score(b).compareTo(score(a));
            return byScore != 0 ? byScore : b.createdAt.compareTo(a.createdAt);
          });
    }
  }

  /// Posts of [userId] visible to [viewerId], newest first.
  List<FakePost> postsOf(String userId, String viewerId, {PostKind? kind}) =>
      posts.values
          .where(
            (p) =>
                p.authorId == userId &&
                canView(p, viewerId) &&
                (kind == null || p.kind == kind),
          )
          .toList()
        ..sort((a, b) => b.createdAt.compareTo(a.createdAt));

  // ---------------------------------------------------------------- writes

  /// Moderation of a text: rejected words throw 422 `content_rejected`,
  /// links hold the content for a moderator.
  ContentStatus moderate(String? text) {
    if (text == null) {
      return ContentStatus.published;
    }
    final lower = text.toLowerCase();
    for (final word in rejectedWords) {
      if (lower.contains(word)) {
        throw const ProblemException(
          status: 422,
          code: 'content_rejected',
          rule: 'spam',
        );
      }
    }
    if (lower.contains('http://') ||
        lower.contains('https://') ||
        lower.contains('www.')) {
      return ContentStatus.held;
    }
    return ContentStatus.published;
  }

  static const ProblemException _invalidPost = ProblemException(
    status: 422,
    code: 'invalid_post',
  );

  /// `POST /posts`; returns the post and whether it was created (201) or
  /// replayed (200).
  (FakePost, bool) createPost(FakeUser user, PostCreate body) {
    final text = body.body;
    if (text != null && text.length > maxPostBody) {
      throw const ProblemException(
        status: 422,
        code: 'request_validation_failed',
      );
    }
    List<String> urls = const [];
    String? mediaKey;
    switch (body.kind) {
      case PostKind.photo:
        final ids = body.mediaIds ?? const [];
        if (ids.isEmpty || ids.length > 4 || ids.toSet().length != ids.length) {
          throw _invalidPost;
        }
        mediaKey = '${user.id}|${ids.join(',')}';
        final replay = _postByMediaList[mediaKey];
        if (replay != null && !(posts[replay]?.deleted ?? true)) {
          return (posts[replay]!, false);
        }
        final status = moderate(text);
        urls = [
          for (final id in ids)
            backend.consumeMedia(user, id, UploadPurpose.post),
        ];
        return (_insert(user, body, urls, status, mediaKey), true);
      case PostKind.note:
        if (text == null || text.trim().isEmpty || body.mediaIds != null) {
          throw _invalidPost;
        }
        return (_insert(user, body, urls, moderate(text), null), true);
      case PostKind.observation || PostKind.unknown:
        throw _invalidPost;
    }
  }

  FakePost _insert(
    FakeUser user,
    PostCreate body,
    List<String> urls,
    ContentStatus status,
    String? mediaKey,
  ) {
    final post = FakePost(
      id: backend.nextId(),
      authorId: user.id,
      kind: body.kind,
      createdAt: backend.now,
      visibility: body.visibility == PostVisibility.followers
          ? ContentVisibility.followers
          : ContentVisibility.public,
      body: body.body,
      status: status,
      mediaUrls: urls,
    );
    posts[post.id] = post;
    if (mediaKey != null) {
      _postByMediaList[mediaKey] = post.id;
    }
    return post;
  }

  /// An own post of [user] or 404 `post_not_found`.
  FakePost requireOwnPost(FakeUser user, String postId) {
    final post = posts[postId];
    if (post == null || post.deleted || post.authorId != user.id) {
      throw const ProblemException(status: 404, code: 'post_not_found');
    }
    return post;
  }

  /// `PATCH /posts/{post_id}`.
  FakePost updatePost(FakeUser user, String postId, PostUpdate update) {
    final post = requireOwnPost(user, postId);
    if (update.isEmpty) {
      throw const ProblemException(status: 422, code: 'empty_update');
    }
    if (update.setBody) {
      final text = update.body;
      if (post.kind == PostKind.note && (text == null || text.trim().isEmpty)) {
        throw _invalidPost;
      }
      if (text != null && text.length > maxPostBody) {
        throw const ProblemException(
          status: 422,
          code: 'request_validation_failed',
        );
      }
      final status = moderate(text);
      post.body = text;
      if (post.status != ContentStatus.removed) {
        post.status = status;
      }
    }
    if (update.visibility != null) {
      post.visibility = update.visibility == PostVisibility.followers
          ? ContentVisibility.followers
          : ContentVisibility.public;
    }
    post.editedAt = backend.now;
    return post;
  }

  /// `DELETE /posts/{post_id}` (idempotent for the author).
  void deletePost(FakeUser user, String postId) {
    final post = posts[postId];
    if (post == null || post.deleted) {
      return;
    }
    if (post.authorId != user.id) {
      throw const ProblemException(status: 404, code: 'post_not_found');
    }
    post.deleted = true;
  }

  /// `PUT|DELETE /posts/{post_id}/like`.
  FakePost setLike(FakeUser user, String postId, {required bool liked}) {
    final post = requireVisiblePost(postId, user.id);
    if (liked) {
      post.likes.add(user.id);
    } else {
      post.likes.remove(user.id);
    }
    return post;
  }

  /// `PUT|DELETE /posts/{post_id}/bookmark`.
  FakePost setBookmark(
    FakeUser user,
    String postId, {
    required bool bookmarked,
  }) {
    final post = requireVisiblePost(postId, user.id);
    if (bookmarked) {
      post.bookmarks.putIfAbsent(
        user.id,
        () => FakeBookmark(backend.nextId(), backend.now),
      );
    } else {
      post.bookmarks.remove(user.id);
    }
    return post;
  }

  /// `CommentOut` of [c] for [viewerId].
  CommentOut commentOut(FakeComment c, String viewerId) {
    final post = posts[c.postId]!;
    return CommentOut(
      id: c.id,
      postId: c.postId,
      parentId: c.parentId,
      author: backend.publicUser(c.authorId),
      body: c.body,
      createdAt: c.createdAt,
      replyCount: c.parentId == null
          ? comments.values
                .where((r) => r.parentId == c.id && !r.deleted)
                .length
          : null,
      status: c.authorId == viewerId ? ContentStatus.published : null,
      canDelete: c.authorId == viewerId || post.authorId == viewerId,
    );
  }

  /// Live top-level comments of [postId], oldest first.
  List<FakeComment> topLevelComments(String postId) =>
      comments.values
          .where((c) => c.postId == postId && c.parentId == null && !c.deleted)
          .toList()
        ..sort((a, b) => a.createdAt.compareTo(b.createdAt));

  /// Live replies of [commentId], oldest first; 404 `comment_not_found`
  /// for a missing or deleted comment.
  List<FakeComment> repliesOf(String commentId, String viewerId) {
    final parent = comments[commentId];
    if (parent == null || parent.deleted) {
      throw const ProblemException(status: 404, code: 'comment_not_found');
    }
    requireVisiblePost(parent.postId, viewerId);
    return comments.values
        .where((c) => c.parentId == commentId && !c.deleted)
        .toList()
      ..sort((a, b) => a.createdAt.compareTo(b.createdAt));
  }

  /// `POST /posts/{post_id}/comments`.
  FakeComment createComment(FakeUser user, String postId, CommentCreate body) {
    final post = requireVisiblePost(postId, user.id);
    final text = body.body;
    if (text.trim().isEmpty || text.length > maxCommentBody) {
      throw const ProblemException(
        status: 422,
        code: 'request_validation_failed',
      );
    }
    if (body.parentId != null) {
      final parent = comments[body.parentId];
      if (parent == null ||
          parent.deleted ||
          parent.postId != post.id ||
          parent.parentId != null) {
        throw const ProblemException(status: 422, code: 'invalid_parent');
      }
    }
    moderate(text);
    final c = FakeComment(
      id: backend.nextId(),
      postId: post.id,
      parentId: body.parentId,
      authorId: user.id,
      body: text,
      createdAt: backend.now,
    );
    comments[c.id] = c;
    return c;
  }

  /// `DELETE /comments/{comment_id}`: the comment author or the post
  /// author; a deleted top-level comment takes its replies with it.
  void deleteComment(FakeUser user, String commentId) {
    final c = comments[commentId];
    if (c == null || c.deleted) {
      throw const ProblemException(status: 404, code: 'comment_not_found');
    }
    final post = requireVisiblePost(c.postId, user.id);
    if (c.authorId != user.id && post.authorId != user.id) {
      throw const ProblemException(status: 403, code: 'forbidden');
    }
    c.deleted = true;
  }

  /// Saved items of [user], newest first.
  List<SavedItemOut> saved(FakeUser user, SavedKind kind) {
    final items = <SavedItemOut>[];
    if (kind != SavedKind.species) {
      for (final post in posts.values) {
        final mark = post.bookmarks[user.id];
        if (mark == null) {
          continue;
        }
        final available = canView(post, user.id);
        items.add(
          SavedItemOut(
            id: mark.id,
            kind: SavedKind.post,
            savedAt: mark.savedAt,
            available: available,
            post: available ? card(post, user.id) : null,
            species: null,
          ),
        );
      }
    }
    if (kind != SavedKind.post) {
      final prefix = '${user.id}|';
      for (final key in backend.speciesBookmarks) {
        if (!key.startsWith(prefix)) {
          continue;
        }
        final sp = backend.species[key.substring(prefix.length)];
        if (sp == null) {
          continue;
        }
        final mark = _speciesBookmarkIds.putIfAbsent(
          key,
          () => FakeBookmark(backend.nextId(), backend.now),
        );
        final s = sp.summary;
        items.add(
          SavedItemOut(
            id: mark.id,
            kind: SavedKind.species,
            savedAt: mark.savedAt,
            available: true,
            post: null,
            species: SavedSpeciesOut(
              id: s.id,
              scientificName: s.scientificName,
              commonNameTr: s.commonNameTr,
              commonNameEn: s.commonNameEn,
              categoryCode: s.categoryCode,
              isEndemic: s.isEndemic,
              isProtected: s.isProtected,
              coverUrl: s.coverImageUrl,
            ),
          ),
        );
      }
    }
    items.sort((a, b) => b.savedAt.compareTo(a.savedAt));
    return items;
  }

  /// `DELETE /me/saved/{bookmark_id}`.
  void deleteSaved(FakeUser user, String bookmarkId) {
    for (final post in posts.values) {
      final mark = post.bookmarks[user.id];
      if (mark?.id == bookmarkId) {
        post.bookmarks.remove(user.id);
        return;
      }
    }
    for (final entry in _speciesBookmarkIds.entries) {
      if (entry.value.id == bookmarkId && entry.key.startsWith('${user.id}|')) {
        backend.speciesBookmarks.remove(entry.key);
        _speciesBookmarkIds.remove(entry.key);
        return;
      }
    }
    throw const ProblemException(status: 404, code: 'bookmark_not_found');
  }
}
