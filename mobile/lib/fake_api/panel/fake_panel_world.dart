/// Fake state of notifications, help, support tickets and the expert
/// review panel.
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_cells.dart';
import 'package:circuif/fake_api/fake_paging.dart';
import 'package:circuif/fake_api/fake_records.dart';
import 'package:circuif/fake_api/panel/fake_help_content.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/help/domain/help_models.dart';
import 'package:circuif/features/notifications/domain/notification_models.dart';
import 'package:circuif/features/review/domain/review_models.dart';
import 'package:circuif/features/support/domain/support_models.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The panel fake state on the fake backend (fake mode and tests).
final fakePanelWorldProvider = Provider<FakePanelWorld>(
  (ref) => FakePanelWorld(ref.watch(fakeBackendProvider)),
);

/// Notifications, support tickets, help content and expert review of the
/// fake world. Users, observations, species and the clock come from
/// [FakeBackend]. Seeded lazily on first use and again after a reseed.
///
/// Rules follow the API notes: notifications are per user and newest
/// first, `read` is idempotent and 404 `notification_not_found` for other
/// users' ids; tickets validate their lengths, allow at most
/// [maxOpenTickets] open ones, and a new ticket gets a staff answer after
/// [ticketAnswerDelay] of fake time (which also notifies the owner); the
/// review queue is the backend's `expert_review` observations in the
/// expert's scope, oldest first, with an optimistic `version_id` lock.
final class FakePanelWorld {
  /// Creates the world on [backend].
  FakePanelWorld(this.backend) {
    backend.addResetListener(() => _seeded = false);
  }

  /// The core fake server.
  final FakeBackend backend;

  /// Open or in-progress tickets a user may have at a time.
  static const int maxOpenTickets = 10;

  /// Fake time until staff answers a new ticket.
  static const Duration ticketAnswerDelay = Duration(seconds: 20);

  bool _seeded = false;
  final Map<String, List<NotificationOut>> _notifications = {};
  final Map<String, List<TicketOut>> _tickets = {};
  final Map<String, int> _versions = {};
  final Set<String> _awaitingAnswer = {};

  void _ensureSeeded() {
    if (_seeded) {
      return;
    }
    _seeded = true;
    _notifications.clear();
    _tickets.clear();
    _versions.clear();
    _awaitingAnswer.clear();
    _seedTickets();
    _seedNotifications();
  }

  /// Runs clock-driven events (staff answers to new tickets).
  void runDue() {
    _ensureSeeded();
    final now = backend.now;
    for (final entry in _tickets.entries) {
      final list = entry.value;
      for (var i = 0; i < list.length; i++) {
        final t = list[i];
        if (_awaitingAnswer.contains(t.id) &&
            t.status == TicketStatus.open &&
            now.difference(t.createdAt) >= ticketAnswerDelay) {
          _awaitingAnswer.remove(t.id);
          list[i] = _answer(t, now);
          _notify(entry.key, NotificationKind.supportTicketAnswered, {
            'ticket_id': t.id,
            'status': TicketStatus.resolved.wire,
          }, at: now);
        }
      }
    }
  }

  TicketOut _answer(TicketOut t, DateTime now) => TicketOut(
    id: t.id,
    category: t.category,
    subject: t.subject,
    body: t.body,
    status: TicketStatus.resolved,
    response:
        'Merhaba, talebin için teşekkürler. Konuyu inceledik; sorun '
        'giderildi. Başka bir sorunda yeni bir talep açabilirsin.',
    respondedAt: now,
    resolvedAt: now,
    createdAt: t.createdAt,
    updatedAt: now,
  );

  // ---------------------------------------------------------------- seed

