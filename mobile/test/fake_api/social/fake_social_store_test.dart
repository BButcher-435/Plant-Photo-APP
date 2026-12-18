import 'dart:io';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/media/image_reencoder.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/fake_api/social/social_fake_overrides.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/feed/feed_providers.dart';
import 'package:circuif/features/observations/observations_providers.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/domain/post_repository.dart';
import 'package:circuif/features/posts/posts_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

const _password = 'dogaseverim1';

Matcher _problem(String code) =>
    throwsA(isA<ProblemException>().having((e) => e.code, 'code', code));

void main() {
  late FakeBackend backend;
  late ProviderContainer c;
  late PostRepository posts;
  late FeedRepository feed;

  setUp(() async {
    backend = newTestBackend();
    c = ProviderContainer(
      overrides: [
        ...coreFakeOverrides(backend),
        ...socialFakeOverrides(backend),
      ],
    );
    addTearDown(c.dispose);
    await c.read(sessionControllerProvider.notifier).restore();
    posts = c.read(postRepositoryProvider);
    feed = c.read(feedRepositoryProvider);
  });

  Future<void> signIn([String email = 'demo@example.com']) =>
      c.read(sessionControllerProvider.notifier).signIn(email, _password);

  test('seeded feeds hold observation, photo and note posts', () async {
    await signIn();
    final home = await feed.page(FeedTab.home, limit: 100);
    final kinds = home.items.map((i) => i.post.kind).toSet();
    expect(kinds, containsAll(PostKind.values.take(3)));
    expect(home.items.length, greaterThanOrEqualTo(10));
    final explore = await feed.page(FeedTab.explore, limit: 100);
    final me = c.read(currentUserProvider)!;
    expect(explore.items.every((i) => i.author?.id != me.id), isTrue);
    // Home is newest first.
    for (var i = 1; i < home.items.length; i++) {
      expect(
        home.items[i - 1].post.createdAt.isBefore(home.items[i].post.createdAt),
        isFalse,
      );
    }
  });

  test('pages with opaque cursors and rejects a foreign cursor', () async {
    await signIn();
    final first = await feed.page(FeedTab.home, limit: 3);
    expect(first.nextCursor, isNotNull);
    final second = await feed.page(
      FeedTab.home,
      cursor: first.nextCursor,
      limit: 3,
    );
    expect(
      second.items
          .map((i) => i.id)
          .toSet()
          .intersection(first.items.map((i) => i.id).toSet()),
      isEmpty,
    );
    await expectLater(
      feed.page(FeedTab.explore, cursor: first.nextCursor),
      _problem('invalid_cursor'),
    );
  });

  test(
    'held posts are visible to their author only, with the status',
    () async {
      await signIn();
      final mine = await feed.page(FeedTab.home, limit: 100);
      final held = mine.items.where((i) => i.post.isHeld).toList();
      expect(held, hasLength(1));
      await signIn('elif.yildiz@example.com');
      final other = await feed.page(FeedTab.home, limit: 100);
      expect(other.items.any((i) => i.id == held.single.id), isFalse);
      expect(
        other.items.every(
          (i) => i.post.status == null || i.author?.username == 'elif.yildiz',
        ),
        isTrue,
      );
      await expectLater(posts.get(held.single.id), _problem('post_not_found'));
    },
  );

  test('likes and bookmarks are idempotent set-states', () async {
    await signIn();
    final target = (await feed.page(FeedTab.explore)).items
        .firstWhere((i) => !i.post.likedByMe);
    final before = target.post.likeCount;
    final first = await posts.like(target.id);
    final again = await posts.like(target.id);
    expect(first.likeCount, before + 1);
    expect(again.likeCount, before + 1);
    await posts.unlike(target.id);
    await posts.unlike(target.id);
    expect((await posts.get(target.id)).post.likeCount, before);

    final mark = await posts.bookmark(target.id);
    expect(mark.bookmarked, isTrue);
    final saved = await posts.saved(kind: SavedKind.post);
    final item = saved.items.firstWhere((s) => s.post?.id == target.id);
    expect(item.available, isTrue);
    await posts.deleteSaved(item.id);
    expect((await posts.get(target.id)).post.bookmarkedByMe, isFalse);
  });

  test('saved lists species bookmarks too', () async {
    await signIn();
    final speciesId = backend.speciesIdsByKey['pinus_brutia']!;
    backend.speciesBookmarks.add(
      '${c.read(currentUserProvider)!.id}|$speciesId',
    );
    final saved = await posts.saved(kind: SavedKind.species);
    final item = saved.items.single;
    expect(item.species!.id, speciesId);
    await posts.deleteSaved(item.id);
    expect((await posts.saved(kind: SavedKind.species)).items, isEmpty);
    await expectLater(
      posts.deleteSaved(item.id),
      _problem('bookmark_not_found'),
    );
  });

  test(
    'comments have two levels; a reply to a reply is invalid_parent',
    () async {
      await signIn();
      final post = (await feed.page(FeedTab.home)).items.first;
      final top = await posts.createComment(
        post.id,
        const CommentCreate(body: 'Harika bir gözlem'),
      );
      expect(top.isTopLevel, isTrue);
      expect(top.canDelete, isTrue);
      final reply = await posts.createComment(
        post.id,
        CommentCreate(body: 'Katılıyorum', parentId: top.id),
      );
      expect(reply.parentId, top.id);
      await expectLater(
        posts.createComment(
          post.id,
          CommentCreate(body: 'Üçüncü seviye', parentId: reply.id),
        ),
        _problem('invalid_parent'),
      );
      final replies = await posts.replies(top.id);
      expect(replies.items.single.id, reply.id);
      final list = await posts.comments(post.id);
      expect(list.items.firstWhere((x) => x.id == top.id).replyCount, 1);
      final count = (await posts.get(post.id)).post.commentCount;

      await posts.deleteComment(top.id);
      expect((await posts.get(post.id)).post.commentCount, count - 2);
      await expectLater(posts.replies(top.id), _problem('comment_not_found'));
    },
  );

  test('others cannot delete a comment unless they own the post', () async {
    await signIn('elif.yildiz@example.com');
    final demoPost = (await feed.page(
      FeedTab.explore,
      limit: 100,
    )).items.firstWhere((i) => i.author?.username == 'demo');
    final comment = await posts.createComment(
      demoPost.id,
      const CommentCreate(body: 'Güzel'),
    );
    await signIn('uzman@example.com');
    final seen = (await posts.comments(demoPost.id)).items
        .firstWhere((x) => x.id == comment.id);
    expect(seen.canDelete, isFalse);
    await expectLater(posts.deleteComment(comment.id), _problem('forbidden'));
    await signIn();
    final asOwner = (await posts.comments(demoPost.id)).items
        .firstWhere((x) => x.id == comment.id);
    expect(asOwner.canDelete, isTrue);
    await posts.deleteComment(comment.id);
  });

  test('moderation: banned words are rejected, links are held', () async {
    await signIn();
    await expectLater(
      posts.create(const PostCreate.note(body: 'Bahis sitesi için tıkla')),
      _problem('content_rejected'),
    );
    final held = await posts.create(
      const PostCreate.note(body: 'Rehber: https://ornek.example'),
    );
    expect(held.post.status, ContentStatus.held);
    await expectLater(
      posts.create(const PostCreate.note(body: '   ')),
      _problem('invalid_post'),
    );
  });

  test('photo posts consume uploads and replay the same media list', () async {
    await signIn();
    final uploader = c.read(mediaUploaderProvider);
    final file = UploadFile(
      file: File('unused.jpg'),
      contentType: 'image/jpeg',
      byteSize: 1200,
    );
    final ids = [
      await uploader.upload(file, UploadPurpose.post),
      await uploader.upload(file, UploadPurpose.post),
    ];
    final created = await posts.create(
      PostCreate.photo(mediaIds: ids, body: 'İki kare'),
    );
    expect(created.media, hasLength(2));
    expect(created.post.status, ContentStatus.published);
    final replay = await posts.create(PostCreate.photo(mediaIds: ids));
    expect(replay.id, created.id);
    await expectLater(
      posts.create(PostCreate.photo(mediaIds: [ids.first, ids.first])),
      _problem('invalid_post'),
    );
  });

  test('edit and delete own posts only', () async {
    await signIn();
    final created = await posts.create(const PostCreate.note(body: 'İlk hali'));
    await expectLater(
      posts.update(created.id, const PostUpdate()),
      _problem('empty_update'),
    );
    final edited = await posts.update(
      created.id,
      const PostUpdate(
        setBody: true,
        body: 'Düzeltilmiş hali',
        visibility: PostVisibility.followers,
      ),
    );
    expect(edited.post.body, 'Düzeltilmiş hali');
    expect(edited.post.editedAt, isNotNull);
    expect(edited.post.visibility, ContentVisibility.followers);
    await signIn('elif.yildiz@example.com');
    await expectLater(posts.get(created.id), _problem('post_not_found'));
    await expectLater(posts.delete(created.id), _problem('post_not_found'));
    await signIn();
    await posts.delete(created.id);
    await posts.delete(created.id);
    await expectLater(posts.get(created.id), _problem('post_not_found'));
  });

  test(
    'an observation that gets verified becomes an observation post',
    () async {
      await signIn();
      final store = FakeSocialStore.of(backend);
      final before = store.posts.length;
      final uploader = c.read(mediaUploaderProvider);
      final mediaId = await uploader.upload(
        UploadFile(
          file: File('unused.jpg'),
          contentType: 'image/jpeg',
          byteSize: 900,
        ),
        UploadPurpose.observation,
      );
      final created = await c
          .read(observationRepositoryProvider)
          .submit(
            ObservationCreate(
              mediaId: mediaId,
              latitude: 0.5,
              longitude: 0.5,
              locationSource: LocationSource.manual,
              observedAt: backend.now,
              suggestedSpeciesId: backend.speciesIdsByKey['pinus_brutia'],
            ),
          );
      backend.advance(const Duration(seconds: 10));
      expect(store.posts.length, before + 1);
      final home = await feed.page(FeedTab.home);
      expect(home.items.first.observation?.id, created.id);
      expect(home.items.first.post.kind, PostKind.observation);
    },
  );

  test('reseed restores the seeded posts', () async {
    await signIn();
    final store = FakeSocialStore.of(backend);
    final count = store.posts.length;
    await posts.create(const PostCreate.note(body: 'Geçici not'));
    backend.reseed();
    expect(store.posts.length, count);
  });
}
