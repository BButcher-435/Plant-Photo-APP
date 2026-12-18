/// End-to-end run of the app against a running Phase 1-4 backend with its
/// demo seed.
///
/// Skipped unless `--dart-define=CIRCUIF_REAL_BACKEND=true` is given and the
/// shared password of the seed accounts comes from
/// `--dart-define=CIRCUIF_REAL_BACKEND_PASSWORD=...` (or the environment
/// variable of that name; it is never stored in the code):
///
/// ```sh
/// xvfb-run -a flutter test integration_test/real_backend_test.dart -d linux \
///   --dart-define=CIRCUIF_API_BASE_URL=http://127.0.0.1:8000 \
///   --dart-define=CIRCUIF_REAL_BACKEND=true \
///   --dart-define=CIRCUIF_REAL_BACKEND_PASSWORD=$SEED_PASSWORD
/// ```
///
/// Every repository is the app's HTTP implementation; only device services
/// (camera, gallery, location, secure storage) are the fakes and map tiles
/// are not loaded. The caustic background is the bundled shader, drawn as
/// one still frame (the run waits for idle frames). The flows run through the UI. Everything the run
/// creates is removed again (post, comment, messages, observation, the
/// registered account with its closed support ticket; likes, follows and
/// settings are toggled back, the run's notifications are marked read), so
/// the seed stays usable. The moderator panel is only looked at: no report
/// is resolved and nothing is removed or banned.
///
/// PNG screenshots at 412x915 logical pixels go to the folder of
/// `--dart-define=CIRCUIF_SCREENS_DIR=<absolute path>` (or the environment
/// variable of that name), else to `circuif_screens` in the temp folder.
@Timeout(Duration(minutes: 10))
library;

import 'dart:async';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:circuif/app/app.dart';
import 'package:circuif/app/env.dart';
import 'package:circuif/app/router.dart';
import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/auth/token_store.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/h3/h3_providers.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/location/nearby.dart';
import 'package:circuif/core/media/camera_capture.dart';
import 'package:circuif/core/media/gallery_picker.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/design_system/components/caustic_shader.dart';
import 'package:circuif/fake_api/fake_coarse_location.dart';
import 'package:circuif/features/account/account_providers.dart';
import 'package:circuif/features/map/application/map_controller.dart';
import 'package:circuif/features/map/map_providers.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:circuif/features/notifications/domain/notification_models.dart';
import 'package:circuif/features/notifications/notifications_providers.dart';
import 'package:circuif/features/observations/observations_providers.dart';
import 'package:circuif/features/observations/presentation/map_tiles.dart';
import 'package:circuif/features/posts/posts_providers.dart';
import 'package:circuif/features/upload/upload_providers.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:latlong2/latlong.dart';
import 'package:material_ui/material_ui.dart';

const bool _enabled = bool.fromEnvironment('CIRCUIF_REAL_BACKEND');

/// Shared password of the seed accounts of the demo backend, from the
/// define or the environment variable `CIRCUIF_REAL_BACKEND_PASSWORD`.
const String _passwordDefine = String.fromEnvironment(
  'CIRCUIF_REAL_BACKEND_PASSWORD',
);
final String _password = _passwordDefine.isNotEmpty
    ? _passwordDefine
    : Platform.environment['CIRCUIF_REAL_BACKEND_PASSWORD'] ?? '';

/// Why the real-backend group does not run, or `null` when it does.
final String? _skipReason = !_enabled
    ? 'CIRCUIF_REAL_BACKEND is not true'
    : (_password.isEmpty ? 'CIRCUIF_REAL_BACKEND_PASSWORD is not set' : null);

/// Seed accounts of the demo backend (all share [_password]).
const String _userEmail = 'ayse.yilmaz@example.org';
const String _expertEmail = 'elif.kaya@example.org';
const String _frozenEmail = 'burak.celik@example.org';
const String _moderatorEmail = 'deniz.sahin@example.org';

/// A followed public account of the seed user (follow toggles back; it
/// gets the run's message, deleted again).
const String _otherUserName = 'Can Öztürk';
const String _otherUserEmail = 'can.ozturk@example.org';
const String _otherUsername = 'can.jeoloji';

/// Phone size of the screenshots (logical pixels).
const Size _phone = Size(412, 915);

const String _screensDefine = String.fromEnvironment('CIRCUIF_SCREENS_DIR');
final String _screensDir = _screensDefine.isNotEmpty
    ? _screensDefine
    : Platform.environment['CIRCUIF_SCREENS_DIR'] ??
          '${Directory.systemTemp.path}/circuif_screens';

/// Marks the texts this run writes.
final String _run = DateTime.now().millisecondsSinceEpoch.toRadixString(36);

/// Start of the run (notifications created later are marked read again);
/// set first thing in `main`.
late final DateTime _startedAt;

final GlobalKey _shotKey = GlobalKey(debugLabel: 'screenshot');

/// Where the run wrote comments (the clean-up looks there).
final Set<String> _commentedPosts = {};

/// The observation created by the capture test (decided on by the expert).
String? _createdObservationId;

/// Whether the expert rejected it (its owner gets a notification).
bool _rejected = false;

/// The account the register test created and has not deleted yet, with
/// the passwords it may have.
String? _registeredEmail;
const List<String> _registeredPasswords = [
  'Mavi-Gol-Yuruyusu-2027',
  'Yesil-Vadi-Kosusu-2026',
];

