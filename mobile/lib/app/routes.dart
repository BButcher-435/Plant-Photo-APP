/// Route paths of every screen of the demo (SCREENS.md 0.2 plus the
/// Phase 4 screens). Navigate only through these constants and builders:
/// `context.go(AppRoutes.feed)`, `context.push(AppRoutes.postDetail(id))`.
///
/// Route parameters are ids, slugs and enum values only; never coordinates,
/// cells or tokens (TASK.md 6.3).
///
/// Ordering note for `lib/app/router.dart`: go_router takes the first
/// matching route, so a literal path must be registered before a sibling
/// with a parameter (`/observations/mine` before
/// `/observations/:observationId`).
library;

/// Path constants and builders.
abstract final class AppRoutes {
  // found-ui: start, auth and the five shell tabs.

  /// S01 splash and session restore.
  static const String splash = '/splash';

  /// S02 login (screen of w1-account).
  static const String login = '/login';

  /// S03 register (screen of w1-account).
  static const String register = '/register';

  /// Tab "Akış" (S05).
  static const String feed = '/feed';

  /// Tab "Harita" (S06).
  static const String map = '/map';

  /// Tab "Ekle" (S07).
  static const String capture = '/capture';

  /// Tab "Mesajlar" (inbox).
  static const String messages = '/messages';

  /// Tab "Profil" (S12).
  static const String profile = '/profile';

  /// S21 full-screen photo viewer; pass `PhotoViewerArgs` as `extra`.
  static const String photo = '/photo';

  // w1-account: settings and account.

  /// Settings home (privacy, notifications, theme, account entries).
  static const String settings = '/settings';

  /// Privacy settings.
  static const String settingsPrivacy = '/settings/privacy';

  /// Notification preferences.
  static const String settingsNotifications = '/settings/notifications';

  /// Edit profile (display name, username, bio, location label, avatar).
  static const String accountEdit = '/account/edit';

  /// Password change.
  static const String accountPassword = '/account/password';

  /// Freeze and delete the account.
  static const String accountClose = '/account/close';

  /// S25 app settings (theme, licences, fake-server panel in fake mode).
  static const String appSettings = '/app-settings';

  // w1-feed: posts, comments, saved items.

  /// Post detail with comments.
  static const String postDetailPattern = '/posts/:postId';

  /// Post detail of [postId].
  static String postDetail(String postId) => '/posts/$postId';

  /// Edit an own post.
  static const String postEditPattern = '/posts/:postId/edit';

  /// Edit screen of [postId].
  static String postEdit(String postId) => '/posts/$postId/edit';

  /// Create a note or photo post.
  static const String postCompose = '/compose';

  /// Saved items (`GET /me/saved`).
  static const String saved = '/saved';

  // w1-capture: capture, own observations, observation detail.

  /// S07a manual location picker.
  static const String captureLocation = '/capture/location';

  /// S08 my observations (register before [observationDetailPattern]).
  static const String myObservations = '/observations/mine';

  /// S09 observation detail.
  static const String observationDetailPattern = '/observations/:observationId';

  /// Observation detail of [observationId].
  static String observationDetail(String observationId) =>
      '/observations/$observationId';

  // w1-messages: conversations.

  /// Chat screen of a conversation.
  static const String conversationPattern = '/conversations/:conversationId';

  /// Chat screen of [conversationId].
  static String conversation(String conversationId) =>
      '/conversations/$conversationId';

  /// Opens or creates the conversation with a user.
  static const String conversationWithUserPattern =
      '/conversations/with/:userId';

  /// Conversation with [userId] (opened or created by the screen).
  static String conversationWithUser(String userId) =>
      '/conversations/with/$userId';

  // w2-social: encyclopedia, profiles, social graph, reports.

  /// S10 species encyclopedia.
  static const String species = '/species';

  /// S11 species detail.
  static const String speciesDetailPattern = '/species/:speciesId';

  /// Species detail of [speciesId].
  static String speciesDetail(String speciesId) => '/species/$speciesId';

  /// S13 another user's profile.
  static const String userProfilePattern = '/users/:userId';

