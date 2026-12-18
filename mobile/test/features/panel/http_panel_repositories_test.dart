import 'dart:convert';
import 'dart:math';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/retry_policy.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/fake_api/panel/fake_help_content.dart';
import 'package:circuif/features/help/data/http_help_repository.dart';
import 'package:circuif/features/notifications/data/http_notifications_repository.dart';
import 'package:circuif/features/review/data/http_review_repository.dart';
import 'package:circuif/features/review/domain/review_models.dart';
import 'package:circuif/features/support/data/http_support_repository.dart';
import 'package:circuif/features/support/domain/support_models.dart';
import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../helpers/fake_http_adapter.dart';
import 'panel_fixtures.dart';

final class _Gate implements AccessTokenGate {
  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) =>
      call('tok');
}

void main() {
  late FakeHttpAdapter adapter;
  late ApiClient api;

  CannedResponse answer(RecordedRequest r) {
    final path = r.uri.path;
    if (path.endsWith('/notifications/unread-count')) {
      return CannedResponse.json(200, {'count': 59});
    }
    if (path.endsWith('/notifications')) {
      return CannedResponse.json(200, {
        'items': [notificationJson()],
        'next_cursor': 'n-next',
      });
    }
    if (path.contains('/notifications/')) {
      return path.contains('missing')
          ? CannedResponse.problem(404, 'notification_not_found')
          : const CannedResponse(204);
    }
    if (path.endsWith('/help/guide')) {
      return CannedResponse.json(200, fakeHelpGuideJson);
    }
    if (path.endsWith('/help/verification-rules')) {
      return CannedResponse.json(200, fakeVerificationRulesJson);
    }
    if (path.endsWith('/support/tickets') && r.method == 'GET') {
      return CannedResponse.json(200, {
        'items': [ticketJson()],
        'next_cursor': null,
      });
    }
    if (path.endsWith('/support/tickets')) {
      return CannedResponse.json(
        201,
        ticketJson(id: 't2', status: 'open', response: null),
      );
    }
    if (path.endsWith('/close')) {
      return CannedResponse.json(200, ticketJson(status: 'closed'));
    }
    if (path.contains('/support/tickets/')) {
      return CannedResponse.json(200, ticketJson());
    }
    if (path.endsWith('/review/queue')) {
      return CannedResponse.json(200, {
        'items': [queueItemJson()],
        'next_cursor': null,
      });
    }
    if (path.endsWith('/decision')) {
      return CannedResponse.problem(409, 'stale_version');
    }
    if (path.contains('/review/observations/')) {
      return CannedResponse.json(200, reviewDetailJson());
    }
    return CannedResponse.problem(404, 'not_found');
  }

  setUp(() {
    adapter = FakeHttpAdapter(answer);
    api = ApiClient(
      baseUrl: 'http://10.0.2.2:8000',
      gate: _Gate.new,
      dio: Dio()..httpClientAdapter = adapter,
      retryPolicy: RetryPolicy(random: Random(1)),
      sleep: (_) async {},
      random: Random(2),
      logRequests: false,
    );
  });

  Map<String, Object?> bodyOf(RecordedRequest r) =>
      (jsonDecode(r.body) as Map).cast<String, Object?>();

  test('notifications: list, unread count, read, read-all', () async {
    final repo = HttpNotificationsRepository(api);
    final page = await repo.list(unreadOnly: true, cursor: 'c1');
    expect(page.items.single.id, 'n1');
    expect(page.nextCursor, 'n-next');
    final list = adapter.requests.single;
    expect(list.uri.path, '/api/v1/notifications');
    expect(list.uri.queryParameters, {
      'unread_only': 'true',
      'limit': '20',
      'cursor': 'c1',
    });
    expect(list.headers['Authorization'], 'Bearer tok');

    await repo.list();
    expect(
      adapter.requests.last.uri.queryParameters.containsKey('unread_only'),
      isFalse,
    );

    expect(await repo.unreadCount(), 59);
    await repo.markRead('n1');
    expect(adapter.requests.last.method, 'POST');
    expect(adapter.requests.last.uri.path, '/api/v1/notifications/n1/read');
    await repo.readAll();
    expect(adapter.requests.last.uri.path, '/api/v1/notifications/read-all');
    await expectLater(
      repo.markRead('missing'),
      throwsA(
        isA<ProblemException>().having(
          (e) => e.code,
          'code',
          'notification_not_found',
        ),
      ),
    );
  });

  test('help asks for Turkish texts', () async {
    final repo = HttpHelpRepository(api);
    final guide = await repo.guide();
    expect(guide.sections, isNotEmpty);
    expect(adapter.requests.last.uri.queryParameters, {'lang': 'tr'});
    final rules = await repo.verificationRules();
    expect(rules.rules, isNotEmpty);
    expect(adapter.requests.last.uri.path, '/api/v1/help/verification-rules');
  });

  test('support: list, create body, get and close', () async {
    final repo = HttpSupportRepository(api);
    final page = await repo.list();
    expect(page.items.single.status, TicketStatus.resolved);
    expect(adapter.requests.last.uri.queryParameters, {'limit': '20'});
    final created = await repo.create(
      const TicketCreate(
        category: SupportCategory.verification,
        subject: 'Kardelen',
        body: 'Gözlemim iki gündür bekliyor.',
      ),
    );
    expect(created.id, 't2');
    expect(bodyOf(adapter.requests.last), {
      'category': 'verification',
      'subject': 'Kardelen',
      'body': 'Gözlemim iki gündür bekliyor.',
    });
    expect((await repo.get('t1')).id, 't1');
    expect(adapter.requests.last.uri.path, '/api/v1/support/tickets/t1');
    final closed = await repo.close('t1');
    expect(closed.status, TicketStatus.closed);
    expect(adapter.requests.last.uri.path, '/api/v1/support/tickets/t1/close');
  });

  test(
    'review: queue filter, detail and a decision that is not resent',
    () async {
      final repo = HttpReviewRepository(api);
      final page = await repo.queue(category: 'flower');
      expect(page.items.single.observationId, 'o-review');
      expect(adapter.requests.last.uri.queryParameters, {
        'category': 'flower',
        'limit': '20',
      });
      await repo.queue();
      expect(adapter.requests.last.uri.queryParameters, {'limit': '20'});
      final detail = await repo.detail('o-review');
      expect(detail.versionId, 3);
      expect(
        adapter.requests.last.uri.path,
        '/api/v1/review/observations/o-review',
      );
      final before = adapter.requests.length;
      await expectLater(
        repo.decide(
          'o-review',
          const RejectDecision(
            reason: RejectionReason.lowQuality,
            versionId: 3,
          ),
        ),
        throwsA(
          isA<ProblemException>().having(
            (e) => e.code,
            'code',
            'stale_version',
          ),
        ),
      );
      expect(adapter.requests.length, before + 1);
      expect(bodyOf(adapter.requests.last), {
        'action': 'reject',
        'rejection_reason': 'low_quality',
        'version_id': 3,
      });
    },
  );
}