void main() {
  final binding = IntegrationTestWidgetsFlutterBinding.ensureInitialized();
  _startedAt = DateTime.now().toUtc().subtract(const Duration(seconds: 5));

  Future<void> startApp(WidgetTester tester) async {
    await binding.setSurfaceSize(_phone);
    final caustics = await tester.runAsync(loadCausticProgram);
    await tester.pumpWidget(
      RepaintBoundary(
        key: _shotKey,
        child: ProviderScope(
          overrides: [
            tokenStoreProvider.overrideWithValue(InMemoryTokenStore()),
            galleryPickerProvider.overrideWithValue(FakeGalleryPicker()),
            cameraCaptureProvider.overrideWith((ref) => FakeCameraCapture()),
            deviceLocationServiceProvider.overrideWithValue(
              FakeDeviceLocationService(),
            ),
            // The coarse position of the fake device: Spil Dağı, its
            // resolution-6 cell computed with the native H3 library.
            coarseLocationServiceProvider.overrideWith(
              (ref) => FakeCoarseLocationService(
                ref.watch(h3ServiceProvider),
                permissionPromptPending: true,
              ),
            ),
            causticRuntimeProvider.overrideWithValue(
              CausticRuntime(program: caustics),
            ),
            mapTilesEnabledProvider.overrideWithValue(false),
            observationMapTilesEnabledProvider.overrideWithValue(false),
          ],
          child: const CircuifApp(),
        ),
      ),
    );
  }

  group('real backend', skip: _skipReason, () {
    tearDownAll(_cleanUp);

    testWidgets('frozen account: the reactivate dialog (not reactivated)', (
      tester,
    ) async {
      await startApp(tester);
      await _waitFor(tester, _key('login.email'));
      await _shot(tester, '23_login');
      await _login(tester, _frozenEmail);
      await _waitFor(tester, _key('login.frozenDialog'));
      expect(_key('login.reactivate'), findsOneWidget);
      await _shot(tester, '15_frozen_dialog');
      await _tap(tester, _key('login.frozenDialog.cancel'));
      await _waitGone(tester, _key('login.frozenDialog'));
      expect(_key('login.submit'), findsOneWidget);
      expect(_session(tester), isA<SessionSignedOut>());
    });

    testWidgets('feed: home and explore, like and unlike, a comment and a '
        'note post', (tester) async {
      await startApp(tester);
      await _loginAndWaitForFeed(tester, _userEmail);
      await _shot(tester, '01_feed');

      // Like and unlike the first card of the home feed.
      final like = _keyPrefix('feed.like.').first;
      final postId = _keyValue(tester, like).substring('feed.like.'.length);
      final countKey = _key('feed.likeCount.$postId');
      final before = _countText(tester, countKey);
      await _tap(tester, _key('feed.like.$postId'));
      await _waitUntil(
        tester,
        () => _countText(tester, countKey) == before + 1,
      );
      await _waitIdle(tester);
      await _tap(tester, _key('feed.like.$postId'));
      await _waitUntil(tester, () => _countText(tester, countKey) == before);
      await _waitIdle(tester);
      final server = await _container(tester)
          .read(postRepositoryProvider)
          .get(postId);
      expect(server.post.likeCount, before);

      // Explore feed.
      await _tap(tester, _key('feed.tab.explore'));
      await _waitFor(
        tester,
        find.descendant(
          of: _key('feed.explore.list'),
          matching: _keyPrefix('feed.item.'),
        ),
      );
      await _shot(tester, '16_explore');
      await _tap(tester, _key('feed.tab.home'));

      // "Yakınımda": the explanation first, then both feeds ranked by the
      // fake device's resolution-6 cell (`near`); turned off again.
      await _tap(tester, _key('feed.near'));
      await _waitFor(tester, _key('locationRationale.body.nearbyFeed'));
      await _shot(tester, '24_nearby_rationale');
      await _tap(tester, _key('capture.locationRationale.continue'));
      await _waitFor(tester, _key('feed.near.active'));
      final nearContainer = _container(tester);
      expect(nearContainer.read(nearbyProvider).cell, isNotNull);
      await _waitFor(
        tester,
        find.descendant(
          of: _key('feed.home.list'),
          matching: _keyPrefix('feed.item.'),
        ),
      );
      await _waitIdle(tester);
      await _shot(tester, '25_feed_nearby');
      await _tap(tester, _key('feed.near'));
      await _waitGone(tester, _key('feed.near.active'));
      expect(nearContainer.read(nearbyProvider).enabled, isFalse);
      await _waitFor(
        tester,
        find.descendant(
          of: _key('feed.home.list'),
          matching: _keyPrefix('feed.item.'),
        ),
      );

      // Post detail with a new comment, then the comment is deleted again.
      await _tap(tester, _key('feed.comments.$postId'));
      await _waitFor(tester, _key('postDetail.item.$postId'));
      final comment = 'Gerçek sunucu yorumu $_run';
      await tester.enterText(_key('postDetail.input'), comment);
      await tester.pump();
      _commentedPosts.add(postId);
      await _tap(tester, _key('postDetail.send'));
      final commentRow = find.ancestor(
        of: find.text(comment),
        matching: _keyPrefix('postDetail.comment.'),
      );
      await _scrollTo(tester, commentRow, _key('postDetail.screen'));
      final commentId = _keyValue(
        tester,
        commentRow.first,
      ).substring('postDetail.comment.'.length);
      await tester.ensureVisible(commentRow.first);
      await _shot(tester, '02_post_detail');
      await _tap(tester, _key('postDetail.deleteComment.$commentId'));
      await _tap(tester, _key('dialog.confirm'));
      await _waitGone(tester, find.text(comment));
      await _back(tester);

      // A note post appears on top of the home feed and is deleted again.
      await _waitFor(tester, _key('feed.screen'));
      await _tap(tester, _key('feed.compose'));
      await _waitFor(tester, _key('compose.screen'));
      final note = 'Gerçek sunucu notu $_run: Spil Dağı yürüyüşü.';
      await tester.enterText(_key('compose.body'), note);
      await tester.pump();
      await _tap(tester, _key('compose.submit'));
      await _waitGone(tester, _key('compose.screen'));
      final noteCard = find.ancestor(
        of: find.text(note),
        matching: _keyPrefix('feed.item.'),
      );
      // The new post is prepended: scroll the home feed back to the top.
      await _scrollTo(
        tester,
        noteCard,
        _key('feed.home.list'),
        step: const Offset(0, 400),
      );
      final notePostId = _keyValue(
        tester,
        noteCard.first,
      ).substring('feed.item.'.length);
      await _tap(tester, _key('feed.menu.$notePostId'));
      await _tap(tester, _key('feed.menu.delete.$notePostId'));
      await _tap(tester, _key('dialog.confirm'));
      await _waitGone(tester, find.text(note));
    });

    testWidgets('capture: the fixture photo becomes an observation in my '
        'observations', (tester) async {
      await startApp(tester);
      await _loginAndWaitForFeed(tester, _userEmail);
      await _tap(tester, _key('nav.capture'));
      await _waitFor(tester, _key('capture.screen'));
      await _tap(tester, _key('capture.gallery'));
      await _waitFor(tester, _key('capture.review'));
      // The fixture carries EXIF GPS: no species, so it goes to review.
      await _tap(tester, _key('capture.extras'));
      await _tap(tester, _key('capture.category.flower'));
      await tester.enterText(
        _key('capture.note'),
        'Gerçek sunucu gözlemi $_run',
      );
      await tester.pump();
      await tester.ensureVisible(_key('capture.photo'));
      await _shot(tester, '03_capture_review');
      await _tap(tester, _key('capture.submit'));
      await _waitFor(
        tester,
        _key('obsDetail.screen'),
        timeout: const Duration(seconds: 60),
      );
      final path = _location(tester);
      expect(path, startsWith('/observations/'));
      final id = path.substring('/observations/'.length);
      _createdObservationId = id;
      await _waitFor(tester, _key('obsDetail.status'));
      await _shot(tester, '14_observation_detail');
      await _back(tester);

      await _tap(tester, _key('capture.myObservations'));
      await _waitFor(tester, _key('myObs.screen'));
      await _waitFor(tester, _key('myObs.item.$id'));
      // The worker sends an observation without a species to review.
      final repo = _container(tester).read(observationRepositoryProvider);
      final end = DateTime.now().add(const Duration(seconds: 30));
      var status = (await repo.get(id)).status;
      while (status != ObservationStatus.expertReview &&
          DateTime.now().isBefore(end)) {
        await _pumpFor(tester, const Duration(milliseconds: 500));
        status = (await repo.get(id)).status;
      }
      expect(status, ObservationStatus.expertReview);
      await _shot(tester, '04_my_observations');
    });

    testWidgets('map: heatmap over Turkey, then points of the densest cell; '
        'species search and species page', (tester) async {
      await startApp(tester);
      await _loginAndWaitForFeed(tester, _userEmail);
      await _tap(tester, _key('nav.map'));
      await _waitFor(tester, _key('map.screen'));
      await _waitFor(tester, _key('map.heatmap'));
      expect(_key('map.zoomIn'), findsNothing);
      await _shot(tester, '22_map_turkey');
      final container = _container(tester);

      // "Konumuma git": the map's own explanation, then the camera moves to
      // the centre of the device's resolution-6 cell; the feed's
      // "Yakınımda" stays off.
      await _tap(tester, _key('map.myLocation'));
      await _waitFor(tester, _key('locationRationale.body.nearbyMap'));
      await _tap(tester, _key('capture.locationRationale.continue'));
      await _waitUntil(
        tester,
        () => container.read(nearbyProvider).cell != null,
      );
      expect(container.read(nearbyProvider).enabled, isFalse);
      await _waitUntil(tester, () {
        final state = container.read(mapControllerProvider);
        return !state.loading && state.loaded;
      });
      await _waitIdle(tester);
      await _shot(tester, '26_map_my_location');

      // "Yakında neler var?": discoverable species and recent observations
      // for the map centre (the feed option is off).
      await _tap(tester, _key('map.nearbyButton'));
      await _waitFor(tester, _key('map.sheet'));
      await _waitUntil(
        tester,
        () =>
            _key('map.sheet.discoverable.list').evaluate().isNotEmpty ||
            _key('map.sheet.discoverable.empty').evaluate().isNotEmpty ||
            _key('map.sheet.discoverable.error').evaluate().isNotEmpty,
      );
      expect(_key('map.sheet.discoverable.error'), findsNothing);
      await _shot(tester, '27_map_nearby_sheet');
      await tester.tapAt(const Offset(10, 10));
      await _waitGone(tester, _key('map.sheet'));

      final cells = container.read(mapControllerProvider).heatmap!.cells;
      expect(cells, isNotEmpty);
      final densest = cells.reduce((a, b) => a.count >= b.count ? a : b);
      final map = tester.widget<FlutterMap>(_key('map.view'));
      map.mapController!.move(
        LatLng(densest.center.latitude, densest.center.longitude),
        10,
      );
      await _waitUntil(tester, () {
        final observations = container.read(mapControllerProvider);
        return !observations.loading &&
            (_keyPrefix('map.point.').evaluate().isNotEmpty ||
                _keyPrefix('map.area.').evaluate().isNotEmpty ||
                _keyPrefix('map.cluster.').evaluate().isNotEmpty);
      });
      await _shot(tester, '05_map');

      // Species search (encyclopedia from the profile menu).
      await _tap(tester, _key('nav.profile'));
      await _waitFor(tester, _key('profile.screen'));
      await _tap(tester, _key('profile.menu'));
      await _tap(tester, _key('profile.menu.species'));
      await _waitFor(tester, _key('species.screen'));
      await tester.enterText(_key('species.search'), 'anemon');
      await tester.pump();
      // Let the debounced search replace the first page.
      await _pumpFor(tester, const Duration(seconds: 2));
      final hit = find.ancestor(
        of: find.text('Anemon lalesi'),
        matching: _keyPrefix('species.item.'),
      );
      await _waitFor(tester, hit);
      await _tap(tester, hit);
      await _waitFor(tester, _key('speciesDetail.screen'));
      await _waitFor(tester, _key('speciesDetail.months'));
      await _shot(tester, '06_species');
    });

    testWidgets('profiles: own counts and saved items; another user with '
        'unfollow and follow; a message seen after a sync', (tester) async {
      await startApp(tester);
      await _loginAndWaitForFeed(tester, _userEmail);
      await _tap(tester, _key('nav.profile'));
      await _waitFor(tester, _key('profile.screen'));
      await _waitUntil(
        tester,
        () =>
            find
                .descendant(
                  of: _key('profile.followers'),
                  matching: find.text('-'),
                )
                .evaluate()
                .isEmpty &&
            _keyPrefix('profilePosts.item.').evaluate().isNotEmpty,
      );
      await _shot(tester, '07_own_profile');

      // Another user's profile through the following list.
      await _tap(tester, _key('profile.following'));
      final row = find.ancestor(
        of: find.text(_otherUserName),
        matching: _keyPrefix('follows.item.'),
      );
      await _waitFor(tester, row);
      await _tap(tester, row);
      await _waitFor(tester, _key('userProfile.screen'));
      await _waitFor(tester, _key('userProfile.follow'));
      final following = _buttonText(tester, _key('userProfile.follow'));
      await _shot(tester, '12_user_profile');
      await _tap(tester, _key('userProfile.follow'));
      await _tap(tester, _key('dialog.confirm'));
      await _waitUntil(
        tester,
        () => _buttonText(tester, _key('userProfile.follow')) != following,
      );
      await _waitIdle(tester);
      await _tap(tester, _key('userProfile.follow'));
      await _waitUntil(
        tester,
        () => _buttonText(tester, _key('userProfile.follow')) == following,
      );
      await _waitIdle(tester);

      // A message in the conversation with that user.
      await _tap(tester, _key('userProfile.message'));
      await _waitFor(tester, _key('chat.screen'));
      await _waitFor(tester, _key('chat.input'));
      final text = 'Gerçek sunucu mesajı $_run';
      await tester.enterText(_key('chat.input'), text);
      await tester.pump();
      await _tap(tester, _key('chat.send'));
      final sent = find.ancestor(
        of: find.text(text),
        matching: _keyPrefix('chat.message.'),
      );
      await _waitFor(tester, sent);
      // A few sync rounds keep the confirmed message.
      await _pumpFor(tester, const Duration(seconds: 4));
      expect(sent, findsOneWidget);
      await _back(tester);
      await _waitFor(tester, _key('userProfile.screen'));
      await _back(tester);
      await _back(tester);
      await _waitFor(tester, _key('profile.tab.saved'));

      // Saved items of the own profile.
      await _tap(tester, _key('profile.tab.saved'));
      await _waitFor(tester, _keyPrefix('saved.item.'));
      await _shot(tester, '17_saved');

      // The inbox lists the conversation; re-opening it loads the message
      // from the server.
      await _tap(tester, _key('nav.messages'));
      await _waitFor(tester, _key('inbox.screen'));
      final conversation = find.ancestor(
        of: find.text(_otherUserName),
        matching: _keyPrefix('inbox.item.'),
      );
      await _waitFor(tester, conversation);
      await _shot(tester, '19_inbox');
      await _tap(tester, conversation);
      await _waitFor(tester, sent);

      // A photo (upload purpose `message`) and an own observation card.
      Set<String> messageKeys() => {
        for (final e in _keyPrefix('chat.message.').evaluate())
          (e.widget.key! as ValueKey<String>).value,
      };
      var before = messageKeys();
      await _tap(tester, _key('chat.attach'));
      await _tap(tester, _key('chat.attach.photo'));
      await _waitUntil(
        tester,
        () => messageKeys().difference(before).isNotEmpty,
        timeout: const Duration(seconds: 40),
        what: 'photo message',
      );
      final photo = messageKeys().difference(before).single;
      before = messageKeys();
      await _tap(tester, _key('chat.attach'));
      await _tap(tester, _key('chat.attach.observation'));
      await _waitFor(tester, _key('chat.share.sheet'));
      await _tap(tester, _keyPrefix('chat.share.item.'));
      await _waitUntil(
        tester,
        () => messageKeys().difference(before).isNotEmpty,
        what: 'observation card',
      );
      final card = messageKeys().difference(before).single;
      await _waitFor(tester, _keyPrefix('chat.observation.'));
      await _shot(tester, '08_chat');

      for (final message in [_key(card), _key(photo), sent]) {
        await tester.longPress(message.first);
        await tester.pump();
        await _tap(tester, _key('dialog.confirm'));
        await _waitUntil(
          tester,
          () => find
              .descendant(of: message, matching: find.byType(Image))
              .evaluate()
              .isEmpty,
        );
      }
      await _waitGone(tester, find.text(text));
      await _waitGone(tester, _keyPrefix('chat.observation.'));
    });

    testWidgets('panel: notifications, support tickets, a settings change '
        'and revert, logout', (tester) async {
      await startApp(tester);
      await _loginAndWaitForFeed(tester, _userEmail);
      await _tap(tester, _key('nav.profile'));
      await _waitFor(tester, _key('profile.screen'));

      await _tap(tester, _key('profile.notifications'));
      await _waitFor(tester, _keyPrefix('notifications.item.'));
      await _shot(tester, '13_notifications');
      await _back(tester);

      await _tap(tester, _key('profile.menu'));
      await _tap(tester, _key('profile.menu.support'));
      // The seed user's tickets (a new one is created by the new-account
      // test: tickets cannot be deleted and have a daily limit).
      await _expectLoaded(tester, _loadedIn('support.'));
      await _back(tester);

      // Settings: the public journal switch is changed and changed back.
      await _tap(tester, _key('profile.menu'));
      await _tap(tester, _key('profile.menu.settings'));
      await _waitFor(tester, _key('settings.screen'));
      await _shot(tester, '09_settings');
      await _tap(tester, _key('settings.privacy'));
      await _waitFor(tester, _key('privacy.journal'));
      final before = _switchValue(tester, _key('privacy.journal'));
      await _tap(tester, _key('privacy.journal'));
      await _waitUntil(
        tester,
        () => _switchValue(tester, _key('privacy.journal')) == !before,
      );
      await _waitIdle(tester);
      await _shot(tester, '18_privacy');
      await _tap(tester, _key('privacy.journal'));
      await _waitUntil(
        tester,
        () => _switchValue(tester, _key('privacy.journal')) == before,
      );
      await _waitIdle(tester);
      await _back(tester);

      await _tap(tester, _key('settings.signOut'));
      await _tap(tester, _key('dialog.confirm'));
      await _waitFor(tester, _key('login.submit'));
      expect(_session(tester), isA<SessionSignedOut>());
    });

    testWidgets('a new account: register, a support ticket, change the '
        'password, delete the account', (tester) async {
      final email = 'mobil.$_run@example.org';
      final first = _registeredPasswords[1];
      final second = _registeredPasswords[0];
      await startApp(tester);
      await _tap(tester, _key('login.toRegister'));
      await _waitFor(tester, _key('register.email'));
      await tester.enterText(_key('register.email'), email);
      await tester.enterText(_key('register.username'), 'mobil_$_run');
      await tester.enterText(_key('register.password'), first);
      await tester.enterText(_key('register.passwordConfirm'), first);
      await tester.pump();
      _registeredEmail = email;
      await _tap(tester, _key('register.submit'));
      await _waitFor(tester, _key('feed.screen'));
      // A new account's home feed falls back to public content.
      await _expectLoaded(
        tester,
        find.descendant(
          of: _key('feed.home.list'),
          matching: _loadedIn('feed.'),
        ),
      );
      expect(_session(tester), isA<SessionSignedIn>());

      // A support ticket is created, opened and closed.
      await _tap(tester, _key('nav.profile'));
      await _tap(tester, _key('profile.menu'));
      await _tap(tester, _key('profile.menu.support'));
      await _waitFor(tester, _key('support.new'));
      await _tap(tester, _key('support.new'));
      await _tap(tester, _key('supportNew.category.bug'));
      final subject = 'Gerçek sunucu talebi $_run';
      await tester.enterText(_key('supportNew.subject'), subject);
      await tester.enterText(
        _key('supportNew.body'),
        'Uygulama gerçek sunucuyla uçtan uca denendi; bu talep kapatılacak.',
      );
      await tester.pump();
      await _tap(tester, _key('supportNew.submit'));
      final ticket = find.ancestor(
        of: find.text(subject),
        matching: _keyPrefix('support.item.'),
      );
      await _waitFor(tester, ticket);
      await _tap(tester, ticket);
      await _waitFor(tester, _key('supportTicket.close'));
      await _tap(tester, _key('supportTicket.close'));
      final confirm = _key('dialog.confirm');
      await _pumpFor(tester, const Duration(milliseconds: 500));
      if (confirm.evaluate().isNotEmpty) {
        await _tap(tester, confirm);
      }
      await _waitGone(tester, _key('supportTicket.close'));
      await _back(tester);
      await _back(tester);

      await _tap(tester, _key('profile.menu'));
      await _tap(tester, _key('profile.menu.settings'));
      await _tap(tester, _key('settings.password'));
      await tester.enterText(_key('password.current'), first);
      await tester.enterText(_key('password.new'), second);
      await tester.enterText(_key('password.confirm'), second);
      await tester.pump();
      await _tap(tester, _key('password.submit'));
      await _waitGone(tester, _key('password.screen'));

      await _tap(tester, _key('settings.close'));
      await _tap(tester, _key('close.delete'));
      await tester.enterText(_key('close.dialog.password'), second);
      await tester.pump();
      await _tap(tester, _key('close.dialog.ack'));
      await _tap(tester, _key('close.dialog.confirm'));
      await _waitFor(tester, _key('login.submit'));
      expect(_session(tester), isA<SessionSignedOut>());
      _registeredEmail = null;

      // The account is gone: signing in fails.
      await _login(tester, email, password: second);
      await _waitFor(tester, _key('login.error'));
    });

    testWidgets('profile menu: journal, badges, follow requests, blocked, '
        'reports, badge catalogue, events, help, notification settings and '
        'edit profile load without an error', (tester) async {
      await startApp(tester);
      await _loginAndWaitForFeed(tester, _userEmail);
      await _tap(tester, _key('nav.profile'));
      await _waitFor(tester, _key('profile.screen'));

      await _tap(tester, _key('profile.tab.journal'));
      await _expectLoaded(tester, _loadedIn('journal.'));
      await _tap(tester, _key('profile.tab.inventory'));
      await _expectLoaded(tester, _loadedIn('inventory.category.'));
      await _shot(tester, '28_inventory');
      await _tap(tester, _key('profile.tab.badges'));
      await _pumpFor(tester, const Duration(milliseconds: 500));
      await _waitGone(tester, _key('badges.loading'));
      expect(_keySuffix('.error'), findsNothing);
      await _shot(tester, '20_badges');

      const menu = {
        'followRequests': 'requests.',
        'blocked': 'blocked.',
        'reports': 'reports.',
        'badges': 'badgeCatalogue.item.',
        'hub': 'hub.contest.',
        'help': 'help.section.',
      };
      for (final entry in menu.entries) {
        await _tap(tester, _key('profile.menu'));
        await _tap(tester, _key('profile.menu.${entry.key}'));
        await _expectLoaded(tester, _loadedIn(entry.value));
        if (entry.key == 'hub') {
          await _shot(tester, '21_hub');
        }
        await _back(tester);
        await _waitFor(tester, _key('profile.screen'));
      }

      // App settings: theme and "Hareketi azalt" (device-only, nothing sent).
      await _tap(tester, _key('profile.menu'));
      await _tap(tester, _key('profile.menu.appSettings'));
      await _waitFor(tester, _key('appSettings.motion'));
      await _shot(tester, '29_app_settings');
      await _back(tester);
      await _waitFor(tester, _key('profile.screen'));

      await _tap(tester, _key('profile.menu'));
      await _tap(tester, _key('profile.menu.settings'));
      await _tap(tester, _key('settings.notifications'));
      await _expectLoaded(tester, _keyPrefix('notificationPrefs.'));
      await _waitFor(tester, _key('notificationPrefs.list'));
      await _back(tester);
      await _tap(tester, _key('settings.editProfile'));
      await _expectLoaded(tester, _key('editProfile.form'));
      await _back(tester);
      await _waitFor(tester, _key('settings.screen'));
    });

    testWidgets('expert: review queue and the detail of the observation of '
        'this run, which is rejected', (tester) async {
      final id = _createdObservationId;
      expect(id, isNotNull, reason: 'the capture test creates it');
      await startApp(tester);
      await _loginAndWaitForFeed(tester, _expertEmail);
      await _tap(tester, _key('nav.profile'));
      await _waitFor(tester, _key('profile.reviewPanel'));
      await _tap(tester, _key('profile.reviewPanel'));
      await _waitFor(tester, _key('review.item.$id'));
      await _shot(tester, '10_expert_queue');
      await _tap(tester, _key('review.item.$id'));
      await _waitFor(tester, _key('reviewDetail.body'));
      await _waitFor(tester, _key('reviewDetail.reject'));
      await _shot(tester, '11_review_detail');
      await _tap(tester, _key('reviewDetail.reject'));
      await _tap(tester, _key('reviewDetail.reason.not_nature'));
      await _tap(tester, _key('reviewDetail.confirm'));
      // The queue opens the next item after a decision; go back to it.
      await _waitUntil(
        tester,
        () => _location(tester) != AppRoutes.reviewDetail(id!),
      );
      if (_location(tester) != AppRoutes.review) {
        await _back(tester);
      }
      await _waitUntil(tester, () => _location(tester) == AppRoutes.review);
      await _waitFor(tester, _keyPrefix('review.list.'));
      expect(_key('review.item.$id'), findsNothing);
      _rejected = true;
    });

    testWidgets('moderator: the report queue and a report detail, read-only '
        '(no decision), then sign out', (tester) async {
      await startApp(tester);
      await _loginAndWaitForFeed(tester, _moderatorEmail);
      await _tap(tester, _key('nav.profile'));
      await _waitFor(tester, _key('profile.screen'));
      await _tap(tester, _key('profile.menu'));
      await _tap(tester, _key('profile.menu.moderationPanel'));
      await _waitUntil(tester, () => _location(tester) == AppRoutes.moderation);
      final item = find.byWidgetPredicate((widget) {
        final key = widget.key;
        return key is ValueKey<String> &&
            key.value.startsWith('moderation.item.') &&
            !key.value.endsWith('.priority');
      });
      await _waitUntil(
        tester,
        () =>
            item.evaluate().isNotEmpty ||
            _key('moderation.empty').evaluate().isNotEmpty,
        what: 'the report queue',
      );
      expect(_keySuffix('.error'), findsNothing);
      await _shot(tester, '30_moderation_queue');
      if (item.evaluate().isNotEmpty) {
        await _tap(tester, item);
        await _waitFor(tester, _key('moderationReport.summary'));
        await _waitFor(
          tester,
          find.byWidgetPredicate((widget) {
            final key = widget.key;
            return key is ValueKey<String> &&
                (key.value == 'moderationReport.target' ||
                    key.value == 'moderationReport.target.gone');
          }),
        );
        expect(_key('moderationReport.error'), findsNothing);
        await _shot(tester, '31_moderation_detail');
        await _back(tester);
        await _waitUntil(
          tester,
          () => _location(tester) == AppRoutes.moderation,
        );
      }
      await _back(tester);
      await _waitFor(tester, _key('profile.screen'));
      // Sign out: the server revokes the session this run opened.
      await _tap(tester, _key('profile.menu'));
      await _tap(tester, _key('profile.logout'));
      await _waitFor(tester, _key('login.submit'));
      expect(_session(tester), isA<SessionSignedOut>());
    });
  });
}