  void _seedTickets() {
    final demo = backend.userIdsByKey['demo'];
    if (demo == null) {
      return;
    }
    final now = backend.now;
    final answeredAt = now.subtract(const Duration(days: 2, hours: 3));
    _tickets[demo] = [
      TicketOut(
        id: backend.nextId(),
        category: SupportCategory.bug,
        subject: 'Harita bazen boş açılıyor',
        body:
            'Harita sekmesine geçtiğimde ilk açılışta bazen hiçbir gözlem '
            'görünmüyor; yakınlaştırınca geliyor.',
        status: TicketStatus.open,
        response: null,
        respondedAt: null,
        resolvedAt: null,
        createdAt: now.subtract(const Duration(hours: 5)),
        updatedAt: now.subtract(const Duration(hours: 5)),
      ),
      TicketOut(
        id: backend.nextId(),
        category: SupportCategory.verification,
        subject: 'Gözlemim neden uzman incelemesinde?',
        body:
            'Kardelen gözlemim iki gündür uzman incelemesinde bekliyor. '
            'Bir sorun mu var?',
        status: TicketStatus.resolved,
        response:
            'Kardelen koruma altında bir tür olduğu için otomatik doğrulama '
            'yerine bir uzman onayı gerekiyor. İnceleme genellikle birkaç gün '
            'içinde tamamlanır.',
        respondedAt: answeredAt,
        resolvedAt: answeredAt,
        createdAt: now.subtract(const Duration(days: 3)),
        updatedAt: answeredAt,
      ),
    ];
  }

  void _seedNotifications() {
    final demo = backend.userIdsByKey['demo'];
    final expert = backend.userIdsByKey['expert'];
    final elif = backend.userIdsByKey['elif'];
    final can = backend.userIdsByKey['can'];
    if (demo == null || expert == null || elif == null || can == null) {
      return;
    }
    final now = backend.now;
    DateTime ago(Duration d) => now.subtract(d);

    FakeObservation? verified;
    FakeObservation? inReview;
    FakeObservation? rejected;
    for (final o in backend.observationsOf(demo)) {
      if (o.status == ObservationStatus.verified && o.speciesId != null) {
        verified ??= o;
      } else if (o.status == ObservationStatus.expertReview) {
        inReview ??= o;
      } else if (o.status == ObservationStatus.rejected) {
        rejected ??= o;
      }
    }
    String? likedPost;
    for (final p in FakeSocialStore.of(backend).posts.values) {
      if (p.authorId == demo) {
        likedPost = p.id;
        break;
      }
    }
    final answered = _tickets[demo]?.last;

    _notify(
      demo,
      NotificationKind.badgeAwarded,
      {
        'user_badge_id': backend.nextId(),
        'badge_id': 'badge-first-discovery',
        'badge_code': 'first_discovery',
        'contest_id': null,
      },
      at: ago(const Duration(days: 6)),
      read: true,
      refs: const NotificationRefsOut(
        badge: NotificationBadgeRef(
          id: 'badge-first-discovery',
          code: 'first_discovery',
          nameTr: 'İlk Keşif',
          nameEn: 'First Discovery',
          tier: 'bronze',
          iconUrl: null,
          isActive: true,
        ),
      ),
    );
    _notify(
      demo,
      NotificationKind.contestResult,
      {
        'contest_id': 'contest-bahar-biyoblitz',
        'slug': 'bahar-biyoblitz',
        'rank': 2,
        'score': 14,
        'is_winner': false,
      },
      at: ago(const Duration(days: 4)),
      read: true,
      refs: const NotificationRefsOut(
        contest: NotificationContestRef(
          slug: 'bahar-biyoblitz',
          title: 'Bahar BiyoBlitz',
        ),
      ),
    );
    if (rejected != null) {
      _notify(
        demo,
        NotificationKind.observationRejected,
        {
          'observation_id': rejected.id,
          'rejection_reason':
              (rejected.rejectionReason ?? RejectionReason.other).wire,
        },
        at: ago(const Duration(days: 3)),
        read: true,
      );
    }
    if (answered != null) {
      _notify(demo, NotificationKind.supportTicketAnswered, {
        'ticket_id': answered.id,
        'status': answered.status.wire,
      }, at: answered.respondedAt ?? ago(const Duration(days: 2)));
    }
    _notify(
      demo,
      NotificationKind.newFollower,
      const {},
      at: ago(const Duration(days: 1, hours: 2)),
      actorId: elif,
    );
    _notify(
      demo,
      NotificationKind.followRequest,
      const {},
      at: ago(const Duration(hours: 20)),
      actorId: can,
    );
    if (inReview != null) {
      _notify(demo, NotificationKind.observationInReview, {
        'observation_id': inReview.id,
      }, at: ago(const Duration(hours: 9)));
    }
    if (likedPost != null) {
      _notify(
        demo,
        NotificationKind.postLiked,
        {'post_id': likedPost},
        at: ago(const Duration(hours: 3)),
        actorId: expert,
      );
    }
    if (verified != null) {
      _notify(
        demo,
        NotificationKind.observationVerified,
        {'observation_id': verified.id, 'species_id': verified.speciesId},
        at: ago(const Duration(minutes: 40)),
        refs: NotificationRefsOut(
          species: backend.species[verified.speciesId]?.toBrief(),
        ),
      );
    }

    _notify(
      expert,
      NotificationKind.newFollower,
      const {},
      at: ago(const Duration(days: 2)),
      actorId: demo,
      read: true,
    );
    _notify(
      expert,
      NotificationKind.announcement,
      {'announcement_id': 'announcement-spring'},
      at: ago(const Duration(hours: 6)),
      refs: const NotificationRefsOut(
        announcement: NotificationAnnouncementRef(
          id: 'announcement-spring',
          title: 'Bahar BiyoBlitz başlıyor',
        ),
      ),
    );
  }

