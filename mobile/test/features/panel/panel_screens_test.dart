import 'package:circuif/app/routes.dart';
import 'package:circuif/app/unread_badges.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/panel/fake_panel_world.dart';
import 'package:circuif/features/help/presentation/help_screen.dart';
import 'package:circuif/features/notifications/domain/notification_models.dart';
import 'package:circuif/features/notifications/notifications_providers.dart';
import 'package:circuif/features/notifications/presentation/notifications_screen.dart';
import 'package:circuif/features/review/presentation/review_detail_screen.dart';
import 'package:circuif/features/review/presentation/review_queue_screen.dart';
import 'package:circuif/features/review/review_providers.dart';
import 'package:circuif/features/support/presentation/support_screens.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import 'panel_test_support.dart';

Widget _stub(String label) => Scaffold(body: Text(label));

GoRouter _router(String initial) => GoRouter(
  initialLocation: initial,
  routes: [
    GoRoute(
      path: AppRoutes.notifications,
      builder: (context, state) => const NotificationsScreen(),
    ),
    GoRoute(
      path: AppRoutes.observationDetailPattern,
      builder: (context, state) =>
          _stub('obs:${state.pathParameters['observationId']}'),
    ),
    GoRoute(
      path: AppRoutes.help,
      builder: (context, state) => const HelpScreen(),
    ),
    GoRoute(
      path: AppRoutes.support,
      builder: (context, state) => const SupportScreen(),
    ),
    GoRoute(
      path: AppRoutes.supportNew,
      builder: (context, state) => const NewSupportTicketScreen(),
    ),
    GoRoute(
      path: AppRoutes.supportTicketPattern,
      builder: (context, state) =>
          SupportTicketScreen(ticketId: state.pathParameters['ticketId']!),
    ),
    GoRoute(
      path: AppRoutes.review,
      builder: (context, state) => const ReviewQueueScreen(),
    ),
    GoRoute(
      path: AppRoutes.reviewDetailPattern,
      builder: (context, state) => ReviewDetailScreen(
        observationId: state.pathParameters['observationId']!,
      ),
    ),
  ],
);

Widget _app(ProviderContainer container, GoRouter router) =>
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        theme: CircuifTheme.light(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        routerConfig: router,
      ),
    );

