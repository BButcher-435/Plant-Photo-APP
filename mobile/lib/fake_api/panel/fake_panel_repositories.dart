/// Fake repositories of notifications, help, support and expert review on
/// [FakePanelWorld].
library;

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_operation.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/fake_api/fake_records.dart';
import 'package:circuif/fake_api/panel/fake_panel_world.dart';
import 'package:circuif/features/help/data/help_operations.dart';
import 'package:circuif/features/help/domain/help_models.dart';
import 'package:circuif/features/help/domain/help_repository.dart';
import 'package:circuif/features/notifications/data/notifications_operations.dart';
import 'package:circuif/features/notifications/domain/notification_models.dart';
import 'package:circuif/features/notifications/domain/notifications_repository.dart';
import 'package:circuif/features/review/data/review_operations.dart';
import 'package:circuif/features/review/domain/review_models.dart';
import 'package:circuif/features/review/domain/review_repository.dart';
import 'package:circuif/features/support/data/support_operations.dart';
import 'package:circuif/features/support/domain/support_models.dart';
import 'package:circuif/features/support/domain/support_repository.dart';

/// Shared request plumbing: latency, injected errors and the caller.
abstract base class _FakePanelRepository {
  _FakePanelRepository(this.world, this.gate);

  final FakePanelWorld world;
  final AccessTokenGate gate;

  Future<T> run<T>(ApiOperation op, T Function(FakeUser user) body) =>
      gate.authorized((token) async {
        await world.backend.call(op.id);
        return body(world.backend.userForToken(token));
      });
}

/// [NotificationsRepository] answering from the fake world.
final class FakeNotificationsRepository extends _FakePanelRepository
    implements NotificationsRepository {
  /// Creates the repository.
  FakeNotificationsRepository(super.world, super.gate);

  @override
  Future<CursorPage<NotificationOut>> list({
    bool unreadOnly = false,
    String? cursor,
    int limit = 20,
  }) => run(
    NotificationsOperations.list,
    (user) => world.notifications(
      user,
      unreadOnly: unreadOnly,
      cursor: cursor,
      limit: limit,
    ),
  );

  @override
  Future<int> unreadCount() =>
      run(NotificationsOperations.unreadCount, world.unreadCount);

  @override
  Future<void> markRead(String notificationId) => run(
    NotificationsOperations.markRead,
    (user) => world.markRead(user, notificationId),
  );

  @override
  Future<void> readAll() => run(NotificationsOperations.readAll, world.readAll);
}

/// [HelpRepository] answering from the fake world.
final class FakeHelpRepository extends _FakePanelRepository
    implements HelpRepository {
  /// Creates the repository.
  FakeHelpRepository(super.world, super.gate);

  @override
  Future<HelpGuideOut> guide() =>
      run(HelpOperations.guide, (user) => world.guide());

  @override
  Future<VerificationRulesOut> verificationRules() => run(
    HelpOperations.verificationRules,
    (user) => world.verificationRules(),
  );
}

/// [SupportRepository] answering from the fake world.
final class FakeSupportRepository extends _FakePanelRepository
    implements SupportRepository {
  /// Creates the repository.
  FakeSupportRepository(super.world, super.gate);

  @override
  Future<CursorPage<TicketOut>> list({String? cursor, int limit = 20}) => run(
    SupportOperations.list,
    (user) => world.tickets(user, cursor: cursor, limit: limit),
  );

  @override
  Future<TicketOut> create(TicketCreate request) => run(
    SupportOperations.create,
    (user) => world.createTicket(user, request),
  );

  @override
  Future<TicketOut> get(String ticketId) =>
      run(SupportOperations.get, (user) => world.ticket(user, ticketId));

  @override
  Future<TicketOut> close(String ticketId) =>
      run(SupportOperations.close, (user) => world.closeTicket(user, ticketId));
}

/// [ReviewRepository] answering from the fake world.
final class FakeReviewRepository extends _FakePanelRepository
    implements ReviewRepository {
  /// Creates the repository.
  FakeReviewRepository(super.world, super.gate);

  @override
  Future<CursorPage<ReviewQueueItem>> queue({
    String? category,
    String? cursor,
    int limit = 20,
  }) => run(
    ReviewOperations.queue,
    (user) => world.reviewQueue(
      user,
      category: category,
      cursor: cursor,
      limit: limit,
    ),
  );

  @override
  Future<ReviewDetailOut> detail(String observationId) => run(
    ReviewOperations.detail,
    (user) => world.reviewDetail(user, observationId),
  );

  @override
  Future<ReviewDecisionOut> decide(
    String observationId,
    ReviewDecision decision,
  ) => run(
    ReviewOperations.decide,
    (user) => world.decide(user, observationId, decision),
  );
}