// ---------------------------------------------------------------------------
// Steps.

Future<void> _login(
  WidgetTester tester,
  String email, {
  String? password,
}) async {
  await _waitFor(tester, _key('login.email'));
  await tester.enterText(_key('login.email'), email);
  await tester.enterText(_key('login.password'), password ?? _password);
  await tester.pump();
  await _tap(tester, _key('login.submit'));
}

Future<void> _loginAndWaitForFeed(WidgetTester tester, String email) async {
  await _login(tester, email);
  await _waitFor(tester, _key('feed.screen'));
  await _waitFor(
    tester,
    find.descendant(
      of: _key('feed.home.list'),
      matching: _keyPrefix('feed.item.'),
    ),
  );
}

/// Pops the top route with the app bar's back button.
Future<void> _back(WidgetTester tester) async {
  final context = tester.element(find.byType(Navigator).last);
  final tooltip = MaterialLocalizations.of(context).backButtonTooltip;
  await _tap(tester, find.byTooltip(tooltip).last);
  await _pumpFor(tester, const Duration(milliseconds: 600));
}

// ---------------------------------------------------------------------------
// Finders and reads.

Finder _key(String key) => find.byKey(ValueKey(key));

Finder _keyPrefix(String prefix) => find.byWidgetPredicate((widget) {
  final key = widget.key;
  return key is ValueKey<String> && key.value.startsWith(prefix);
});