  /// Profile of [userId].
  static String userProfile(String userId) => '/users/$userId';

  /// Followers list.
  static const String followersPattern = '/users/:userId/followers';

  /// Followers of [userId].
  static String followers(String userId) => '/users/$userId/followers';

  /// Following list.
  static const String followingPattern = '/users/:userId/following';

  /// Accounts [userId] follows.
  static String following(String userId) => '/users/$userId/following';

  /// Incoming follow requests.
  static const String followRequests = '/follow-requests';

  /// Blocked users.
  static const String blockedUsers = '/blocked-users';

  /// "Şikayetlerim" (`GET /me/reports`).
  static const String myReports = '/my-reports';

  /// S14 badge catalogue.
  static const String badges = '/badges';

  // w2-panel: notifications, help, support, expert panel.

  /// S22 notifications.
  static const String notifications = '/notifications';

  /// Help home (guide and verification rules).
  static const String help = '/help';

  /// Support tickets list.
  static const String support = '/support';

  /// New support ticket.
  static const String supportNew = '/support/new';

  /// Support ticket detail.
  static const String supportTicketPattern = '/support/tickets/:ticketId';

  /// Ticket detail of [ticketId].
  static String supportTicket(String ticketId) => '/support/tickets/$ticketId';

  /// S23 expert review queue (experts only).
  static const String review = '/review';

  /// S24 review detail (experts only).
  static const String reviewDetailPattern = '/review/:observationId';

  /// Review detail of [observationId].
  static String reviewDetail(String observationId) => '/review/$observationId';

  // m-moderator: moderator panel.

  /// Moderator report queue (moderators only).
  static const String moderation = '/moderation';

  /// Report detail with the target preview and the decisions (moderators
  /// only).
  static const String moderationReportPattern = '/moderation/reports/:reportId';

  /// Report detail of [reportId].
  static String moderationReport(String reportId) =>
      '/moderation/reports/$reportId';

  // w2-hub: contests, announcements, events.

  /// S15 events hub.
  static const String hub = '/hub';

  /// S15 opened on its "Duyurular" tab (query `tab`: `contests`,
  /// `announcements` or `events`).
  static const String hubAnnouncements = '/hub?tab=announcements';

  /// S16 contest detail.
  static const String contestDetailPattern = '/contests/:slug';

  /// Contest detail of [slug].
  static String contestDetail(String slug) => '/contests/$slug';

  /// S17 contest leaderboard.
  static const String contestLeaderboardPattern = '/contests/:slug/leaderboard';

  /// Leaderboard of contest [slug].
  static String contestLeaderboard(String slug) =>
      '/contests/$slug/leaderboard';

  /// S18 my entries in a contest.
  static const String contestEntriesPattern = '/contests/:slug/entries';

  /// My entries in contest [slug].
  static String contestEntries(String slug) => '/contests/$slug/entries';

  /// S19 announcement detail.
  static const String announcementDetailPattern =
      '/announcements/:announcementId';

  /// Announcement detail of [announcementId].
  static String announcementDetail(String announcementId) =>
      '/announcements/$announcementId';

  /// S20 community event detail.
  static const String eventDetailPattern = '/events/:slug';

  /// Event detail of [slug].
  static String eventDetail(String slug) => '/events/$slug';

  /// Paths reachable without a session.
  static const Set<String> publicPaths = {splash, login, register};

  /// Path prefixes only experts may open (SCREENS.md 0.2).
  static const List<String> expertOnlyPrefixes = [review];

  /// Whether [path] needs the expert role.
  static bool isExpertOnly(String path) => expertOnlyPrefixes.any(
    (prefix) => path == prefix || path.startsWith('$prefix/'),
  );

  /// Path prefixes only moderators may open.
  static const List<String> moderatorOnlyPrefixes = [moderation];

  /// Whether [path] needs the moderator role.
  static bool isModeratorOnly(String path) => moderatorOnlyPrefixes.any(
    (prefix) => path == prefix || path.startsWith('$prefix/'),
  );
}
