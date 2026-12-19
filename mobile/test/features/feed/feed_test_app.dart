import 'package:circuif/app/routes.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/social/social_fake_overrides.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/feed/feed_providers.dart';
import 'package:circuif/features/feed/presentation/feed_screen.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/presentation/compose_post_screen.dart';
import 'package:circuif/features/posts/presentation/edit_post_screen.dart';
import 'package:circuif/features/posts/presentation/post_detail_screen.dart';
import 'package:circuif/features/posts/presentation/saved_screen.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// A password the fake server accepts.
const String feedTestPassword = 'dogaseverim1';

/// A fake-mode container with the core and social fakes on [backend];
/// [feedRepository] replaces the fake feed.
ProviderContainer feedContainer(
  FakeBackend backend, {
  FeedRepository? feedRepository,
}) => ProviderContainer(
  overrides: [
    ...coreFakeOverrides(backend),
    if (feedRepository == null)
      ...socialFakeOverrides(backend)
    else ...[
      socialFakeOverrides(backend)[1],
      feedRepositoryProvider.overrideWithValue(feedRepository),
    ],
  ],
);

/// The vertical scrollable of the feed list on screen.
Finder feedScrollable() => find
    .descendant(
      of: find.byKey(const ValueKey('feed.list')),
      matching: find.byType(Scrollable),
    )
    .first;

/// Restores (nothing stored) and signs [email] in.
Future<void> feedSignIn(
  ProviderContainer container, {
  String email = 'demo@example.com',
}) async {
  final session = container.read(sessionControllerProvider.notifier);
  await session.restore();
  await session.signIn(email, feedTestPassword);
}

/// A router app with the feed unit's screens, starting at [initial]; other
/// units' routes are stand-ins showing their path.
Widget feedTestApp(ProviderContainer container, {String initial = '/feed'}) {
  Widget stub(GoRouterState state) =>
      Scaffold(body: Text('stub:${state.uri.path}'));
  final router = GoRouter(
    initialLocation: initial,
    routes: [
      GoRoute(path: AppRoutes.feed, builder: (_, _) => const FeedScreen()),
      GoRoute(
        path: AppRoutes.postCompose,
        builder: (_, _) => const ComposePostScreen(),
      ),
      GoRoute(path: AppRoutes.saved, builder: (_, _) => const SavedScreen()),
      GoRoute(
        path: AppRoutes.postEditPattern,
        builder: (_, state) => EditPostScreen(
          postId: state.pathParameters['postId']!,
          initial: state.extra is PostCardOut
              ? state.extra! as PostCardOut
              : null,
        ),
      ),
      GoRoute(
        path: AppRoutes.postDetailPattern,
        builder: (_, state) => PostDetailScreen(
          postId: state.pathParameters['postId']!,
          initial: state.extra is PostCardOut
              ? state.extra! as PostCardOut
              : null,
        ),
      ),
      GoRoute(
        path: '/observations/:observationId',
        builder: (_, state) => stub(state),
      ),
      GoRoute(path: '/users/:userId', builder: (_, state) => stub(state)),
      GoRoute(path: '/species/:speciesId', builder: (_, state) => stub(state)),
      GoRoute(path: AppRoutes.photo, builder: (_, state) => stub(state)),
      GoRoute(path: AppRoutes.capture, builder: (_, state) => stub(state)),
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