void main() {
  late ProviderContainer container;
  late FakeBackend backend;
  late FakePanelWorld world;

  Future<void> start(
    WidgetTester tester, {
    String email = 'demo@example.com',
  }) async {
    await tester.binding.setSurfaceSize(const Size(800, 1400));
    await tester.runAsync(() async {
      (container, backend, world) = await signedInPanel(email: email);
    });
  }

  Future<void> finish(WidgetTester tester) async {
    await tester.pumpWidget(const SizedBox());
    container.dispose();
    await tester.binding.setSurfaceSize(null);
  }

  Future<List<NotificationOut>> notifications(WidgetTester tester) async =>
      (await tester.runAsync(
        () => container.read(notificationsRepositoryProvider).list(),
      ))!.items;

  testWidgets('S22: tap marks read and opens the target; read-all clears', (
    tester,
  ) async {
    await start(tester);
    final router = _router(AppRoutes.notifications);
    await tester.pumpWidget(_app(container, router));
    await tester.pumpAndSettle();

    final all = await notifications(tester);
    final verified = all.firstWhere(
      (n) => n.kind == NotificationKind.observationVerified,
    );
    final unreadBefore = all.where((n) => n.isUnread).length;
    expect(
      find.byKey(ValueKey('notifications.unread.${verified.id}')),
      findsOneWidget,
    );
    expect(find.textContaining('Gözlemin doğrulandı'), findsOneWidget);

    await tester.tap(find.byKey(ValueKey('notifications.item.${verified.id}')));
    await tester.pumpAndSettle();
    expect(
      find.text('obs:${verified.payloadString('observation_id')}'),
      findsOneWidget,
    );
    expect(
      world.unreadCount(backend.requireUserById(backend.userIdsByKey['demo']!)),
      unreadBefore - 1,
    );
    expect(container.read(notificationsUnreadCountProvider), unreadBefore - 1);

    router.pop();
    await tester.pumpAndSettle();
    expect(
      find.byKey(ValueKey('notifications.unread.${verified.id}')),
      findsNothing,
    );
    await tester.tap(find.byKey(const ValueKey('notifications.readAll')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('notifications.unread.')), findsNothing);
    for (final n in all) {
      expect(
        find.byKey(ValueKey('notifications.unread.${n.id}')),
        findsNothing,
      );
    }
    expect(container.read(notificationsUnreadCountProvider), 0);

    await tester.tap(find.byKey(const ValueKey('notifications.unreadOnly')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('notifications.empty')), findsOneWidget);
    await finish(tester);
  });

  testWidgets('help shows the guide and the verification rules', (
    tester,
  ) async {
    await start(tester);
    await tester.pumpWidget(_app(container, _router(AppRoutes.help)));
    await tester.pumpAndSettle();
    expect(find.text("Circuif'e hoş geldin"), findsOneWidget);
    expect(find.textContaining('Keşfet:'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('help.tab.rules')));
    await tester.pumpAndSettle();
    expect(find.text('Görsel tür tanıma'), findsOneWidget);
    expect(find.text('Ağırlık %50'), findsOneWidget);
    await finish(tester);
  });

  testWidgets('support: list, create a ticket, open and close it', (
    tester,
  ) async {
    await start(tester);
    await tester.pumpWidget(_app(container, _router(AppRoutes.support)));
    await tester.pumpAndSettle();
    expect(find.text('Gözlemim neden uzman incelemesinde?'), findsOneWidget);
    expect(find.text('Yanıt geldi'), findsOneWidget);

    await tester.tap(find.byKey(const ValueKey('support.new')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('supportNew.submit')));
    await tester.pumpAndSettle();
    expect(find.text('Bir konu seç.'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('supportNew.category.bug')));
    await tester.enterText(
      find.descendant(
        of: find.byKey(const ValueKey('supportNew.subject')),
        matching: find.byType(EditableText),
      ),
      'Bildirim gelmiyor',
    );
    await tester.enterText(
      find.descendant(
        of: find.byKey(const ValueKey('supportNew.body')),
        matching: find.byType(EditableText),
      ),
      'Yorum yapılınca bildirim gelmiyor.',
    );
    await tester.tap(find.byKey(const ValueKey('supportNew.submit')));
    await tester.pumpAndSettle();
    expect(find.text('Destek talebin gönderildi.'), findsOneWidget);
    expect(find.text('Bildirim gelmiyor'), findsOneWidget);

    await tester.tap(find.text('Bildirim gelmiyor'));
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey('supportTicket.noResponse')),
      findsOneWidget,
    );
    await tester.tap(find.byKey(const ValueKey('supportTicket.close')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('dialog.confirm')));
    await tester.pumpAndSettle();
    expect(find.text('Talep kapatıldı.'), findsOneWidget);
    expect(find.byKey(const ValueKey('supportTicket.close')), findsNothing);
    expect(find.text('Kapatıldı'), findsOneWidget);
    await finish(tester);
  });

  testWidgets(
    'S23/S24: chips, region cell, approve in two taps, reject in three',
    (tester) async {
      await start(tester, email: 'uzman@example.com');
      await tester.pumpWidget(_app(container, _router(AppRoutes.review)));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('review.category.all')), findsOneWidget);
      for (final code in ['flower', 'plant', 'tree']) {
        expect(find.byKey(ValueKey('review.category.$code')), findsOneWidget);
      }
      final queue = (await tester.runAsync(
        () => container.read(reviewRepositoryProvider).queue(),
      ))!.items;
      final first = queue.first;
      expect(
        find.byKey(ValueKey('review.item.${first.observationId}')),
        findsOneWidget,
      );

      final approvable = queue.firstWhere((i) => i.suggestedSpecies != null);
      await tester.tap(
        find.byKey(ValueKey('review.item.${approvable.observationId}')),
      );
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('location.cell')), findsOneWidget);
      expect(find.byKey(const ValueKey('location.marker')), findsNothing);
      expect(
        find.textContaining('Konum bölgesi (yaklaşık 36 km²)'),
        findsOneWidget,
      );
      await tester.tap(find.byKey(const ValueKey('reviewDetail.approve')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('reviewDetail.confirm')));
      await tester.pumpAndSettle();
      expect(
        backend.observations[approvable.observationId]!.status,
        ObservationStatus.verified,
      );
      expect(find.text('Karar kaydedildi'), findsOneWidget);

      // The next queue item opened automatically.
      expect(find.byKey(const ValueKey('reviewDetail.body')), findsOneWidget);
      final next = queue.firstWhere(
        (i) => i.observationId != approvable.observationId,
      );
      await tester.tap(find.byKey(const ValueKey('reviewDetail.reject')));
      await tester.pumpAndSettle();
      await tester.tap(
        find.byKey(const ValueKey('reviewDetail.reason.low_quality')),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('reviewDetail.confirm')));
      await tester.pumpAndSettle();
      final rejected = backend.observations[next.observationId]!;
      expect(rejected.status, ObservationStatus.rejected);
      expect(rejected.rejectionReason, RejectionReason.lowQuality);
      await finish(tester);
    },
  );

  testWidgets('S24: approve is disabled without any species', (tester) async {
    await start(tester, email: 'uzman@example.com');
    final queue = (await tester.runAsync(
      () => container.read(reviewRepositoryProvider).queue(),
    ))!.items;
    final bare = queue.firstWhere((i) => i.suggestedSpecies == null);
    await tester.pumpWidget(
      _app(container, _router(AppRoutes.reviewDetail(bare.observationId))),
    );
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey('reviewDetail.approveHint')),
      findsOneWidget,
    );
    final approve = tester.widget<FilledButton>(
      find.descendant(
        of: find.byKey(const ValueKey('reviewDetail.approve')),
        matching: find.byType(FilledButton),
      ),
    );
    expect(approve.onPressed, isNull);
    await finish(tester);
  });
}
