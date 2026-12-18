import 'dart:convert';
import 'dart:math';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/retry_policy.dart';
import 'package:circuif/features/hub/data/http_hub_repository.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/presentation/announcement_detail_screen.dart';
import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../helpers/fake_http_adapter.dart';
import 'hub_fixtures.dart';

final class _Gate implements AccessTokenGate {
  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) =>
      call('tok');
}

void main() {
  group('DTO parsing', () {
    test('contest detail with prize and me', () {
      final detail = ContestDetailOut.fromJson(contestDetailJson());
      expect(detail.contest.slug, 'kayac-ve-mineral-avi');
      expect(detail.contest.status, ContestStatus.active);
      expect(detail.contest.scoringRule, ContestScoring.uniqueSpecies);
      expect(detail.contest.categories, ['mountain', 'rock']);
      expect(detail.contest.prizeBadge!.tier, BadgeTier.special);
      expect(detail.secondsRemaining, 947722);
      expect(detail.maxEntriesPerUser, isNull);
      expect(detail.me!.joined, isTrue);
      expect(detail.me!.rank, 2);
      expect(detail.serverTime.isUtc, isTrue);
    });

    test('unknown enum values fall back to unknown', () {
      final contest = ContestOut.fromJson({
        ...contestJson(),
        'status': 'paused',
        'scoring_rule': 'new_rule',
      });
      expect(contest.status, ContestStatus.unknown);
      expect(contest.scoringRule, ContestScoring.unknown);
    });

    test('leaderboard with a hidden participant', () {
      final board = LeaderboardOut.fromJson(leaderboardJson);
      expect(board.items, hasLength(2));
      expect(board.items[0].user!.username, 'can.jeoloji');
      expect(board.items[1].user, isNull);
      expect(board.finalized, isFalse);
      expect(board.me!.rank, 3);
    });

    test('entries with a deleted observation and integer points', () {
      final items = (entriesJson['items']! as List)
          .map((e) => ContestEntryOut.fromJson(e as Map<String, Object?>))
          .toList();
      expect(items[0].status, EntryStatus.counted);
      expect(items[0].observation!.species!.displayName, 'Anemon lalesi');
      expect(items[1].status, EntryStatus.disqualified);
      expect(items[1].points, 0);
      expect(items[1].observation, isNull);
    });

    test('announcement with a contest brief', () {
      final a = AnnouncementOut.fromJson(announcementJson);
      expect(a.kind, AnnouncementKind.contest);
      expect(a.contest!.slug, 'kayac-ve-mineral-avi');
      expect(a.event, isNull);
    });

    test('event detail sorts the gallery and keeps no coordinates', () {
      final detail = EventDetailOut.fromJson(eventDetailJson());
      expect(detail.event.kind, EventKind.ceremony);
      expect(detail.event.status, EventStatus.completed);
      expect(detail.event.hasMeetingPoint, isTrue);
      expect(detail.gallery.map((g) => g.position), [0, 1]);
      expect(detail.gallery.first.observer!.username, 'ayse.doga');
      expect(detail.winnersSummary!.winners.single.user, isNull);
      expect(
        EventDetailOut.fromJson(eventDetailJson(winners: false)).winnersSummary,
        isNull,
      );
    });

    test('https links are split from plain text only', () {
      final parts = splitHttpsLinks(
        'Bak: https://example.org/a ve http://x.org son',
      );
      expect(parts.where((p) => p.isLink).map((p) => p.text), [
        'https://example.org/a',
      ]);
      expect(parts.map((p) => p.text).join(), contains('http://x.org'));
    });
  });

  group('HttpHubRepository', () {
    late FakeHttpAdapter adapter;
    late HttpHubRepository repo;

    setUp(() {
      adapter = FakeHttpAdapter((request) {
        final path = request.uri.path;
        if (path.startsWith('/api/v1/contests/closed')) {
          return CannedResponse.problem(409, 'contest_closed');
        }
        if (path.endsWith('/join')) {
          return CannedResponse.json(200, {
            'joined': true,
            'score': 0,
            'entry_count': 0,
            'rank': 4,
            'is_winner': false,
          });
        }
        if (path.endsWith('/leaderboard')) {
          return CannedResponse.json(200, leaderboardJson);
        }
        if (path.endsWith('/entries/mine')) {
          return CannedResponse.json(200, entriesJson);
        }
        if (path == '/api/v1/contests') {
          return CannedResponse.json(200, {
            'items': [contestJson()],
            'next_cursor': 'n1',
            'server_time': '2026-12-18T07:47:32.384502Z',
          });
        }
        if (path.startsWith('/api/v1/contests/')) {
          return CannedResponse.json(200, contestDetailJson());
        }
        if (path == '/api/v1/announcements') {
          return CannedResponse.json(200, {
            'items': [announcementJson],
            'next_cursor': null,
          });
        }
        if (path.startsWith('/api/v1/announcements/')) {
          return CannedResponse.json(200, announcementJson);
        }
        if (path == '/api/v1/events') {
          return CannedResponse.json(200, {
            'items': [eventDetailJson()],
            'next_cursor': null,
          });
        }
        return CannedResponse.json(200, eventDetailJson());
      });
      final dio = Dio()..httpClientAdapter = adapter;
      repo = HttpHubRepository(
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

    test('contest tabs send status, limit and cursor', () async {
      final page = await repo.contests(ContestListTab.active);
      expect(page.items.single.slug, 'kayac-ve-mineral-avi');
      expect(page.nextCursor, 'n1');
      await repo.contests(ContestListTab.upcoming, cursor: 'n1');
      final first = adapter.requests[0].uri.queryParameters;
      final second = adapter.requests[1].uri.queryParameters;
      expect(first['status'], 'active');
      expect(first['limit'], '20');
      expect(first.containsKey('cursor'), isFalse);
      expect(second['status'], 'upcoming');
      expect(second['cursor'], 'n1');
      // Public list: no token.
      expect(adapter.requests[0].headers['Authorization'], isNull);
    });

    test('contest detail, leaderboard and entries use the slug', () async {
      final detail = await repo.contest('kayac-ve-mineral-avi');
      expect(detail.me!.joined, isTrue);
      final board = await repo.leaderboard('kayac-ve-mineral-avi');
      expect(board.items, hasLength(2));
      final entries = await repo.myEntries('kayac-ve-mineral-avi');
      expect(entries.items, hasLength(2));
      expect(adapter.requests.map((r) => r.uri.path), [
        '/api/v1/contests/kayac-ve-mineral-avi',
        '/api/v1/contests/kayac-ve-mineral-avi/leaderboard',
        '/api/v1/contests/kayac-ve-mineral-avi/entries/mine',
      ]);
      expect(adapter.requests[1].uri.queryParameters['limit'], '100');
      expect(adapter.requests[0].headers['Authorization'], 'Bearer tok');
    });

    test('join posts without a body', () async {
      final me = await repo.join('kayac-ve-mineral-avi');
      expect(me.rank, 4);
      final request = adapter.requests.single;
      expect(request.method, 'POST');
      expect(request.uri.path, '/api/v1/contests/kayac-ve-mineral-avi/join');
      expect(request.body, isEmpty);
    });

    test('join on a closed contest surfaces contest_closed', () async {
      await expectLater(
        repo.join('closed'),
        throwsA(
          isA<ProblemException>().having(
            (e) => e.code,
            'code',
            'contest_closed',
          ),
        ),
      );
    });

    test('announcements and events', () async {
      final announcements = await repo.announcements();
      expect(announcements.items.single.isPinned, isFalse);
      final one = await repo.announcement(announcementJson['id']! as String);
      expect(one.title, announcementJson['title']);
      final events = await repo.events(EventListTab.past);
      expect(events.items.single.slug, 'manisa-endemik-flora-odul-toreni-2026');
      final detail = await repo.event('manisa-endemik-flora-odul-toreni-2026');
      expect(detail.gallery, hasLength(2));
      final eventsRequest = adapter.requests[2];
      expect(eventsRequest.uri.queryParameters['when'], 'past');
      expect(
        adapter.requests[1].uri.path,
        '/api/v1/announcements/${announcementJson['id']}',
      );
      expect(
        jsonEncode(adapter.requests.map((r) => r.body).toList()),
        '["","","",""]',
      );
    });
  });
}