  void _notify(
    String userId,
    NotificationKind kind,
    Map<String, Object?> payload, {
    required DateTime at,
    bool read = false,
    String? actorId,
    NotificationRefsOut refs = const NotificationRefsOut(),
  }) {
    final list = _notifications.putIfAbsent(userId, () => []);
    list.insert(
      0,
      NotificationOut(
        id: backend.nextId(),
        kind: kind,
        payload: Map.unmodifiable(payload),
        actor: actorId == null ? null : backend.publicUser(actorId),
        refs: refs,
        createdAt: at,
        readAt: read ? at.add(const Duration(minutes: 5)) : null,
      ),
    );
    list.sort((a, b) => b.createdAt.compareTo(a.createdAt));
  }

  // ---------------------------------------------------------------- notifications

  /// `GET /notifications` of [user].
  CursorPage<NotificationOut> notifications(
    FakeUser user, {
    required bool unreadOnly,
    String? cursor,
    int limit = 20,
  }) {
    runDue();
    final all = _notifications[user.id] ?? const [];
    final items = unreadOnly ? all.where((n) => n.isUnread).toList() : all;
    return fakePage(
      items,
      scope: 'notifications:${user.id}:$unreadOnly',
      cursor: cursor,
      limit: limit,
    );
  }

  /// `GET /notifications/unread-count` of [user].
  int unreadCount(FakeUser user) {
    runDue();
    return (_notifications[user.id] ?? const [])
        .where((n) => n.isUnread)
        .length;
  }

  /// `POST /notifications/{id}/read`: idempotent, keeps the first time.
  void markRead(FakeUser user, String notificationId) {
    runDue();
    final list = _notifications[user.id] ?? const <NotificationOut>[];
    final index = list.indexWhere((n) => n.id == notificationId);
    if (index < 0) {
      throw const ProblemException(status: 404, code: 'notification_not_found');
    }
    if (list[index].isUnread) {
      list[index] = list[index].withReadAt(backend.now);
    }
  }

  /// `POST /notifications/read-all`.
  void readAll(FakeUser user) {
    runDue();
    final list = _notifications[user.id];
    if (list == null) {
      return;
    }
    for (var i = 0; i < list.length; i++) {
      if (list[i].isUnread) {
        list[i] = list[i].withReadAt(backend.now);
      }
    }
  }

  // ---------------------------------------------------------------- help

  /// `GET /help/guide?lang=tr`.
  HelpGuideOut guide() => HelpGuideOut.fromJson(fakeHelpGuideJson);