Finder _keySuffix(String suffix) => find.byWidgetPredicate((widget) {
  final key = widget.key;
  return key is ValueKey<String> && key.value.endsWith(suffix);
});

/// A loaded paged list with prefix [prefix] (`<prefix>item.` rows, a
/// direct child key or the `<prefix>empty` view), never the loading view.
Finder _loadedIn(String prefix) => find.byWidgetPredicate((widget) {
  final key = widget.key;
  return key is ValueKey<String> &&
      key.value.startsWith(prefix) &&
      !key.value.endsWith('.loading') &&
      !key.value.endsWith('.screen') &&
      !key.value.endsWith('.list') &&
      !key.value.endsWith('.error');
});

/// Waits for [ready] and checks that no error row or view is shown.
Future<void> _expectLoaded(WidgetTester tester, Finder ready) async {
  await _waitFor(tester, ready);
  await _pumpFor(tester, const Duration(milliseconds: 300));
  expect(_keySuffix('.error'), findsNothing);
}

String _keyValue(WidgetTester tester, Finder finder) =>
    (tester.widget(finder).key! as ValueKey<String>).value;

int _countText(WidgetTester tester, Finder finder) =>
    int.parse(tester.widget<Text>(finder).data!.trim());

String _buttonText(WidgetTester tester, Finder button) => tester
    .widgetList<Text>(find.descendant(of: button, matching: find.byType(Text)))
    .map((t) => t.data ?? '')
    .join();

