import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/fake_api/panel/fake_panel_world.dart';
import 'package:circuif/features/notifications/domain/notification_models.dart';
import 'package:circuif/features/notifications/notifications_providers.dart';
import 'package:circuif/features/review/domain/review_models.dart';
import 'package:circuif/features/review/review_providers.dart';
import 'package:circuif/features/support/domain/support_models.dart';
import 'package:circuif/features/support/support_providers.dart';
import 'package:flutter_test/flutter_test.dart';

import 'panel_test_support.dart';

Matcher _problem(String code) =>
    throwsA(isA<ProblemException>().having((e) => e.code, 'code', code));

void main() {
  test(
    'notifications: newest first, read is idempotent, 404 for others',
    () async {
      final (container, backend, _) = await signedInPanel();
      addTearDown(container.dispose);
      final repo = container.read(notificationsRepositoryProvider);
      final page = await repo.list();
      expect(page.items, isNotEmpty);
      for (var i = 1; i < page.items.length; i++) {
        expect(
          page.items[i - 1].createdAt.isBefore(page.items[i].createdAt),
          isFalse,
        );
      }
      final unread = await repo.unreadCount();
      expect(unread, page.items.where((n) => n.isUnread).length);
      expect(
        page.items.map((n) => n.kind),
        containsAll([
          NotificationKind.observationVerified,
          NotificationKind.supportTicketAnswered,
          NotificationKind.badgeAwarded,
        ]),
      );

      final first = page.items.firstWhere((n) => n.isUnread);
      await repo.markRead(first.id);
      await repo.markRead(first.id);
      expect(await repo.unreadCount(), unread - 1);
      final unreadOnly = await repo.list(unreadOnly: true);
      expect(unreadOnly.items.every((n) => n.isUnread), isTrue);
      expect(repo.markRead('missing'), _problem('notification_not_found'));

      await repo.readAll();
      expect(await repo.unreadCount(), 0);
    },
  );

  test(
    'support: validation, creation, staff answer after a delay, close',
    () async {
      final (container, backend, _) = await signedInPanel();
      addTearDown(container.dispose);
      final repo = container.read(supportRepositoryProvider);
      final before = (await repo.list()).items.length;
      expect(
        repo.create(
          const TicketCreate(
            category: SupportCategory.bug,
            subject: 'ab',
            body: 'Yeterince uzun bir açıklama.',
          ),
        ),
        _problem('request_validation_failed'),
      );
      final created = await repo.create(
        const TicketCreate(
          category: SupportCategory.bug,
          subject: 'Uygulama donuyor',
          body: 'Fotoğraf eklerken uygulama donuyor.',
        ),
      );
      expect(created.status, TicketStatus.open);
      final list = await repo.list();
      expect(list.items.length, before + 1);
      expect(list.items.first.id, created.id);

      backend.advance(FakePanelWorld.ticketAnswerDelay);
      final answered = await repo.get(created.id);
      expect(answered.status, TicketStatus.resolved);
      expect(answered.response, isNotNull);
      final notes = await container
          .read(notificationsRepositoryProvider)
          .list();
      expect(notes.items.first.kind, NotificationKind.supportTicketAnswered);
      expect(notes.items.first.payloadString('ticket_id'), created.id);

      final closed = await repo.close(created.id);
      expect(closed.status, TicketStatus.closed);
      expect(repo.close(created.id), _problem('ticket_closed'));
      expect(repo.get('missing'), _problem('ticket_not_found'));
    },
  );

  test('support: at most ten open tickets', () async {
    final (container, _, _) = await signedInPanel();
    addTearDown(container.dispose);
    final repo = container.read(supportRepositoryProvider);
    final open = (await repo.list()).items
        .where((t) => t.status == TicketStatus.open)
        .length;
    for (var i = open; i < FakePanelWorld.maxOpenTickets; i++) {
      await repo.create(
        TicketCreate(
          category: SupportCategory.other,
          subject: 'Talep $i',
          body: 'Açıklama metni $i burada.',
        ),
      );
    }
    expect(
      repo.create(
        const TicketCreate(
          category: SupportCategory.other,
          subject: 'Bir tane daha',
          body: 'Açıklama metni burada.',
        ),
      ),
      _problem('too_many_open_tickets'),
    );
  });

  test('review: only experts, scope, oldest first', () async {
    final (user, _, _) = await signedInPanel();
    addTearDown(user.dispose);
    expect(
      user.read(reviewRepositoryProvider).queue(),
      _problem('permission_denied'),
    );

    final (container, backend, _) = await signedInPanel(
      email: 'uzman@example.com',
    );
    addTearDown(container.dispose);
    final repo = container.read(reviewRepositoryProvider);
    final page = await repo.queue();
    expect(page.items, isNotEmpty);
    final expertId = backend.userIdsByKey['expert'];
    for (final item in page.items) {
      final o = backend.observations[item.observationId]!;
      expect(o.status, ObservationStatus.expertReview);
      expect(o.ownerId, isNot(expertId));
    }
    for (var i = 1; i < page.items.length; i++) {
      expect(
        page.items[i - 1].createdAt.isAfter(page.items[i].createdAt),
        isFalse,
      );
    }
    final flowers = await repo.queue(category: 'flower');
    expect(flowers.items.every((i) => i.categoryCode == 'flower'), isTrue);
    expect((await repo.queue(category: 'rock')).items, isEmpty);
  });

  test('review: approve with version lock, species rules, reject', () async {
    final (container, backend, _) = await signedInPanel(
      email: 'uzman@example.com',
    );
    addTearDown(container.dispose);
    final repo = container.read(reviewRepositoryProvider);
    final items = (await repo.queue()).items;
    final withSpecies = items.firstWhere((i) => i.suggestedSpecies != null);
    final detail = await repo.detail(withSpecies.observationId);
    expect(detail.location.region, isNotNull);
    expect(detail.location.public, isNull);

    expect(
      repo.decide(
        withSpecies.observationId,
        ApproveDecision(versionId: detail.versionId + 1),
      ),
      _problem('stale_version'),
    );
    final out = await repo.decide(
      withSpecies.observationId,
      ApproveDecision(versionId: detail.versionId),
    );
    expect(out.status, ObservationStatus.verified);
    expect(out.verificationMethod, VerificationMethod.expert);
    expect(out.versionId, detail.versionId + 1);
    expect(
      repo.detail(withSpecies.observationId),
      _problem('observation_not_found'),
    );

    final noSpecies = items.firstWhere((i) => i.suggestedSpecies == null);
    final noDetail = await repo.detail(noSpecies.observationId);
    expect(noDetail.canApprove, isFalse);
    expect(
      repo.decide(
        noSpecies.observationId,
        ApproveDecision(versionId: noDetail.versionId),
      ),
      _problem('species_required'),
    );
    final rock = backend.species.values.firstWhere(
      (s) => s.summary.categoryCode == 'rock',
    );
    expect(
      repo.decide(
        noSpecies.observationId,
        CorrectAndApproveDecision(
          speciesId: rock.id,
          versionId: noDetail.versionId,
        ),
      ),
      _problem('species_outside_specialty'),
    );
    final rejected = await repo.decide(
      noSpecies.observationId,
      RejectDecision(
        reason: RejectionReason.lowQuality,
        versionId: noDetail.versionId,
      ),
    );
    expect(rejected.status, ObservationStatus.rejected);
    expect(rejected.rejectionReason, RejectionReason.lowQuality);
  });
}