  /// `GET /help/verification-rules?lang=tr`.
  VerificationRulesOut verificationRules() =>
      VerificationRulesOut.fromJson(fakeVerificationRulesJson);

  // ---------------------------------------------------------------- support

  /// `GET /support/tickets` of [user], newest first.
  CursorPage<TicketOut> tickets(
    FakeUser user, {
    String? cursor,
    int limit = 20,
  }) {
    runDue();
    final list = [...?_tickets[user.id]]
      ..sort((a, b) => b.createdAt.compareTo(a.createdAt));
    return fakePage(
      list,
      scope: 'tickets:${user.id}',
      cursor: cursor,
      limit: limit,
      maxLimit: 50,
    );
  }

  /// `POST /support/tickets`.
  TicketOut createTicket(FakeUser user, TicketCreate request) {
    runDue();
    final subject = request.subject.trim();
    final body = request.body.trim();
    final subjectOk =
        subject.length >= TicketCreate.subjectMin &&
        subject.length <= TicketCreate.subjectMax &&
        !subject.contains('\n');
    final bodyOk =
        body.length >= TicketCreate.bodyMin &&
        body.length <= TicketCreate.bodyMax;
    if (!subjectOk || !bodyOk || request.category == SupportCategory.unknown) {
      throw const ProblemException(
        status: 422,
        code: 'request_validation_failed',
      );
    }
    final list = _tickets.putIfAbsent(user.id, () => []);
    final open = list.where(
      (t) =>
          t.status == TicketStatus.open || t.status == TicketStatus.inProgress,
    );
    if (open.length >= maxOpenTickets) {
      throw const ProblemException(status: 409, code: 'too_many_open_tickets');
    }
    final now = backend.now;
    final ticket = TicketOut(
      id: backend.nextId(),
      category: request.category,
      subject: subject,
      body: body,
      status: TicketStatus.open,
      response: null,
      respondedAt: null,
      resolvedAt: null,
      createdAt: now,
      updatedAt: now,
    );
    list.add(ticket);
    _awaitingAnswer.add(ticket.id);
    return ticket;
  }

  /// `GET /support/tickets/{ticket_id}` of [user].
  TicketOut ticket(FakeUser user, String ticketId) {
    runDue();
    return _requireTicket(user, ticketId).$2;
  }

  /// `POST /support/tickets/{ticket_id}/close`.
  TicketOut closeTicket(FakeUser user, String ticketId) {
    runDue();
    final (index, t) = _requireTicket(user, ticketId);
    if (t.status == TicketStatus.closed) {
      throw const ProblemException(status: 409, code: 'ticket_closed');
    }
    final now = backend.now;
    final closed = TicketOut(
      id: t.id,
      category: t.category,
      subject: t.subject,
      body: t.body,
      status: TicketStatus.closed,
      response: t.response,
      respondedAt: t.respondedAt,
      resolvedAt: t.resolvedAt,
      createdAt: t.createdAt,
      updatedAt: now,
    );
    _tickets[user.id]![index] = closed;
    return closed;
  }

  (int, TicketOut) _requireTicket(FakeUser user, String ticketId) {
    final list = _tickets[user.id] ?? const <TicketOut>[];
    final index = list.indexWhere((t) => t.id == ticketId);
    if (index < 0) {
      throw const ProblemException(status: 404, code: 'ticket_not_found');
    }
    return (index, list[index]);
  }

  // ---------------------------------------------------------------- review

  void _requireExpert(FakeUser user) {
    if (user.role != UserRole.expert) {
      throw const ProblemException(status: 403, code: 'permission_denied');
    }
  }

  bool _inScope(FakeUser expert, FakeObservation o) =>
      !o.deleted &&
      o.status == ObservationStatus.expertReview &&
      o.ownerId != expert.id &&
      (o.categoryCode == null || expert.specialties.contains(o.categoryCode));

  FakeObservation _requireReviewable(FakeUser expert, String observationId) {
    final o = backend.observations[observationId];
    if (o == null) {
      throw const ProblemException(status: 404, code: 'observation_not_found');
    }
    if (!o.deleted && o.ownerId == expert.id) {
      throw const ProblemException(status: 403, code: 'own_observation');
    }
    if (!_inScope(expert, o)) {
      throw const ProblemException(status: 404, code: 'observation_not_found');
    }
    return o;
  }