bool _switchValue(WidgetTester tester, Finder finder) =>
    tester.widget<SwitchListTile>(finder).value;

ProviderContainer _container(WidgetTester tester) =>
    ProviderScope.containerOf(tester.element(find.byType(CircuifApp)));

SessionState _session(WidgetTester tester) =>
    _container(tester).read(sessionControllerProvider);

/// Path of the top route (pushed routes included).
String _location(WidgetTester tester) =>
    _container(tester).read(routerProvider).state.uri.path;

// ---------------------------------------------------------------------------
// Waiting.

Future<void> _pumpFor(WidgetTester tester, Duration duration) async {
  final end = DateTime.now().add(duration);
  while (DateTime.now().isBefore(end)) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

/// Pumps frames until [condition] holds or [timeout] passes.
Future<void> _waitUntil(
  WidgetTester tester,
  bool Function() condition, {
  Duration timeout = const Duration(seconds: 25),
  String? what,
}) async {
  final end = DateTime.now().add(timeout);
  while (DateTime.now().isBefore(end)) {
    await tester.pump(const Duration(milliseconds: 100));
    if (condition()) {
      return;
    }
  }
  await _shot(tester, 'failed_${DateTime.now().millisecondsSinceEpoch}');
  throw TimeoutException('condition not met: ${what ?? 'condition'}', timeout);
}

Future<void> _waitFor(
  WidgetTester tester,
  Finder finder, {
  Duration timeout = const Duration(seconds: 25),
}) => _waitUntil(
  tester,
  () => finder.evaluate().isNotEmpty,
  timeout: timeout,
  what: 'found $finder',
);

Future<void> _waitGone(
  WidgetTester tester,
  Finder finder, {
  Duration timeout = const Duration(seconds: 25),
}) => _waitUntil(
  tester,
  () => finder.evaluate().isEmpty,
  timeout: timeout,
  what: 'gone $finder',
);

/// Drags the first scrollable of [screen] by [step] (default: towards the
/// end) until [finder] is built, then makes it visible.
Future<void> _scrollTo(
  WidgetTester tester,
  Finder finder,
  Finder screen, {
  Offset step = const Offset(0, -300),
}) async {
  final scrollable = find
      .descendant(of: screen, matching: find.byType(Scrollable))
      .first;
  final end = DateTime.now().add(const Duration(seconds: 25));
  while (finder.evaluate().isEmpty && DateTime.now().isBefore(end)) {
    await tester.drag(scrollable, step);
    await _pumpFor(tester, const Duration(milliseconds: 300));
  }
  await _waitFor(tester, finder);
  await tester.ensureVisible(finder.first);
  await tester.pump();
}

/// Lets an in-flight request finish before the next step.
Future<void> _waitIdle(WidgetTester tester) =>
    _pumpFor(tester, const Duration(milliseconds: 800));

Future<void> _tap(WidgetTester tester, Finder finder) async {
  await _waitFor(tester, finder);
  await tester.ensureVisible(finder.first);
  await tester.pump(const Duration(milliseconds: 100));
  await tester.tap(finder.first);
  await tester.pump(const Duration(milliseconds: 300));
}

/// Lets images and animations settle, then saves a PNG of the whole app.
Future<void> _shot(WidgetTester tester, String name) async {
  await _pumpFor(tester, const Duration(milliseconds: 1500));
  final boundary =
      _shotKey.currentContext!.findRenderObject()! as RenderRepaintBoundary;
  final image = await boundary.toImage(pixelRatio: 2);
  final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
  image.dispose();
  final dir = Directory(_screensDir);
  await dir.create(recursive: true);
  await File('${dir.path}/$name.png')
      .writeAsBytes(bytes!.buffer.asUint8List(), flush: true);
}

// ---------------------------------------------------------------------------
// Clean-up of what a failed step left behind, found by the run marker
// (through the app's HTTP repositories, signed in as the seed user).

/// A container whose repositories talk HTTP to the backend, signed in as
/// [email].
Future<ProviderContainer> _signedIn(String email, {String? password}) async {
  final container = ProviderContainer(
    overrides: [
      tokenStoreProvider.overrideWithValue(InMemoryTokenStore()),
      apiClientProvider.overrideWith(
        (ref) => ApiClient(
          baseUrl: Env.apiBaseUrl,
          gate: () => ref.read(accessTokenGateProvider),
          logRequests: false,
        ),
      ),
    ],
  );
  final session = container.read(sessionControllerProvider.notifier);
  await session.restore();
  try {
    await session.signIn(email, password ?? _password);
  } on Object {
    container.dispose();
    rethrow;
  }
  return container;
}

/// Signs [container] out (the server revokes the session the clean-up
/// opened), then disposes it.
Future<void> _signOutAndDispose(ProviderContainer container) async {
  try {
    await container.read(sessionControllerProvider.notifier).signOut();
  } finally {
    container.dispose();
  }
}

Future<void> _quietly(Future<void> Function() action) async {
  try {
    await action();
  } on ApiException {
    // Already gone.
  }
}

/// Marks the notifications [container]'s user got during the run as read,
/// so the seed's unread counts stay as they were. With [waitFor], first
/// waits up to 10 s for a notification of that kind (the worker sends it).
Future<void> _readRunNotifications(
  ProviderContainer container, {
  NotificationKind? waitFor,
}) async {
  final notifications = container.read(notificationsRepositoryProvider);
  var unread = await notifications.list(unreadOnly: true, limit: 50);
  for (var i = 0; waitFor != null && i < 10; i++) {
    if (unread.items.any(
      (n) => n.kind == waitFor && n.createdAt.isAfter(_startedAt),
    )) {
      break;
    }
    await Future<void>.delayed(const Duration(seconds: 1));
    unread = await notifications.list(unreadOnly: true, limit: 50);
  }
  for (final n in unread.items) {
    if (n.createdAt.isAfter(_startedAt)) {
      await _quietly(() => notifications.markRead(n.id));
    }
  }
}

Future<void> _cleanUp() async {
  final registered = _registeredEmail;
  if (registered != null) {
    for (final password in _registeredPasswords) {
      try {
        final container = await _signedIn(registered, password: password);
        try {
          await container.read(accountRepositoryProvider).delete(password);
        } finally {
          container.dispose();
        }
        break;
      } on Exception {
        // Wrong password or no such account.
      }
    }
  }
  final other = await _signedIn(_otherUserEmail);
  try {
    await _readRunNotifications(other);
  } finally {
    await _signOutAndDispose(other);
  }
  final container = await _signedIn(_userEmail);
  try {
    final me = container.read(currentUserProvider)!.id;

    final posts = container.read(postRepositoryProvider);
    for (final postId in _commentedPosts) {
      final page = await posts.comments(postId, limit: 50);
      for (final c in page.items) {
        if (c.body.contains(_run) && c.author?.id == me) {
          await _quietly(() => posts.deleteComment(c.id));
        }
      }
    }
    final own = await posts.userPosts(me, limit: 50);
    for (final card in own.items) {
      if ((card.post.body ?? '').contains(_run)) {
        await _quietly(() => posts.delete(card.id));
      }
    }
    final messages = container.read(messagesRepositoryProvider);
    final conversations = await messages.listConversations(limit: 50);
    for (final conversation in conversations.items) {
      final conversationId = conversation.id;
      final page = await messages.listMessages(conversationId, limit: 50);
      for (final m in page.items) {
        final ofRun =
            (m.body ?? '').contains(_run) ||
            (m.kind != MessageKind.text && m.createdAt.isAfter(_startedAt));
        if (m.isMine && !m.deleted && ofRun) {
          await _quietly(() => messages.deleteMessage(conversationId, m.id));
        }
      }
      // The conversation with the other user exists only because of these
      // runs: clear its history (for the seed user only).
      if (conversation.counterpart?.username == _otherUsername) {
        await _quietly(() => messages.clearConversation(conversationId));
      }
    }
    final observations = container.read(observationRepositoryProvider);
    final mine = await observations.mine(limit: 50);
    for (final o in mine.items) {
      if ((o.note ?? '').contains(_run)) {
        await _quietly(() => observations.delete(o.id));
      }
    }
    // The observation's review and rejection notified the seed user.
    await _readRunNotifications(
      container,
      waitFor: _rejected ? NotificationKind.observationRejected : null,
    );
  } finally {
    await _signOutAndDispose(container);
  }
}
