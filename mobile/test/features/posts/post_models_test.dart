import 'dart:convert';

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/json_read.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:flutter_test/flutter_test.dart';

import '../feed/feed_fixtures.dart';

void main() {
  group('feed items', () {
    final page = CursorPage.fromJson(
      asJsonMap(jsonDecode(feedPageJson)),
      PostCardOut.fromJson,
    );

    test('parse observation, photo and note posts', () {
      expect(page.items, hasLength(3));
      expect(page.nextCursor, isNotNull);
      final obs = page.items[0];
      expect(obs.post.kind, PostKind.observation);
      expect(obs.post.likeCount, 6);
      expect(obs.post.commentCount, 4);
      expect(obs.post.status, ContentStatus.published);
      expect(obs.post.editedAt, isNotNull);
      expect(obs.author!.username, 'ayse.doga');
      expect(obs.observation!.species!.isEndemic, isTrue);
      expect(
        obs.observation!.location.visibility,
        LocationVisibility.generalized,
      );
      expect(obs.observation!.location.cell!.resolution, 6);
      expect(obs.media, isEmpty);

      final photo = page.items[1];
      expect(photo.post.kind, PostKind.photo);
      expect(photo.observation, isNull);
      expect(photo.media.single.position, 0);
      expect(photo.media.single.width, 1280);
      expect(photo.media.single.expiresAt, isNotNull);

      final note = page.items[2];
      expect(note.post.kind, PostKind.note);
      expect(note.post.body, isNotEmpty);
    });

    test('round trip keeps every field', () {
      for (final card in page.items) {
        final again = PostCardOut.fromJson(card.toJson());
        expect(again.toJson(), card.toJson());
      }
    });

    test('unknown enum values do not break parsing', () {
      final json = page.items[2].toJson();
      final post = asJsonMap(json['post']);
      post['kind'] = 'poll';
      post['status'] = 'quarantined';
      final card = PostCardOut.fromJson(json);
      expect(card.post.kind, PostKind.unknown);
      expect(card.post.status, ContentStatus.unknown);
    });
  });

  test('comments parse top-level and replies with a null author', () {
    final page = CursorPage.fromJson(
      asJsonMap(jsonDecode(commentsJson)),
      CommentOut.fromJson,
    );
    final top = page.items[0];
    expect(top.isTopLevel, isTrue);
    expect(top.replyCount, 1);
    expect(top.status, isNull);
    final reply = page.items[1];
    expect(reply.isTopLevel, isFalse);
    expect(reply.parentId, top.id);
    expect(reply.author, isNull);
    expect(reply.replyCount, isNull);
    expect(reply.status, ContentStatus.published);
    expect(top.withReplyCount(2).replyCount, 2);
  });

  test('saved items parse species, posts and unavailable entries', () {
    final page = CursorPage.fromJson(
      asJsonMap(jsonDecode(savedJson)),
      SavedItemOut.fromJson,
    );
    expect(page.items.map((i) => i.kind), [
      SavedKind.species,
      SavedKind.post,
      SavedKind.post,
    ]);
    expect(page.items[0].species!.isProtected, isTrue);
    expect(page.items[1].post!.post.bookmarkedByMe, isTrue);
    expect(page.items[2].available, isFalse);
    expect(page.items[2].post, isNull);
  });

  test('like and bookmark states', () {
    final like = LikeStateOut.fromJson({'liked': true, 'like_count': 3});
    expect(like.likeCount, 3);
    expect(LikeStateOut.fromJson(like.toJson()).liked, isTrue);
    final mark = BookmarkStateOut.fromJson({
      'bookmarked': false,
      'bookmark_count': 0,
    });
    expect(mark.bookmarked, isFalse);
  });

  group('request bodies carry only schema fields', () {
    test('note post', () {
      expect(const PostCreate.note(body: 'Merhaba').toJson(), {
        'kind': 'note',
        'body': 'Merhaba',
        'visibility': 'public',
      });
    });

    test('photo post without caption', () {
      expect(
        const PostCreate.photo(
          mediaIds: ['a', 'b'],
          visibility: PostVisibility.followers,
        ).toJson(),
        {
          'kind': 'photo',
          'media_ids': ['a', 'b'],
          'visibility': 'followers',
        },
      );
    });

    test('post update sends changed fields; a null body clears a caption', () {
      expect(const PostUpdate().isEmpty, isTrue);
      expect(const PostUpdate(setBody: true).toJson(), {'body': null});
      expect(const PostUpdate(visibility: PostVisibility.public).toJson(), {
        'visibility': 'public',
      });
    });

    test('comment and reply', () {
      expect(const CommentCreate(body: 'x').toJson(), {'body': 'x'});
      expect(const CommentCreate(body: 'x', parentId: 'p').toJson(), {
        'body': 'x',
        'parent_id': 'p',
      });
    });
  });
}
