/// The app router (go_router): redirects from the session state and the
/// route table of every unit.
///
/// Shared file. Each unit adds its `GoRoute`s only inside the block marked
/// with its unit name (`BEGIN <unit> routes` / `END <unit> routes`) and its
/// imports in sorted order at the top; nothing else changes. Routes outside
/// the shell are pushed over it (`context.push(AppRoutes.x)`). Register a
/// literal path before a sibling with a parameter (see `routes.dart`).
library;

import 'package:circuif/app/home_shell.dart';
import 'package:circuif/app/photo_viewer_screen.dart';
import 'package:circuif/app/routes.dart';
import 'package:circuif/app/splash_screen.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/design_system/components/caustic_shader.dart';
import 'package:circuif/features/account/presentation/change_password_screen.dart';
import 'package:circuif/features/account/presentation/close_account_screen.dart';
import 'package:circuif/features/account/presentation/edit_profile_screen.dart';
import 'package:circuif/features/auth/presentation/login_screen.dart';
import 'package:circuif/features/auth/presentation/register_screen.dart';
import 'package:circuif/features/encyclopedia/presentation/species_detail_screen.dart';
import 'package:circuif/features/encyclopedia/presentation/species_screen.dart';
import 'package:circuif/features/feed/presentation/feed_screen.dart';
import 'package:circuif/features/help/presentation/help_screen.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/presentation/announcement_detail_screen.dart';
import 'package:circuif/features/hub/presentation/contest_detail_screen.dart';
import 'package:circuif/features/hub/presentation/contest_entries_screen.dart';
import 'package:circuif/features/hub/presentation/contest_leaderboard_screen.dart';
import 'package:circuif/features/hub/presentation/event_detail_screen.dart';
import 'package:circuif/features/hub/presentation/hub_screen.dart';
import 'package:circuif/features/map/presentation/map_screen.dart';
import 'package:circuif/features/messages/presentation/chat_screen.dart';
import 'package:circuif/features/messages/presentation/conversation_with_user_screen.dart';
import 'package:circuif/features/messages/presentation/inbox_screen.dart';
import 'package:circuif/features/moderation/presentation/moderation_queue_screen.dart';
import 'package:circuif/features/moderation/presentation/moderation_report_screen.dart';
import 'package:circuif/features/notifications/presentation/notifications_screen.dart';
import 'package:circuif/features/observations/presentation/my_observations_screen.dart';
import 'package:circuif/features/observations/presentation/observation_detail_screen.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/presentation/compose_post_screen.dart';
import 'package:circuif/features/posts/presentation/edit_post_screen.dart';
import 'package:circuif/features/posts/presentation/post_detail_screen.dart';
import 'package:circuif/features/posts/presentation/saved_screen.dart';
import 'package:circuif/features/profile/presentation/badges_screen.dart';
import 'package:circuif/features/profile/presentation/own_profile_screen.dart';
import 'package:circuif/features/profile/presentation/user_profile_screen.dart';
import 'package:circuif/features/review/presentation/review_detail_screen.dart';
import 'package:circuif/features/review/presentation/review_queue_screen.dart';
import 'package:circuif/features/settings/presentation/app_settings_screen.dart';
import 'package:circuif/features/settings/presentation/notification_settings_screen.dart';
import 'package:circuif/features/settings/presentation/privacy_settings_screen.dart';
import 'package:circuif/features/settings/presentation/settings_screen.dart';
import 'package:circuif/features/social_graph/presentation/blocked_users_screen.dart';
import 'package:circuif/features/social_graph/presentation/follow_list_screen.dart';
import 'package:circuif/features/social_graph/presentation/follow_requests_screen.dart';
import 'package:circuif/features/social_graph/presentation/my_reports_screen.dart';
import 'package:circuif/features/support/presentation/support_screens.dart';
import 'package:circuif/features/upload/presentation/capture_screen.dart';
import 'package:circuif/features/upload/presentation/location_picker_screen.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Where the router must go for [session] when [location] is requested;
/// `null` keeps the location (SCREENS.md 0.2 redirect rules):
///
/// - restoring (unknown): `/splash`,
/// - signed out: `/login` unless the location is `/login` or `/register`,
/// - signed in: away from `/splash`, `/login` and `/register` to `/feed`;
///   expert-only routes redirect non-experts and moderator-only routes
///   non-moderators to `/feed`.
String? sessionRedirect(SessionState session, Uri location) {
  final path = location.path;
  switch (session) {
    case SessionUnknown():
      return path == AppRoutes.splash ? null : AppRoutes.splash;
    case SessionSignedOut():
      return path == AppRoutes.login || path == AppRoutes.register
          ? null
          : AppRoutes.login;
    case SessionSignedIn(:final user):
      if (AppRoutes.publicPaths.contains(path)) {
        return AppRoutes.feed;
      }
      if (AppRoutes.isExpertOnly(path) && !user.isExpert) {
        return AppRoutes.feed;
      }
      if (AppRoutes.isModeratorOnly(path) && !user.isModerator) {
        return AppRoutes.feed;
      }
      return null;
  }
}

