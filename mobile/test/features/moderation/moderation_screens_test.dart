import 'package:circuif/app/router.dart';
import 'package:circuif/app/routes.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/graph/fake_reports.dart';
import 'package:circuif/fake_api/moderation/fake_moderation_world.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/moderation/domain/moderation_models.dart';
import 'package:circuif/features/moderation/presentation/moderation_queue_screen.dart';
import 'package:circuif/features/moderation/presentation/moderation_report_screen.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../helpers/ui_harness.dart';
import '../social/social_test_app.dart';
import 'moderation_fixtures.dart';
import 'moderation_test_support.dart';

GoRouter _router() => GoRouter(
  initialLocation: AppRoutes.moderation,
  routes: [
    GoRoute(
      path: AppRoutes.profile,
      builder: (context, state) => const Scaffold(body: Text('stub:profile')),
    ),
    GoRoute(
      path: AppRoutes.moderation,
      builder: (context, state) => const ModerationQueueScreen(),
    ),
    GoRoute(
      path: AppRoutes.moderationReportPattern,
      builder: (context, state) =>
          ModerationReportScreen(reportId: state.pathParameters['reportId']!),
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

UserMe _user(UserRole role) => UserMe(
  id: 'u1',
  email: 'demo@example.com',
  role: role,
  status: UserStatus.active,
  username: 'demo',
  displayName: null,
  avatarUrl: null,
  specialties: const [],
);

void main() {
  group('role gating', () {
    test('moderator routes redirect every other role to the feed', () {
      for (final path in [
        AppRoutes.moderation,
        AppRoutes.moderationReport('r1'),
      ]) {
        for (final role in [UserRole.user, UserRole.expert, UserRole.unknown]) {
          expect(
            sessionRedirect(SessionSignedIn(_user(role)), Uri.parse(path)),
            AppRoutes.feed,
            reason: '$role $path',
          );
        }
        expect(
          sessionRedirect(
            SessionSignedIn(_user(UserRole.moderator)),
            Uri.parse(path),
          ),
          isNull,
        );
        expect(
          sessionRedirect(const SessionSignedOut(), Uri.parse(path)),
          AppRoutes.login,
        );
      }
      expect(AppRoutes.isModeratorOnly('/moderationx'), isFalse);
      expect(
        sessionRedirect(
          SessionSignedIn(_user(UserRole.moderator)),
          Uri.parse(AppRoutes.review),
        ),
        AppRoutes.feed,
      );
    });

    for (final (email, visible) in [
      ('demo@example.com', false),
      ('uzman@example.com', false),
      (moderatorEmail, true),
    ]) {
      testWidgets('profile menu entry for $email: $visible', (tester) async {
        final backend = newTestBackend();
        final container = socialContainer(backend);
        addTearDown(container.dispose);
        await socialSignIn(container, email: email);
        tallView(tester);
        await tester.pumpWidget(
          socialTestApp(container, initial: AppRoutes.profile),
        );
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const ValueKey('profile.menu')));
        await tester.pumpAndSettle();
        final entry = find.byKey(
          const ValueKey('profile.menu.moderationPanel'),
        );
        expect(entry, visible ? findsOneWidget : findsNothing);
        if (visible) {
          await tester.tap(entry);
          await tester.pumpAndSettle();
          expect(find.text('stub:${AppRoutes.moderation}'), findsOneWidget);
        }
      });
    }
  });

  group('screens (fake mode)', () {
    late ProviderContainer container;
    late FakeBackend backend;
    late FakeModerationWorld world;

    Future<void> start(WidgetTester tester, {String? email}) async {
      await tester.binding.setSurfaceSize(const Size(800, 1600));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.runAsync(() async {
        (container, backend, world) = await signedInModeration(
          email: email ?? moderatorEmail,
        );
      });
      addTearDown(container.dispose);
      await tester.pumpWidget(_app(container, _router()));
      await tester.pumpAndSettle();
    }

    FakeReport open(bool Function(FakeReport r) test) =>
        world.reports.firstWhere((r) => r.isOpen && test(r));

    testWidgets('queue: priority order, filters and the handled history', (
      tester,
    ) async {
      await start(tester);
      final urgent = open((r) => r.reason == ReportReason.sensitiveLocation);
      expect(
        find.byKey(ValueKey('moderation.item.${urgent.id}')),
        findsOneWidget,
      );
      expect(
        find.byKey(ValueKey('moderation.item.${urgent.id}.priority')),
        findsOneWidget,
      );
      expect(find.text('Acil'), findsOneWidget);

      await tester.tap(find.byKey(const ValueKey('moderation.filter.type')));
      await tester.pumpAndSettle();
      await tester.tap(
        find.byKey(const ValueKey('moderation.filter.type.comment')),
      );
      await tester.pumpAndSettle();
      final comment = open((r) => r.targetType == ReportTargetType.comment);
      expect(
        find.byKey(ValueKey('moderation.item.${comment.id}')),
        findsOneWidget,
      );
      expect(
        find.byKey(ValueKey('moderation.item.${urgent.id}')),
        findsNothing,
      );

      await tester.tap(find.byKey(const ValueKey('moderation.filter.type')));
      await tester.pumpAndSettle();
      await tester.tap(
        find.byKey(const ValueKey('moderation.filter.type.all')),
      );
      await tester.pumpAndSettle();
      expect(
        find.byKey(ValueKey('moderation.item.${urgent.id}')),
        findsOneWidget,
      );

      await tester.tap(
        find.byKey(const ValueKey('moderation.status.dismissed')),
      );
      await tester.pumpAndSettle();
      final handled = world.reports.singleWhere(
        (r) => r.status == ReportStatus.dismissed,
      );
      expect(
        find.byKey(ValueKey('moderation.item.${handled.id}')),
        findsOneWidget,
      );
      expect(find.text('Yok sayıldı'), findsOneWidget);

      await tester.tap(
        find.byKey(const ValueKey('moderation.status.actioned')),
      );
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('moderation.empty')), findsOneWidget);
    });

    testWidgets('detail: a system report names its rule in Turkish', (
      tester,
    ) async {
      await start(tester);
      final report = open((r) => r.source == ReportSource.system);
      await tester.tap(find.byKey(ValueKey('moderation.item.${report.id}')));
      await tester.pumpAndSettle();
      expect(
        find.text('Otomatik denetim kuralı: Bağlantı sınırı'),
        findsOneWidget,
      );
      expect(find.textContaining('automatic:'), findsNothing);
      expect(find.textContaining('link_limit'), findsNothing);
    });

    testWidgets('detail: remove a post with a note; the queue reloads', (
      tester,
    ) async {
      await start(tester);
      final report = open((r) => r.reason == ReportReason.copyright);
      final post = FakeSocialStore.of(backend).posts[report.targetId]!;
      await tester.tap(find.byKey(ValueKey('moderation.item.${report.id}')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('moderationReport.summary')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('moderationReport.target')),
        findsOneWidget,
      );
      expect(find.text('Fotoğraf gönderisi'), findsOneWidget);
      expect(find.text('Bu içerik için 2 açık şikâyet'), findsOneWidget);

      await tester.tap(find.byKey(const ValueKey('moderationReport.remove')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('dialog.cancel')));
      await tester.pumpAndSettle();
      expect(post.status, ContentStatus.published);

      await tester.tap(find.byKey(const ValueKey('moderationReport.remove')));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.byKey(const ValueKey('moderation.dialog.note')),
        'Telif ihlali',
      );
      await tester.tap(find.byKey(const ValueKey('dialog.confirm')));
      await tester.pumpAndSettle();

      expect(post.status, ContentStatus.removed);
      expect(report.status, ReportStatus.actioned);
      expect(report.resolutionNote, 'Telif ihlali');
      expect(find.text('Karar kaydedildi, 2 şikâyet kapandı.'), findsOneWidget);
      expect(find.byType(ModerationQueueScreen), findsOneWidget);
      expect(
        find.byKey(ValueKey('moderation.item.${report.id}')),
        findsNothing,
      );
    });

    testWidgets('detail: ban and unban the owner after confirmation', (
      tester,
    ) async {
      await start(tester);
      final report = open((r) => r.targetType == ReportTargetType.user);
      final owner = backend.users[report.ownerId]!;
      await tester.tap(find.byKey(ValueKey('moderation.item.${report.id}')));
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('moderationReport.user.ban')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('moderation.dialog.note')),
        findsNothing,
      );
      await tester.tap(find.byKey(const ValueKey('dialog.confirm')));
      await tester.pumpAndSettle();
      expect(owner.status, UserStatus.banned);
      expect(find.text('İşlem tamamlandı.'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('moderationReport.user.unban')),
        findsOneWidget,
      );

      await tester.tap(
        find.byKey(const ValueKey('moderationReport.user.unban')),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('dialog.confirm')));
      await tester.pumpAndSettle();
      expect(owner.status, UserStatus.active);
      expect(
        find.byKey(const ValueKey('moderationReport.user.ban')),
        findsOneWidget,
      );
      expect(report.isOpen, isTrue);
    });

    testWidgets('detail: an already resolved report reloads read-only', (
      tester,
    ) async {
      await start(tester);
      final report = open((r) => r.source == ReportSource.system);
      await tester.tap(find.byKey(ValueKey('moderation.item.${report.id}')));
      await tester.pumpAndSettle();
      expect(find.text('Beklemede'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('moderationReport.post.restore')),
        findsOneWidget,
      );
      world.resolve(
        backend.userByEmail(moderatorEmail)!,
        report.id,
        const ResolveRequest(action: ModerationAction.dismiss),
      );
      await tester.tap(find.byKey(const ValueKey('moderationReport.dismiss')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('dialog.confirm')));
      await tester.pumpAndSettle();
      expect(find.text('Bu şikâyet zaten karara bağlanmış.'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('moderationReport.dismiss')),
        findsNothing,
      );
      expect(find.text('Yayında'), findsOneWidget);
    });

    testWidgets('a plain user who reaches the queue is sent back', (
      tester,
    ) async {
      await start(tester, email: 'demo@example.com');
      expect(find.text('stub:profile'), findsOneWidget);
    });

    testWidgets('a moderator demoted meanwhile loses the queue on refresh', (
      tester,
    ) async {
      await start(tester);
      final urgent = open((r) => r.reason == ReportReason.sensitiveLocation);
      expect(
        find.byKey(ValueKey('moderation.item.${urgent.id}')),
        findsOneWidget,
      );
      backend.userByEmail(moderatorEmail)!.role = UserRole.user;

      await tester.fling(
        find.byType(Scrollable).first,
        const Offset(0, 500),
        1000,
      );
      await tester.pumpAndSettle();

      expect(find.text('stub:profile'), findsOneWidget);
      expect(find.byType(ModerationQueueScreen), findsNothing);
      expect(
        find.byKey(ValueKey('moderation.item.${urgent.id}')),
        findsNothing,
      );
    });

    testWidgets('a deleted observation offers no content removal', (
      tester,
    ) async {
      await start(tester);
      final report = open((r) => r.targetType == ReportTargetType.observation);
      backend.observations[report.targetId]!.deleted = true;
      await tester.tap(find.byKey(ValueKey('moderation.item.${report.id}')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('moderationReport.target.deleted')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('moderationReport.remove')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('moderationReport.dismiss')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('moderationReport.ban')),
        findsOneWidget,
      );
    });

    testWidgets('observation preview shows no coordinates', (tester) async {
      await start(tester);
      final report = open((r) => r.targetType == ReportTargetType.observation);
      await tester.tap(find.byKey(ValueKey('moderation.item.${report.id}')));
      await tester.pumpAndSettle();
      final texts = tester
          .widgetList<Text>(find.byType(Text))
          .map((t) => t.data ?? t.textSpan?.toPlainText() ?? '')
          .join('\n');
      expect(RegExp(r'\d+[.,]\d{3,}').hasMatch(texts), isFalse);
      expect(
        find.byKey(const ValueKey('moderationReport.target.location')),
        findsOneWidget,
      );
    });
  });

  group('previews', () {
    testWidgets('message preview: only the reported message', (tester) async {
      await tester.pumpWidget(
        localizedTestApp(
          Scaffold(
            body: ModerationTargetPreview(
              target: ReportTargetPreviewOut.fromJson(messagePreviewJson()),
            ),
          ),
        ),
      );
      await tester.pump();
      expect(find.text('Fotoğraflı mesaj'), findsOneWidget);
      expect(find.text('Gönderen: @mehmet.kus'), findsOneWidget);
      expect(find.text('Bak'), findsOneWidget);
      expect(
        find.text('Yalnız şikâyet edilen mesaj gösterilir.'),
        findsOneWidget,
      );
    });

    testWidgets('a deleted message is not blamed on its sender', (
      tester,
    ) async {
      await tester.pumpWidget(
        localizedTestApp(
          Scaffold(
            body: ModerationTargetPreview(
              target: ReportTargetPreviewOut.fromJson(
                messagePreviewJson(deleted: true),
              ),
            ),
          ),
        ),
      );
      await tester.pump();
      expect(
        find.byKey(const ValueKey('moderationReport.target.deleted')),
        findsOneWidget,
      );
      expect(find.text('Silinmiş'), findsOneWidget);
      expect(find.text('Sahibi sildi'), findsNothing);
    });

    testWidgets('a deleted observation is shown as deleted', (tester) async {
      for (final deleted in [false, true]) {
        await tester.pumpWidget(
          localizedTestApp(
            Scaffold(
              body: ModerationTargetPreview(
                target: ReportTargetPreviewOut.fromJson(
                  observationPreviewJson(deleted: deleted),
                ),
              ),
            ),
          ),
        );
        await tester.pump();
        expect(
          find.byKey(const ValueKey('moderationReport.target.deleted')),
          deleted ? findsOneWidget : findsNothing,
        );
        expect(find.text('Silinmiş'), deleted ? findsOneWidget : findsNothing);
      }
    });

    testWidgets('unavailable target', (tester) async {
      await tester.pumpWidget(
        localizedTestApp(
          const Scaffold(
            body: ModerationTargetPreview(
              target: ReportTargetPreviewOut(available: false),
            ),
          ),
        ),
      );
      await tester.pump();
      expect(
        find.byKey(const ValueKey('moderationReport.target.gone')),
        findsOneWidget,
      );
    });
  });
}
