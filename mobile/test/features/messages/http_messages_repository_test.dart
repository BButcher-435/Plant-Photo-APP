import 'dart:convert';
import 'dart:math';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/retry_policy.dart';
import 'package:circuif/features/messages/data/http_messages_repository.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../helpers/fake_http_adapter.dart';

final class _Gate implements AccessTokenGate {
  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) =>
      call('tok');
}

Map<String, Object?> _message(int seq) => {
  'id': 'm$seq',
  'conversation_id': 'c1',
  'seq': seq,
  'kind': 'text',
  'is_mine': true,
  'client_message_id': 'cid',
  'body': 'Merhaba',
  'attachment': null,
  'deleted': false,
  'created_at': '2026-12-18T07:04:19Z',
};

Map<String, Object?> _conversation() => {
  'id': 'c1',
  'counterpart': null,
  'can_send': true,
  'is_muted': true,
  'is_archived': false,
  'unread_count': 0,
  'last_read_seq': 1,
  'counterpart_last_read_seq': null,
  'cleared_through_seq': 0,
  'last_seq': 1,
  'last_message': null,
  'last_message_at': null,
  'created_at': '2026-12-18T07:04:19Z',
};

void main() {
  late FakeHttpAdapter adapter;
  late HttpMessagesRepository repo;

  setUp(() {
    adapter = FakeHttpAdapter((request) {
      final path = request.uri.path;
      if (path.endsWith('/messages/sync')) {
        return CannedResponse.json(200, {
          'items': const <Object?>[],
          'cursor': 'c-next',
          'has_more': false,
        });
      }
      if (path.endsWith('/read')) {
        return CannedResponse.json(200, {
          'last_read_seq': 5,
          'unread_count': 0,
        });
      }
      if (path.endsWith('/unread-count')) {
        return CannedResponse.json(200, {'conversations': 2, 'messages': 3});
      }
      if (path.endsWith('/users/lookup')) {
        return CannedResponse.json(200, {'id': 'u9', 'username': 'elif'});
      }
      if (request.method == 'DELETE') {
        return const CannedResponse(204);
      }
      if (path.endsWith('/messages') && request.method == 'POST') {
        return CannedResponse.json(201, _message(2));
      }
      if (path.endsWith('/messages')) {
        return CannedResponse.json(200, {
          'items': [_message(2), _message(1)],
          'next_cursor': 'older',
        });
      }
      if (path.endsWith('/messages/conversations') && request.method == 'GET') {
        return CannedResponse.json(200, {
          'items': [_conversation()],
          'next_cursor': null,
          'sync_cursor': 's1',
        });
      }
      return CannedResponse.json(200, _conversation());
    });
    final dio = Dio()..httpClientAdapter = adapter;
    repo = HttpMessagesRepository(
      ApiClient(
        baseUrl: 'http://10.0.2.2:8000',
        gate: _Gate.new,
        dio: dio,
        retryPolicy: RetryPolicy(random: Random(1)),
        sleep: (_) async {},
        random: Random(2),
        logRequests: false,
      ),
    );
  });

  Map<String, Object?> bodyOf(RecordedRequest r) =>
      (jsonDecode(r.body) as Map).cast<String, Object?>();

  test('lists the inbox and the archive with query parameters', () async {
    final page = await repo.listConversations(archived: true, cursor: 'p2');
    expect(page.syncCursor, 's1');
    final r = adapter.requests.single;
    expect(r.method, 'GET');
    expect(r.uri.path, '/api/v1/messages/conversations');
    expect(r.uri.queryParameters, {
      'archived': 'true',
      'cursor': 'p2',
      'limit': '20',
    });
    expect(r.headers['Authorization'], 'Bearer tok');
  });

  test('opens a conversation with only user_id', () async {
    await repo.openConversation('u2');
    final r = adapter.requests.single;
    expect(r.method, 'POST');
    expect(bodyOf(r), {'user_id': 'u2'});
  });

  test('sends a message with the schema fields only', () async {
    final sent = await repo.sendMessage(
      'c1',
      const SendMessageRequest.text(clientMessageId: 'cid', body: 'Merhaba'),
    );
    expect(sent.seq, 2);
    final r = adapter.requests.single;
    expect(r.uri.path, '/api/v1/messages/conversations/c1/messages');
    expect(bodyOf(r), {
      'client_message_id': 'cid',
      'kind': 'text',
      'body': 'Merhaba',
    });
  });

  test('pages history, marks read, patches, clears and deletes', () async {
    final page = await repo.listMessages('c1', cursor: 'older');
    expect(page.items.map((m) => m.seq), [2, 1]);
    expect(adapter.requests.last.uri.queryParameters, {
      'cursor': 'older',
      'limit': '30',
    });

    final read = await repo.markRead('c1', 5);
    expect(read.lastReadSeq, 5);
    expect(bodyOf(adapter.requests.last), {'up_to_seq': 5});

    final updated = await repo.updateConversation(
      'c1',
      const UpdateConversationRequest(isArchived: true),
    );
    expect(updated.isMuted, isTrue);
    expect(adapter.requests.last.method, 'PATCH');
    expect(bodyOf(adapter.requests.last), {'is_archived': true});

    await repo.clearConversation('c1');
    expect(adapter.requests.last.method, 'DELETE');
    expect(adapter.requests.last.uri.path, '/api/v1/messages/conversations/c1');

    await repo.deleteMessage('c1', 'm2');
    expect(
      adapter.requests.last.uri.path,
      '/api/v1/messages/conversations/c1/messages/m2',
    );
  });

  test('sync sends the cursor only when there is one', () async {
    await repo.sync();
    expect(adapter.requests.last.uri.queryParameters, {'limit': '100'});
    final page = await repo.sync(cursor: 'abc');
    expect(page.cursor, 'c-next');
    expect(adapter.requests.last.uri.queryParameters['cursor'], 'abc');
  });

  test('unread totals and username lookup', () async {
    final totals = await repo.unreadCount();
    expect(totals.messages, 3);
    expect(await repo.lookupUserId('elif'), 'u9');
    expect(adapter.requests.last.uri.queryParameters, {'username': 'elif'});
  });

  test('problem answers become ProblemException with their code', () async {
    adapter.handler = (_) =>
        CannedResponse.problem(403, 'messaging_not_allowed');
    await expectLater(
      repo.openConversation('u2'),
      throwsA(
        isA<ProblemException>().having(
          (e) => e.code,
          'code',
          'messaging_not_allowed',
        ),
      ),
    );
  });
}