/// The app's [GoRouter], rebuilt never; it listens to the session state.
final routerProvider = Provider<GoRouter>((ref) {
  final session = ValueNotifier<SessionState>(
    ref.read(sessionControllerProvider),
  );
  ref.listen<SessionState>(
    sessionControllerProvider,
    (previous, next) => session.value = next,
  );
  final router = GoRouter(
    initialLocation: AppRoutes.splash,
    refreshListenable: session,
    redirect: (context, state) => sessionRedirect(session.value, state.uri),
    observers: [ref.watch(routeObserverProvider)],
    routes: buildAppRoutes(),
  );
  ref.onDispose(() {
    router.dispose();
    session.dispose();
  });
  return router;
});

/// The route table.
List<RouteBase> buildAppRoutes() => [
  GoRoute(
    path: AppRoutes.splash,
    builder: (context, state) => const SplashScreen(),
  ),
  GoRoute(
    path: AppRoutes.login,
    builder: (context, state) => const LoginScreen(),
  ),
  GoRoute(
    path: AppRoutes.register,
    builder: (context, state) => const RegisterScreen(),
  ),
  StatefulShellRoute.indexedStack(
    builder: (context, state, navigationShell) =>
        HomeShell(navigationShell: navigationShell),
    branches: [
      StatefulShellBranch(
        routes: [
          GoRoute(
            path: AppRoutes.feed,
            builder: (context, state) => const FeedScreen(),
          ),
        ],
      ),
      StatefulShellBranch(
        routes: [
          GoRoute(
            path: AppRoutes.map,
            builder: (context, state) => const MapScreen(),
          ),
        ],
      ),
      StatefulShellBranch(
        routes: [
          GoRoute(
            path: AppRoutes.capture,
            builder: (context, state) => const CaptureScreen(),
          ),
        ],
      ),
      StatefulShellBranch(
        routes: [
          GoRoute(
            path: AppRoutes.messages,
            builder: (context, state) => const InboxScreen(),
          ),
        ],
      ),
      StatefulShellBranch(
        routes: [
          GoRoute(
            path: AppRoutes.profile,
            builder: (context, state) => const OwnProfileScreen(),
          ),
        ],
      ),
    ],
  ),
  // BEGIN found-ui routes
  GoRoute(
    path: AppRoutes.photo,
    builder: (context, state) {
      final extra = state.extra;
      return PhotoViewerScreen(
        args: extra is PhotoViewerArgs
            ? extra
            : const PhotoViewerArgs(urls: []),
      );
    },
  ),
  // END found-ui routes
  // BEGIN w1-account routes
  GoRoute(
    path: AppRoutes.settings,
    builder: (context, state) => const SettingsScreen(),
  ),
  GoRoute(
    path: AppRoutes.settingsPrivacy,
    builder: (context, state) => const PrivacySettingsScreen(),
  ),
  GoRoute(
    path: AppRoutes.settingsNotifications,
    builder: (context, state) => const NotificationSettingsScreen(),
  ),
  GoRoute(
    path: AppRoutes.appSettings,
    builder: (context, state) => const AppSettingsScreen(),
  ),
  GoRoute(
    path: AppRoutes.accountEdit,
    builder: (context, state) => const EditProfileScreen(),
  ),
  GoRoute(
    path: AppRoutes.accountPassword,
    builder: (context, state) => const ChangePasswordScreen(),
  ),
  GoRoute(
    path: AppRoutes.accountClose,
    builder: (context, state) => const CloseAccountScreen(),
  ),
  // END w1-account routes
  // BEGIN w1-feed routes
  GoRoute(
    path: AppRoutes.postCompose,
    builder: (context, state) => const ComposePostScreen(),
  ),
  GoRoute(
    path: AppRoutes.saved,
    builder: (context, state) => const SavedScreen(),
  ),
  GoRoute(
    path: AppRoutes.postEditPattern,
    builder: (context, state) {
      final extra = state.extra;
      return EditPostScreen(
        postId: state.pathParameters['postId']!,
        initial: extra is PostCardOut ? extra : null,
      );
    },
  ),
  GoRoute(
    path: AppRoutes.postDetailPattern,
    builder: (context, state) {
      final extra = state.extra;
      return PostDetailScreen(
        postId: state.pathParameters['postId']!,
        initial: extra is PostCardOut ? extra : null,
      );
    },
  ),
  // END w1-feed routes
  // BEGIN w1-capture routes
  GoRoute(
    path: AppRoutes.captureLocation,
    builder: (context, state) => const LocationPickerScreen(),
  ),
  GoRoute(
    path: AppRoutes.myObservations,
    builder: (context, state) => const MyObservationsScreen(),
  ),
  GoRoute(
    path: AppRoutes.observationDetailPattern,
    builder: (context, state) => ObservationDetailScreen(
      observationId: state.pathParameters['observationId'] ?? '',
    ),
  ),
  // END w1-capture routes
  // BEGIN w1-messages routes
  GoRoute(
    path: AppRoutes.conversationWithUserPattern,
    builder: (context, state) => ConversationWithUserScreen(
      userId: state.pathParameters['userId'] ?? '',
    ),
  ),
  GoRoute(
    path: AppRoutes.conversationPattern,
    builder: (context, state) => ChatScreen(
      conversationId: state.pathParameters['conversationId'] ?? '',
    ),
  ),
  // END w1-messages routes
  // BEGIN w2-map routes
  // END w2-map routes
  // BEGIN w2-social routes
  GoRoute(
    path: AppRoutes.species,
    builder: (context, state) => const SpeciesScreen(),
  ),
  GoRoute(
    path: AppRoutes.speciesDetailPattern,
    builder: (context, state) =>
        SpeciesDetailScreen(speciesId: state.pathParameters['speciesId'] ?? ''),
  ),
  GoRoute(
    path: AppRoutes.followersPattern,
    builder: (context, state) => FollowListScreen(
      userId: state.pathParameters['userId'] ?? '',
      followers: true,
    ),
  ),
  GoRoute(
    path: AppRoutes.followingPattern,
    builder: (context, state) => FollowListScreen(
      userId: state.pathParameters['userId'] ?? '',
      followers: false,
    ),
  ),
  GoRoute(
    path: AppRoutes.userProfilePattern,
    builder: (context, state) =>
        UserProfileScreen(userId: state.pathParameters['userId'] ?? ''),
  ),
  GoRoute(
    path: AppRoutes.followRequests,
    builder: (context, state) => const FollowRequestsScreen(),
  ),
  GoRoute(
    path: AppRoutes.blockedUsers,
    builder: (context, state) => const BlockedUsersScreen(),
  ),
  GoRoute(
    path: AppRoutes.myReports,
    builder: (context, state) => const MyReportsScreen(),
  ),
  GoRoute(
    path: AppRoutes.badges,
    builder: (context, state) => const BadgesScreen(),
  ),
  // END w2-social routes
  // BEGIN w2-panel routes
  GoRoute(
    path: AppRoutes.notifications,
    builder: (context, state) => const NotificationsScreen(),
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
        SupportTicketScreen(ticketId: state.pathParameters['ticketId'] ?? ''),
  ),
  GoRoute(
    path: AppRoutes.review,
    builder: (context, state) => const ReviewQueueScreen(),
  ),
  GoRoute(
    path: AppRoutes.reviewDetailPattern,
    builder: (context, state) => ReviewDetailScreen(
      observationId: state.pathParameters['observationId'] ?? '',
    ),
  ),
  // END w2-panel routes
  // BEGIN w2-hub routes
  GoRoute(
    path: AppRoutes.hub,
    builder: (context, state) =>
        HubScreen(initialTab: state.uri.queryParameters['tab']),
  ),
  GoRoute(
    path: AppRoutes.contestLeaderboardPattern,
    builder: (context, state) =>
        ContestLeaderboardScreen(slug: state.pathParameters['slug'] ?? ''),
  ),
  GoRoute(
    path: AppRoutes.contestEntriesPattern,
    builder: (context, state) =>
        ContestEntriesScreen(slug: state.pathParameters['slug'] ?? ''),
  ),
  GoRoute(
    path: AppRoutes.contestDetailPattern,
    builder: (context, state) =>
        ContestDetailScreen(slug: state.pathParameters['slug'] ?? ''),
  ),
  GoRoute(
    path: AppRoutes.announcementDetailPattern,
    builder: (context, state) {
      final extra = state.extra;
      return AnnouncementDetailScreen(
        announcementId: state.pathParameters['announcementId'] ?? '',
        initial: extra is AnnouncementOut ? extra : null,
      );
    },
  ),
  GoRoute(
    path: AppRoutes.eventDetailPattern,
    builder: (context, state) =>
        EventDetailScreen(slug: state.pathParameters['slug'] ?? ''),
  ),
  // END w2-hub routes
  // BEGIN m-moderator routes
  GoRoute(
    path: AppRoutes.moderation,
    builder: (context, state) => const ModerationQueueScreen(),
  ),
  GoRoute(
    path: AppRoutes.moderationReportPattern,
    builder: (context, state) => ModerationReportScreen(
      reportId: state.pathParameters['reportId'] ?? '',
    ),
  ),
  // END m-moderator routes
];
