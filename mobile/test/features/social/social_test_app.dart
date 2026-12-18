import 'package:circuif/app/routes.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/graph/graph_fake_overrides.dart';
import 'package:circuif/fake_api/social/social_fake_overrides.dart';
import 'package:circuif/features/encyclopedia/presentation/species_detail_screen.dart';
import 'package:circuif/features/encyclopedia/presentation/species_screen.dart';
import 'package:circuif/features/profile/presentation/badges_screen.dart';
import 'package:circuif/features/profile/presentation/own_profile_screen.dart';
import 'package:circuif/features/profile/presentation/user_profile_screen.dart';
import 'package:circuif/features/social_graph/presentation/blocked_users_screen.dart';
import 'package:circuif/features/social_graph/presentation/follow_list_screen.dart';
import 'package:circuif/features/social_graph/presentation/follow_requests_screen.dart';
import 'package:circuif/features/social_graph/presentation/my_reports_screen.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// A fake-mode container with the core, social and graph fakes;
/// [species] replaces the core species override (index 4 of
/// `coreFakeOverrides`).
ProviderContainer socialContainer(FakeBackend backend, {Override? species}) {
  final core = coreFakeOverrides(backend);
  if (species != null) {
    core[4] = species;
  }
  return ProviderContainer(
    overrides: [
      ...core,
      ...socialFakeOverrides(backend),
      ...graphFakeOverrides(backend),
    ],
  );
}

/// Restores (nothing stored) and signs [email] in.
Future<void> socialSignIn(
  ProviderContainer container, {
  String email = 'demo@example.com',
}) async {
  final session = container.read(sessionControllerProvider.notifier);
  await session.restore();
  await session.signIn(email, 'dogaseverim1');
}

/// A tall test view.
void tallView(WidgetTester tester) {
  tester.view.physicalSize = const Size(480, 2400);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
}

/// A router app with the w2-social screens; other units' routes are
/// stand-ins showing their path.
Widget socialTestApp(ProviderContainer container, {required String initial}) {
  Widget stub(GoRouterState state) =>
      Scaffold(body: Text('stub:${state.uri.path}'));
  final router = GoRouter(
    initialLocation: initial,
    routes: [
      GoRoute(
        path: AppRoutes.profile,
        builder: (_, _) => const OwnProfileScreen(),
      ),
      GoRoute(
        path: AppRoutes.species,
        builder: (_, _) => const SpeciesScreen(),
      ),
      GoRoute(
        path: AppRoutes.speciesDetailPattern,
        builder: (_, state) =>
            SpeciesDetailScreen(speciesId: state.pathParameters['speciesId']!),
      ),
      GoRoute(
        path: AppRoutes.followersPattern,
        builder: (_, state) => FollowListScreen(
          userId: state.pathParameters['userId']!,
          followers: true,
        ),
      ),
      GoRoute(
        path: AppRoutes.followingPattern,
        builder: (_, state) => FollowListScreen(
          userId: state.pathParameters['userId']!,
          followers: false,
        ),
      ),
      GoRoute(
        path: AppRoutes.userProfilePattern,
        builder: (_, state) =>
            UserProfileScreen(userId: state.pathParameters['userId']!),
      ),
      GoRoute(
        path: AppRoutes.followRequests,
        builder: (_, _) => const FollowRequestsScreen(),
      ),
      GoRoute(
        path: AppRoutes.blockedUsers,
        builder: (_, _) => const BlockedUsersScreen(),
      ),
      GoRoute(
        path: AppRoutes.myReports,
        builder: (_, _) => const MyReportsScreen(),
      ),
      GoRoute(path: AppRoutes.badges, builder: (_, _) => const BadgesScreen()),
      for (final path in [
        AppRoutes.settings,
        AppRoutes.appSettings,
        AppRoutes.notifications,
        AppRoutes.help,
        AppRoutes.support,
        AppRoutes.review,
        AppRoutes.moderation,
        AppRoutes.hub,
        AppRoutes.myObservations,
        AppRoutes.accountEdit,
        AppRoutes.observationDetailPattern,
        AppRoutes.conversationWithUserPattern,
        AppRoutes.postDetailPattern,
        AppRoutes.contestDetailPattern,
        AppRoutes.photo,
        AppRoutes.login,
        AppRoutes.capture,
        AppRoutes.map,
      ])
        GoRoute(path: path, builder: (_, state) => stub(state)),
    ],
  );
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp.router(
      theme: CircuifTheme.light(),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      routerConfig: router,
    ),
  );
}