  int _version(String observationId) => _versions[observationId] ??= 3;

  ObservationSpeciesOut? _suggested(FakeObservation o) =>
      o.suggestedSpeciesId == null
      ? null
      : backend.species[o.suggestedSpeciesId]?.toBrief();

  ReviewQueueItem _queueItem(FakeObservation o) {
    final suggested = _suggested(o);
    return ReviewQueueItem(
      observationId: o.id,
      createdAt: o.createdAt,
      categoryCode: o.categoryCode,
      thumbUrl: o.imageUrl,
      predictedSpecies: suggested,
      predictedConfidence: suggested == null ? null : 0.62,
      suggestedSpecies: suggested,
      confidenceScore: suggested == null ? 0.3 : 0.58,
      reasons: suggested == null
          ? const ['no_prediction']
          : const ['low_confidence'],
      exifDistanceKm: suggested == null ? null : 5,
      isLocationSensitive: true,
    );
  }

  /// `GET /review/queue` for [expert], oldest first.
  CursorPage<ReviewQueueItem> reviewQueue(
    FakeUser expert, {
    String? category,
    String? cursor,
    int limit = 20,
  }) {
    _requireExpert(expert);
    final items =
        backend.observations.values
            .where((o) => _inScope(expert, o))
            .where((o) => category == null || o.categoryCode == category)
            .toList()
          ..sort((a, b) => a.createdAt.compareTo(b.createdAt));
    return fakePage(
      [for (final o in items) _queueItem(o)],
      scope: 'review:${expert.id}:$category',
      cursor: cursor,
      limit: limit,
    );
  }

  /// `GET /review/observations/{observation_id}` for [expert].
  ReviewDetailOut reviewDetail(FakeUser expert, String observationId) {
    _requireExpert(expert);
    final o = _requireReviewable(expert, observationId);
    final item = _queueItem(o);
    final cell = fakeCellFor(o.rawLatitude, o.rawLongitude, 6);
    final suggested = item.suggestedSpecies;
    final created = o.createdAt.add(const Duration(seconds: 6));
    return ReviewDetailOut(
      item: item,
      status: o.status,
      observedAt: o.observedAt,
      versionId: _version(o.id),
      displayUrl: o.imageUrl,
      predictions: [
        if (suggested != null)
          ReviewPredictionOut(
            species: suggested,
            scientificName: suggested.scientificName,
            confidence: 0.62,
          ),
        const ReviewPredictionOut(
          species: null,
          scientificName: 'Scilla bifolia',
          confidence: 0.21,
        ),
      ],
      habitat: ReviewHabitatOut(
        outcome: suggested == null ? 'skipped' : 'passed',
        score: suggested == null ? null : 0.7,
        explanation: suggested == null
            ? 'no species to compare'
            : 'the location is inside the range',
        speciesId: suggested?.id,
        inside: suggested == null ? null : true,
        distanceKm: suggested == null ? null : 0,
        inSeason: suggested == null ? null : false,
      ),
      externalReference: ReviewExternalReferenceOut(
        outcome: suggested == null ? 'skipped' : 'inconclusive',
        score: suggested == null ? null : 0.5,
        explanation: suggested == null
            ? 'no species to look up'
            : 'few records in this region',
        source: 'GBIF',
        matched: null,
      ),
      location: ReviewLocationOut(
        region: ReviewRegionOut(
          h3: cell.cell.h3,
          resolution: 6,
          centerLatitude: cell.centerLatitude,
          centerLongitude: cell.centerLongitude,
        ),
        public: null,
      ),
      trail: [
        ReviewTrailEntryOut(
          attempt: 1,
          seq: 0,
          step: 'content_moderation',
          ruleName: 'content_moderation',
          ruleVersion: '1',
          outcome: 'passed',
          score: null,
          weight: null,
          explanation: '2 moderation stage(s) passed',
          details: const {'passed': true},
          durationMs: 3,
          createdAt: created,
        ),
        ReviewTrailEntryOut(
          attempt: 1,
          seq: 1,
          step: 'visual_recognition',
          ruleName: 'visual_recognition',
          ruleVersion: '1',
          outcome: suggested == null ? 'inconclusive' : 'passed',
          score: suggested == null ? null : 0.62,
          weight: 0.5,
          explanation: suggested == null
              ? 'no confident prediction'
              : 'the classifier recognised the species',
          details: const {'top_k': 5, 'classifier': 'mock'},
          durationMs: 41,
          createdAt: created,
        ),
        ReviewTrailEntryOut(
          attempt: 1,
          seq: 2,
          step: 'aggregate',
          ruleName: 'aggregate',
          ruleVersion: '1',
          outcome: 'inconclusive',
          score: item.confidenceScore,
          weight: null,
          explanation: 'expert review: ${item.reasons.join(', ')}',
          details: {'threshold': 0.8, 'reasons': item.reasons},
          durationMs: 12,
          createdAt: created,
        ),
      ],
      similar: const [
        ReviewSimilarOut(
          purpose: 'species_reference',
          similarity: 0.71,
          observationId: null,
          observationStatus: null,
          observationDeleted: null,
        ),
      ],
    );
  }

