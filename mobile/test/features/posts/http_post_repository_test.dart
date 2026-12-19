import 'dart:convert';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/features/feed/data/http_feed_repository.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/posts/data/http_post_repository.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../helpers/fake_http_adapter.dart';
import '../feed/feed_fixtures.dart';

final class _Gate implements AccessTokenGate {
  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) =>
      call('tok');
}

void main() {
  late FakeHttpAdapter adapter;
  late ApiClient client;

  final card = asCard(feedPageJson);

  setUp(() {
    adapter = FakeHttpAdapter((request) {
      final path = request.uri.path;
      if (path.endsWith('/like') && request.method == 'PUT') {
        return CannedResponse.json(200, {'liked': true, 'like_count': 7});
      }
      if (path.endsWith('/bookmark') && request.method == 'PUT') {
        return CannedResponse.json(200, {
          'bookmarked': true,
          'bookmark_count': 2,
        });
      }
      if (request.method == 'DELETE') {
        return const CannedResponse(204);
      }
      if (path.endsWith('/comments') || path.endsWith('/replies')) {
        return CannedResponse(
          request.method == 'POST' ? 201 : 200,
          body: request.method == 'POST'
              ? jsonEncode(
                  ((jsonDecode(commentsJson) as Map)['items'] as List)[1],
                )
              : commentsJson,
          headers: const {
            'content-type': ['application/json'],
          },
        );
      }
      if (path.endsWith('/me/saved')) {
        return const CannedResponse(
          200,
          body: savedJson,
          headers: {
            'content-type': ['application/json'],
          },
        );
      }
      if (path.endsWith('/feed') ||
          path.endsWith('/feed/explore') ||
          path.contains('/users/')) {
        return const CannedResponse(
          200,
          body: feedPageJson,
          headers: {
            'content-type': ['application/json'],
          },
        );
      }
      return CannedResponse.json(
        request.method == 'POST' ? 201 : 200,
        card.toJson(),
      );
    });
    client = ApiClient(
      baseUrl: 'http://10.0.2.2:8000',
      gate: _Gate.new,
      dio: Dio()..httpClientAdapter = adapter,
      sleep: (_) async {},
      logRequests: false,
    );
  });

  test(
    'feeds use /feed and /feed/explore with cursor and never near',
    () async {
      final repo = HttpFeedRepository(client);
      final home = await repo.page(FeedTab.home);
      await repo.page(FeedTab.explore, cursor: 'c1');
      expect(home.items, hasLength(3));
      final first = adapter.requests[0].uri;
      final second = adapter.requests[1].uri;
      expect(first.path, '/api/v1/feed');
      expect(first.queryParameters, {'limit': '20'});
      expect(second.path, '/api/v1/feed/explore');
      expect(second.queryParameters['cursor'], 'c1');
      for (final r in adapter.requests) {
        expect(r.uri.queryParameters.containsKey('near'), isFalse);
        expect(r.headers['Authorization'], 'Bearer tok');
      }
    },
  );

  test('post operations use the documented methods and paths', () async {
    final repo = HttpPostRepository(client);
    await repo.create(const PostCreate.note(body: 'Merhaba'));
    await repo.get('p1');
    await repo.update('p1', const PostUpdate(setBody: true, body: 'Yeni'));
    await repo.delete('p1');
    final like = await repo.like('p1');
    await repo.unlike('p1');
    final mark = await repo.bookmark('p1');
    await repo.unbookmark('p1');
    await repo.comments('p1', cursor: 'k');
    await repo.replies('c1');
    final reply = await repo.createComment(
      'p1',
      const CommentCreate(body: 'Evet', parentId: 'c1'),
    );
    await repo.deleteComment('c2');
    final saved = await repo.saved(kind: SavedKind.post);
    await repo.deleteSaved('b1');
    await repo.userPosts('u1', kind: PostKind.photo);

    expect(like.likeCount, 7);
    expect(mark.bookmarkCount, 2);
    expect(reply.parentId, isNotNull);
    expect(saved.items, hasLength(3));
    expect(
      [for (final r in adapter.requests) '${r.method} ${r.uri.path}'],
      [
        'POST /api/v1/posts',
        'GET /api/v1/posts/p1',
        'PATCH /api/v1/posts/p1',
        'DELETE /api/v1/posts/p1',
        'PUT /api/v1/posts/p1/like',
        'DELETE /api/v1/posts/p1/like',
        'PUT /api/v1/posts/p1/bookmark',
        'DELETE /api/v1/posts/p1/bookmark',
        'GET /api/v1/posts/p1/comments',
        'GET /api/v1/comments/c1/replies',
        'POST /api/v1/posts/p1/comments',
        'DELETE /api/v1/comments/c2',
        'GET /api/v1/me/saved',
        'DELETE /api/v1/me/saved/b1',
        'GET /api/v1/users/u1/posts',
      ],
    );
    expect(jsonDecode(adapter.requests[0].body), {
      'kind': 'note',
      'body': 'Merhaba',
      'visibility': 'public',
    });
    expect(jsonDecode(adapter.requests[2].body), {'body': 'Yeni'});
    expect(jsonDecode(adapter.requests[10].body), {
      'body': 'Evet',
      'parent_id': 'c1',
    });
    expect(adapter.requests[8].uri.queryParameters['cursor'], 'k');
    expect(adapter.requests[12].uri.queryParameters['kind'], 'post');
    expect(adapter.requests[14].uri.queryParameters['kind'], 'photo');
  });

  test('content_rejected surfaces as a problem with its code', () async {
    adapter.handler = (_) => CannedResponse.problem(
      422,
      'content_rejected',
      extra: {'rule': 'spam'},
    );
    final repo = HttpPostRepository(client);
    await expectLater(
      repo.createComment('p1', const CommentCreate(body: 'x')),
      throwsA(
        isA<ProblemException>()
            .having((e) => e.code, 'code', 'content_rejected')
            .having((e) => e.rule, 'rule', 'spam'),
      ),
    );
  });
}

PostCardOut asCard(String pageJson) {
  final map = jsonDecode(pageJson) as Map<String, Object?>;
  final items = map['items']! as List;
  return PostCardOut.fromJson((items[2] as Map).cast<String, Object?>());
}
