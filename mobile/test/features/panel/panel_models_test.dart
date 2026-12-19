import 'package:circuif/app/routes.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/fake_api/panel/fake_help_content.dart';
import 'package:circuif/features/help/domain/help_models.dart';
import 'package:circuif/features/notifications/domain/notification_models.dart';
import 'package:circuif/features/notifications/presentation/notification_view.dart';
import 'package:circuif/features/review/domain/review_models.dart';
import 'package:circuif/features/support/domain/support_models.dart';
import 'package:circuif/l10n/generated/app_localizations_tr.dart';
import 'package:flutter_test/flutter_test.dart';

import 'panel_fixtures.dart';

void main() {
  final l10n = AppLocalizationsTr();

  group('NotificationOut', () {
    test('parses the backend shape with refs and actor', () {
      final n = NotificationOut.fromJson(notificationJson());
      expect(n.kind, NotificationKind.observationVerified);
      expect(n.isUnread, isTrue);
      expect(n.refs.species!.commonNameTr, 'Anemon lalesi');
      expect(n.payloadString('observation_id'), 'o1');
      expect(n.createdAt.isUtc, isTrue);

      final badge = NotificationOut.fromJson(
        notificationJson(
          kind: 'badge_awarded',
          payload: const {'badge_code': 'contest_podium', 'contest_id': null},
          refs: badgeRefs,
          readAt: '2026-12-18T08:00:00Z',
        ),
      );
      expect(badge.refs.badge!.nameTr, 'Yarışma Kürsüsü');
      expect(badge.refs.contest!.slug, 'manisa-endemik-flora-haftasi-2026');
      expect(badge.isUnread, isFalse);

      final liked = NotificationOut.fromJson(
        notificationJson(
          kind: 'post_liked',
          payload: const {'post_id': 'p1'},
          actor: actorJson,
        ),
      );
      expect(liked.actor!.visibleName, 'Mehmet Demir');
    });

    test('unknown kinds parse and read "Yeni bildirim" without a target', () {
      final n = NotificationOut.fromJson(
        notificationJson(kind: 'brand_new_kind', payload: const {}),
      );
      expect(n.kind, NotificationKind.unknown);
      expect(notificationText(l10n, n), 'Yeni bildirim');
      expect(notificationTarget(n), isNull);
    });

    test('texts follow the kind table', () {
      NotificationOut of(
        String kind,
        Map<String, Object?> payload, {
        Map<String, Object?>? actor,
        Map<String, Object?>? refs,
      }) => NotificationOut.fromJson(
        notificationJson(
          kind: kind,
          payload: payload,
          actor: actor,
          refs:
              refs ??
              const {
                'species': null,
                'badge': null,
                'contest': null,
                'announcement': null,
              },
        ),
      );

      expect(
        notificationText(l10n, NotificationOut.fromJson(notificationJson())),
        'Gözlemin doğrulandı: Anemon lalesi',
      );
      expect(
        notificationText(
          l10n,
          of('observation_rejected', {
            'observation_id': 'o1',
            'rejection_reason': 'low_quality',
          }),
        ),
        'Gözlemin reddedildi: Düşük fotoğraf kalitesi',
      );
      expect(
        notificationText(
          l10n,
          of('observation_rejected', {
            'observation_id': 'o1',
            'rejection_reason': 'duplicate',
            'revoked': true,
          }),
        ),
        'Gözleminin doğrulaması kaldırıldı: kopya fotoğraf',
      );
      expect(
        notificationText(
          l10n,
          of('contest_result', {
            'slug': 'x',
            'rank': 1,
            'score': 1.0,
            'is_winner': true,
          }),
        ),
        'Tebrikler! Yarışmayı 1. sırada bitirdin.',
      );
      expect(
        notificationText(
          l10n,
          of('contest_result', {
            'slug': 'x',
            'rank': 4,
            'score': 12.5,
            'is_winner': false,
          }),
        ),
        'Yarışma sona erdi: 4. sıra, 12,5 puan',
      );
      expect(
        notificationText(l10n, of('contest_result', {'rank': null})),
        'Yarışma sona erdi',
      );
      expect(
        notificationText(l10n, of('new_follower', {}, actor: actorJson)),
        'Mehmet Demir seni takip etmeye başladı',
      );
      expect(
        notificationText(l10n, of('post_liked', {'post_id': 'p1'})),
        'Gönderin beğenildi',
      );
    });

    test('targets open the right routes', () {
      NotificationTarget? target(String kind, Map<String, Object?> payload) =>
          notificationTarget(
            NotificationOut.fromJson(
              notificationJson(kind: kind, payload: payload, actor: actorJson),
            ),
          );
      expect(
        target('observation_in_review', {'observation_id': 'o9'})!.path,
        AppRoutes.observationDetail('o9'),
      );
      expect(
        target('post_commented', {'post_id': 'p1', 'comment_id': 'c1'})!.path,
        AppRoutes.postDetail('p1'),
      );
      expect(
        target('message_received', {'conversation_id': 'c7'})!.path,
        AppRoutes.conversation('c7'),
      );
      expect(
        target('support_ticket_answered', {'ticket_id': 't1'})!.path,
        AppRoutes.supportTicket('t1'),
      );
      expect(
        target('contest_result', {'slug': 'bahar'})!.path,
        AppRoutes.contestDetail('bahar'),
      );
      expect(
        target('new_follower', {})!.path,
        AppRoutes.userProfile('u-mehmet'),
      );
      final badge = target('badge_awarded', {'badge_code': 'x'})!;
      expect(badge.path, AppRoutes.badges);
      expect(badge.isTab, isFalse);
      final announcement = target('announcement', {'announcement_id': 'a1'})!;
      expect(announcement.path, AppRoutes.hubAnnouncements);
      expect(announcement.isTab, isFalse);
    });
  });

  group('help', () {
    test('guide and rules parse (fake content has the API shape)', () {
      final guide = HelpGuideOut.fromJson(fakeHelpGuideJson);
      expect(guide.sections, isNotEmpty);
      expect(guide.sections.first.id, 'getting_started');
      final rules = VerificationRulesOut.fromJson(fakeVerificationRulesJson);
      expect(rules.rules.first.weight, isNull);
      expect(rules.rules[2].weight, 0.5);
      expect(rules.thresholds.autoVerifyThreshold, 0.8);
      expect(
        rules.outcomes.map((o) => o.status),
        contains(ObservationStatus.expertReview),
      );
      expect(rules.rejectionReasons.first.code, RejectionReason.duplicate);
      expect(rules.locationPrivacy.sensitiveCellResolution, 6);
      expect(VerificationRulesOut.fromJson(rules.toJson()).rules.length, 5);
    });
  });

  group('support', () {
    test('TicketOut parses and TicketCreate sends only the schema keys', () {
      final t = TicketOut.fromJson(ticketJson());
      expect(t.category, SupportCategory.account);
      expect(t.status, TicketStatus.resolved);
      expect(t.status.canClose, isTrue);
      expect(t.respondedAt, isNotNull);
      final open = TicketOut.fromJson(
        ticketJson(status: 'in_progress', response: null),
      );
      expect(open.status, TicketStatus.inProgress);
      expect(open.response, isNull);
      expect(TicketStatus.fromWire('closed').canClose, isFalse);
      expect(TicketStatus.fromWire('archived'), TicketStatus.unknown);

      const create = TicketCreate(
        category: SupportCategory.bug,
        subject: 'Harita boş',
        body: 'Harita ilk açılışta boş görünüyor.',
      );
      expect(create.toJson(), {
        'category': 'bug',
        'subject': 'Harita boş',
        'body': 'Harita ilk açılışta boş görünüyor.',
      });
    });
  });

  group('review', () {
    test('queue item and detail parse the backend shape', () {
      final item = ReviewQueueItem.fromJson(queueItemJson());
      expect(item.predictedSpecies!.scientificName, 'Anemone coronaria');
      expect(item.reasons, ['low_confidence']);
      expect(item.exifDistanceKm, 0);

      final detail = ReviewDetailOut.fromJson(reviewDetailJson());
      expect(detail.versionId, 3);
      expect(detail.canApprove, isTrue);
      expect(detail.predictions[1].species, isNull);
      expect(detail.predictions[1].scientificName, 'Scilla bifolia');
      expect(detail.habitat!.distanceKm, 455);
      expect(detail.externalReference!.matched, isTrue);
      expect(detail.location.region!.resolution, 6);
      expect(detail.location.public, isNull);
      final asLocation = detail.location.region!.asLocation();
      expect(asLocation.visibility, LocationVisibility.generalized);
      expect(asLocation.cell!.h3, '862d33377ffffff');
      expect(detail.trail.single.details['passed'], isTrue);
      expect(
        detail.similar.single.observationStatus,
        ObservationStatus.verified,
      );

      final noSpecies = ReviewDetailOut.fromJson(
        reviewDetailJson(withSpecies: false),
      );
      expect(noSpecies.canApprove, isFalse);
    });

    test('decision bodies carry only the keys of their action', () {
      expect(const ApproveDecision(versionId: 7).toJson(), {
        'action': 'approve',
        'version_id': 7,
      });
      expect(const ApproveDecision(versionId: 7, comment: '  ').toJson(), {
        'action': 'approve',
        'version_id': 7,
      });
      expect(
        const RejectDecision(
          reason: RejectionReason.lowQuality,
          versionId: 7,
        ).toJson(),
        {
          'action': 'reject',
          'rejection_reason': 'low_quality',
          'version_id': 7,
        },
      );
      expect(
        const CorrectAndApproveDecision(
          speciesId: 's1',
          versionId: 7,
          comment: ' Yaprak şekli ',
        ).toJson(),
        {
          'action': 'correct_and_approve',
          'species_id': 's1',
          'version_id': 7,
          'comment': 'Yaprak şekli',
        },
      );
    });

    test('decision result parses duplicate copies', () {
      final out = ReviewDecisionOut.fromJson(decisionJson());
      expect(out.status, ObservationStatus.verified);
      expect(out.verificationMethod, VerificationMethod.expert);
      expect(out.versionId, 4);
      expect(out.duplicateCopies.single.action, 'rejected');
      final rejected = ReviewDecisionOut.fromJson(
        decisionJson(status: 'rejected'),
      );
      expect(rejected.rejectionReason, RejectionReason.lowQuality);
      expect(rejected.species, isNull);
    });
  });
}