  /// `POST /review/observations/{observation_id}/decision` for [expert].
  ReviewDecisionOut decide(
    FakeUser expert,
    String observationId,
    ReviewDecision decision,
  ) {
    _requireExpert(expert);
    final o = _requireReviewable(expert, observationId);
    if (decision.versionId != _version(o.id)) {
      throw const ProblemException(status: 409, code: 'stale_version');
    }
    final comment = decision.comment;
    if (comment != null && comment.length > ReviewDecision.commentMax) {
      throw const ProblemException(
        status: 422,
        code: 'request_validation_failed',
      );
    }
    final now = backend.now;
    switch (decision) {
      case ApproveDecision():
        final species = o.suggestedSpeciesId;
        if (species == null || backend.species[species] == null) {
          throw const ProblemException(status: 422, code: 'species_required');
        }
        _approve(o, species, now);
      case CorrectAndApproveDecision(:final speciesId):
        final species = backend.species[speciesId];
        if (species == null) {
          throw const ProblemException(status: 422, code: 'unknown_species');
        }
        if (!expert.specialties.contains(species.summary.categoryCode)) {
          throw const ProblemException(
            status: 422,
            code: 'species_outside_specialty',
          );
        }
        _approve(o, speciesId, now);
      case RejectDecision(:final reason):
        o.rejectionReason = reason;
        backend.setObservationStatus(o, ObservationStatus.rejected);
        _notify(o.ownerId, NotificationKind.observationRejected, {
          'observation_id': o.id,
          'rejection_reason': reason.wire,
        }, at: now);
    }
    final version = _version(o.id) + 1;
    _versions[o.id] = version;
    final species = o.speciesId == null ? null : backend.species[o.speciesId];
    return ReviewDecisionOut(
      observationId: o.id,
      status: o.status,
      species: species?.toBrief(),
      rejectionReason: o.rejectionReason,
      verificationMethod: o.verificationMethod,
      verifiedAt: o.verifiedAt,
      isLocationSensitive: species?.isSensitive ?? true,
      versionId: version,
      duplicateCopies: const [],
    );
  }

  void _approve(FakeObservation o, String speciesId, DateTime now) {
    o
      ..speciesId = speciesId
      ..categoryCode = backend.species[speciesId]?.summary.categoryCode
      ..verifiedAt = now
      ..verificationMethod = VerificationMethod.expert
      ..rejectionReason = null;
    backend.setObservationStatus(o, ObservationStatus.verified);
    _notify(
      o.ownerId,
      NotificationKind.observationVerified,
      {'observation_id': o.id, 'species_id': speciesId},
      at: now,
      refs: NotificationRefsOut(species: backend.species[speciesId]?.toBrief()),
    );
  }
}
