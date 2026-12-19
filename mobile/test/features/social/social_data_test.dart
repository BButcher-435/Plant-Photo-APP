import 'dart:convert';

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/features/profile/data/http_profile_repository.dart';
import 'package:circuif/features/profile/domain/profile_models.dart';
import 'package:circuif/features/social_graph/data/http_social_graph_repository.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../helpers/fake_http_adapter.dart';

final class _Gate implements AccessTokenGate {
  @override
  Future<T> authorized<T>(Future<T> Function(String accessToken) call) =>
      call('tok');
}

/// Shapes copied from the running Phase 4 backend (ids shortened).
const Map<String, Object?> profileJson = {
  'id': '01a287f6-edce-7a38-87b9-3611aed6411f',
  'username': 'zeynep.kelebek',
  'display_name': 'Zeynep Arslan',
  'avatar_url': null,
  'bio': 'Kelebek fotoğrafçısı.',
  'location_label': null,
  'profile_visibility': 'private',
  'follower_count': 1,
  'following_count': 1,
  'post_count': 4,
  'content_visible': false,
  'is_self': false,
  'viewer_follow_status': null,
  'follows_viewer': false,
};

const Map<String, Object?> followersJson = {
  'items': [
    {
      'user': {
        'id': 'u1',
        'username': 'zeynep.kelebek',
        'display_name': 'Zeynep Arslan',
        'avatar_url': null,
      },
      'since': '2026-12-18T07:03:57.615539Z',
      'viewer_follow_status': 'accepted',
    },
    {
      'user': {
        'id': 'u2',
        'username': 'deniz.sahin',
        'display_name': 'Deniz Şahin',
        'avatar_url': null,
      },
      'since': '2026-12-18T07:03:57.578067Z',
      'viewer_follow_status': null,
    },
  ],
  'next_cursor': 'eyJzIjoic29jaWFsLmZvbGxvd2VycyJ9',
};

const Map<String, Object?> journalEntryJson = {
  'observation_id': '01a287f7-07e1-7dde-96ab-280518c4abe2',
  'species': {
    'id': 's1',
    'scientific_name': 'Mount Sipylus',
    'common_name_tr': 'Spil Dağı',
    'common_name_en': 'Mount Sipylus',
    'category_code': 'mountain',
    'is_endemic': false,
    'is_protected': false,
    'is_location_sensitive': false,
  },
  'category_code': 'mountain',
  'observed_at': '2026-12-16T08:03:00Z',
  'is_first_of_species': true,
  'media': {'thumb_url': 'http://x/thumb.webp', 'display_url': null},
  'location': {
    'visibility': 'generalized',
    'latitude': 38.5,
    'longitude': 27.4,
    'public_altitude_m': null,
    'cell': {'h3': '873f646e3ffffff', 'resolution': 7},
  },
};

const Map<String, Object?> awardJson = {
  'id': 'a1',
  'badge': {
    'id': 'b1',
    'code': 'contest_podium',
    'name_tr': 'Yarışma Kürsüsü',
    'name_en': 'Contest Podium',
    'tier': 'gold',
    'icon_url': null,
    'is_active': true,
  },
  'awarded_at': '2026-12-18T07:04:19.987915Z',
  'contest': {
    'id': 'c1',
    'slug': 'manisa-endemik-flora-haftasi-2026',
    'title': 'Manisa Endemik Flora Haftası 2026',
    'status': 'finished',
    'finalized_at': '2026-12-18T07:03:55.963976Z',
  },
};

void main() {
  group('DTO parsing', () {
    test('ProfileOut of a private profile', () {
      final p = ProfileOut.fromJson(profileJson);
      expect(p.profileVisibility, ContentVisibility.private);
      expect(p.contentVisible, isFalse);
      expect(p.viewerFollowStatus, isNull);
      expect(p.visibleName, 'Zeynep Arslan');
      expect(p.postCount, 4);
      final pending = p.withFollow(FollowStatus.pending, 1);
      expect(pending.viewerFollowStatus, FollowStatus.pending);
      expect(pending.contentVisible, isFalse);
      expect(p.withFollow(FollowStatus.accepted, 2).contentVisible, isTrue);
    });

    test('follow lists, blocks and reports', () {
      final rows = (followersJson['items']! as List)
          .map((e) => FollowUserOut.fromJson(e as Map<String, Object?>))
          .toList();
      expect(rows.first.viewerFollowStatus, FollowStatus.accepted);
      expect(rows.last.viewerFollowStatus, isNull);
      final blocked = BlockedUserOut.fromJson({
        'user_id': 'u9',
        'user': null,
        'blocked_at': '2026-12-18T07:47:05.991059Z',
      });
      expect(blocked.user, isNull);
      expect(blocked.userId, 'u9');
      final report = MyReportOut.fromJson({
        'id': 'r1',
        'target_type': 'comment',
        'target_id': 'c1',
        'reason': 'sensitive_location',
        'status': 'reviewing',
        'created_at': '2026-12-18T07:00:00Z',
        'handled_at': null,
      });
      expect(report.reason, ReportReason.sensitiveLocation);
      expect(report.status, ReportStatus.reviewing);
      expect(report.targetType, ReportTargetType.comment);
      expect(
        ReportStatus.fromWire('escalated'),
        ReportStatus.unknown,
        reason: 'unknown response values map to unknown',
      );
    });

    test('ReportCreate sends only schema fields and drops empty details', () {
      const bare = ReportCreate(
        targetType: ReportTargetType.post,
        targetId: 'p1',
        reason: ReportReason.spam,
        details: '  ',
      );
      expect(bare.toJson(), {
        'target_type': 'post',
        'target_id': 'p1',
        'reason': 'spam',
      });
      const full = ReportCreate(
        targetType: ReportTargetType.user,
        targetId: 'u1',
        reason: ReportReason.other,
        details: 'Sahte hesap',
      );
      expect(full.toJson()['details'], 'Sahte hesap');
    });

    test('journal entry, summary, award and catalogue badge', () {
      final entry = JournalEntryOut.fromJson(journalEntryJson);
      expect(entry.isFirstOfSpecies, isTrue);
      expect(entry.species.commonNameTr, 'Spil Dağı');
      expect(entry.location.visibility, LocationVisibility.generalized);
      final summary = JournalSummaryOut.fromJson({
        'totals': {
          'observations': 12,
          'unique_species': 12,
          'first_sightings': 12,
          'endemic_species': 3,
        },
        'categories': [
          {
            'category_code': 'plant',
            'name_tr': 'Bitki',
            'name_en': 'Plant',
            'observations': 1,
            'unique_species': 1,
            'species': [
              {
                'species': journalEntryJson['species'],
                'observations': 1,
                'first_observed_at': '2026-06-15T05:20:00Z',
              },
            ],
          },
        ],
      });
      expect(summary.totals.endemicSpecies, 3);
      expect(summary.categories.single.species.single.observations, 1);
      final award = AwardOut.fromJson(awardJson);
      expect(award.badge.tier, BadgeTier.gold);
      expect(award.contest?.slug, 'manisa-endemik-flora-haftasi-2026');
      final badge = BadgeOut.fromJson({
        'id': 'b2',
        'code': 'endemic_hunter',
        'name_tr': 'Endemik Avcısı',
        'name_en': 'Endemic Hunter',
        'description_tr': null,
        'description_en': null,
        'tier': 'gold',
        'icon_url': null,
        'is_repeatable': false,
        'sort_order': 50,
        'criterion': {
          'rule_type': 'endemic_species_count',
          'params': {'threshold': 3},
        },
      });
      expect(badge.descriptionTr, isNull);
      expect(badge.criterion.intParam('threshold'), 3);
    });
  });

  group('HTTP repositories', () {
    late FakeHttpAdapter adapter;
    late ApiClient client;

    setUp(() {
      adapter = FakeHttpAdapter((request) {
        final path = request.uri.path;
        if (path.endsWith('/follow') && request.method == 'PUT') {
          return CannedResponse.json(200, {'status': 'pending'});
        }
        if (path.endsWith('/reports') && request.method == 'POST') {
          return CannedResponse.json(202, {
            'id': 'r1',
            'status': 'open',
            'created_at': '2026-12-18T08:00:00Z',
          });
        }
        if (request.method == 'DELETE' ||
            path.endsWith('/accept') ||
            path.endsWith('/decline') ||
            path.endsWith('/block')) {
          return const CannedResponse(204);
        }
        if (path.endsWith('/followers') || path.endsWith('/following')) {
          return CannedResponse.json(200, followersJson);
        }
        if (path.endsWith('/journal')) {
          return CannedResponse.json(200, {
            'items': [journalEntryJson],
            'next_cursor': null,
          });
        }
        if (path.endsWith('/badges/mine') || path.endsWith('/badges')) {
          return CannedResponse.json(200, {
            'items': path.endsWith('/mine') ? [awardJson] : <Object?>[],
            'next_cursor': null,
          });
        }
        if (path.contains('/users/missing')) {
          return CannedResponse.problem(404, 'user_not_found');
        }
        return CannedResponse.json(200, profileJson);
      });
      client = ApiClient(
        baseUrl: 'http://10.0.2.2:8000',
        gate: _Gate.new,
        dio: Dio()..httpClientAdapter = adapter,
        sleep: (_) async {},
        logRequests: false,
      );
    });

    test('graph operations use the documented methods and paths', () async {
      final repo = HttpSocialGraphRepository(client);
      expect((await repo.profile('u1')).username, 'zeynep.kelebek');
      expect(await repo.follow('u1'), FollowStatus.pending);
      await repo.unfollow('u1');
      final followers = await repo.followers('u1', cursor: 'c1');
      expect(followers.items, hasLength(2));
      expect(followers.hasMore, isTrue);
      await repo.following('u1');
      await repo.acceptRequest('u2');
      await repo.declineRequest('u3');
      await repo.removeFollower('u4');
      await repo.block('u5');
      await repo.unblock('u5');
      final calls = [
        for (final r in adapter.requests) '${r.method} ${r.uri.path}',
      ];
      expect(calls, [
        'GET /api/v1/users/u1',
        'PUT /api/v1/users/u1/follow',
        'DELETE /api/v1/users/u1/follow',
        'GET /api/v1/users/u1/followers',
        'GET /api/v1/users/u1/following',
        'POST /api/v1/me/follow-requests/u2/accept',
        'POST /api/v1/me/follow-requests/u3/decline',
        'DELETE /api/v1/me/followers/u4',
        'PUT /api/v1/users/u5/block',
        'DELETE /api/v1/users/u5/block',
      ]);
      expect(adapter.requests[3].uri.queryParameters, {
        'cursor': 'c1',
        'limit': '20',
      });
      for (final r in adapter.requests) {
        expect(r.headers['Authorization'], 'Bearer tok');
      }
    });

    test('report posts the schema body and parses the receipt', () async {
      final repo = HttpSocialGraphRepository(client);
      final receipt = await repo.report(
        const ReportCreate(
          targetType: ReportTargetType.message,
          targetId: 'm1',
          reason: ReportReason.harassment,
        ),
      );
      expect(receipt.status, ReportStatus.open);
      final request = adapter.requests.single;
      expect(request.uri.path, '/api/v1/reports');
      expect(jsonDecode(request.body), {
        'target_type': 'message',
        'target_id': 'm1',
        'reason': 'harassment',
      });
    });

    test('404 user_not_found surfaces as a problem', () async {
      final repo = HttpSocialGraphRepository(client);
      await expectLater(
        repo.profile('missing'),
        throwsA(isA<ProblemException>().having((e) => e.status, 'status', 404)),
      );
    });

    test('journal and badges: own vs other user paths', () async {
      final repo = HttpProfileRepository(client);
      await repo.journal(null, category: 'flower');
      await repo.journal('u1', cursor: 'c2');
      final awards = await repo.awards(null);
      await repo.awards('u1');
      await repo.catalogue();
      expect(awards.items.single.badge.code, 'contest_podium');
      final calls = [
        for (final r in adapter.requests) '${r.method} ${r.uri.path}',
      ];
      expect(calls, [
        'GET /api/v1/journal',
        'GET /api/v1/users/u1/journal',
        'GET /api/v1/badges/mine',
        'GET /api/v1/users/u1/badges',
        'GET /api/v1/badges',
      ]);
      expect(adapter.requests[0].uri.queryParameters, {
        'category': 'flower',
        'limit': '20',
      });
      expect(adapter.requests[2].uri.queryParameters['limit'], '50');
      expect(
        adapter.requests.last.headers.containsKey('Authorization'),
        isFalse,
        reason: 'the badge catalogue is public',
      );
    });
  });
}
