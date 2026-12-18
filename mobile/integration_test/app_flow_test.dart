/// D9: the main flow of the demo through the UI in fake mode:
/// login -> feed -> like -> post detail with a comment -> new observation
/// -> map -> send a message -> settings -> logout.
///
/// Run on Linux (fake mode; nothing leaves the machine):
///
/// ```sh
/// xvfb-run -a flutter test integration_test/app_flow_test.dart -d linux \
///   --dart-define=CIRCUIF_FAKE_API=true
/// ```
///
/// The fake world is the app's own fake backend without latency; the device
/// services (camera, gallery, location, token storage) are the fakes and
/// map tiles are not loaded.
@Timeout(Duration(minutes: 5))
library;

import 'dart:async';

import 'package:circuif/app/app.dart';
import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/auth/token_store.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/media/camera_capture.dart';
import 'package:circuif/core/media/gallery_picker.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/time/clock.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_records.dart';
import 'package:circuif/fake_api/settings/fake_settings_world.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/map/map_providers.dart';
import 'package:circuif/features/observations/presentation/map_tiles.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/upload/upload_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:material_ui/material_ui.dart';

/// A password the fake server accepts (10+ characters).
const String _password = 'dogaseverim1';

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('D9: login, feed, like, comment, observation, map, message, '
      'settings, logout', (tester) async {
    expect(
      Env.useFakeApi,
      isTrue,
      reason: 'run with --dart-define=CIRCUIF_FAKE_API=true',
    );

    final backend = FakeBackend(clock: SystemClock());
    final location = FakeDeviceLocationService();
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          fakeBackendProvider.overrideWithValue(backend),
          tokenStoreProvider.overrideWithValue(InMemoryTokenStore()),
          cameraCaptureProvider.overrideWith((ref) => FakeCameraCapture()),
          galleryPickerProvider.overrideWithValue(FakeGalleryPicker()),
          deviceLocationServiceProvider.overrideWithValue(location),
          mapTilesEnabledProvider.overrideWithValue(false),
          observationMapTilesEnabledProvider.overrideWithValue(false),
        ],
        child: const CircuifApp(),
      ),
    );

    // ---------------------------------------------------------------- login
    await _waitFor(tester, _key('login.submit'));
    await tester.enterText(_key('login.email'), 'demo@example.com');
    await tester.enterText(_key('login.password'), _password);
    await tester.pump();
    await _tap(tester, _key('login.submit'));
    await _waitFor(tester, _key('feed.screen'));
    expect(_session(tester), isA<SessionSignedIn>());
    final demoId = backend.userIdsByKey['demo']!;

    // ----------------------------------------------------------- feed, like
    final store = FakeSocialStore.of(backend);
    await _waitFor(tester, _keysWithPrefix('feed.like.'));
    final postId = await _likeablePost(tester, store, demoId);
    final before = store.posts[postId]!.likes.length;
    await _tap(tester, _key('feed.like.$postId'));
    await _waitUntil(
      tester,
      () => store.posts[postId]!.likes.contains(demoId),
      what: 'the like reached the fake server',
    );
    expect(store.posts[postId]!.likes.length, before + 1);

    // ----------------------------------------- post detail with a comment
    await _tap(tester, _key('feed.comments.$postId'));
    await _waitFor(tester, _key('postDetail.input').hitTestable());
    const comment = 'Harika bir kare, tebrikler!';
    await tester.enterText(_key('postDetail.input'), comment);
    await tester.pump();
    await _tap(tester, _key('postDetail.send'));
    await _waitUntil(
      tester,
      () => store.comments.values.any(
        (c) => c.postId == postId && c.authorId == demoId && c.body == comment,
      ),
      what: 'the comment reached the fake server',
    );
    await _scrollTo(
      tester,
      find.text(comment),
      within: _key('postDetail.comments.list'),
    );
    await _back(tester);
    await _waitFor(tester, _key('feed.screen'));

    // -------------------------------------------------- new observation
    final ownBefore = _ownObservations(backend, demoId).toSet();
    await _tap(tester, _key('nav.capture'));
    await _waitFor(tester, _key('capture.camera'));
    await _waitUntil(
      tester,
      () => _enabled(tester, _key('capture.shutter')),
      what: 'the camera is ready',
    );
    await _tap(tester, _key('capture.shutter'));
    await _waitFor(tester, _key('capture.review'));
    await _waitFor(tester, find.text('Konum alındı (±12 m)'));
    expect(location.calls, greaterThanOrEqualTo(1));
    await _tap(tester, _key('capture.submit'));
    await _waitFor(tester, _key('obsDetail.screen'));
    await _waitFor(tester, _key('capture.done'));
    final created = _ownObservations(
      backend,
      demoId,
    ).toSet().difference(ownBefore);
    expect(created, hasLength(1));
    // The location precision comes from the user's settings (server
    // default "exact" for the demo account).
    expect(
      created.single.requestedLocationVisibility,
      FakeSettingsWorld.of(backend)
          .settingsOf(backend.users[demoId]!)
          .locationPrecision,
    );
    await _back(tester);
    await _waitFor(tester, _key('capture.camera'));

    // ---------------------------------------------------------------- map
    await _tap(tester, _key('nav.map'));
    await _waitFor(tester, _key('map.screen'));
    await _tap(tester, _key('map.listToggle'));
    await _waitFor(tester, _key('map.list.heatmapSummary'));

    // ----------------------------------------------------- send a message
    await _tap(tester, _key('nav.messages'));
    final conversations = find.byWidgetPredicate((w) {
      final key = w.key;
      return key is ValueKey<String> &&
          RegExp(r'^inbox\.item\.[^.]+$').hasMatch(key.value);
    });
    await _waitFor(tester, conversations);
    await _tap(tester, conversations);
    await _waitFor(tester, _key('chat.input').hitTestable());
    const message = 'Yarın sabah arazide görüşelim mi?';
    await tester.enterText(_key('chat.input'), message);
    await tester.pump();
    await _waitUntil(
      tester,
      () => tester.widget<IconButton>(_key('chat.send')).onPressed != null,
      what: 'the send button is enabled',
    );
    await _tap(tester, _key('chat.send'));
    // The text shows in a bubble the server confirmed (not the pending one).
    await _waitFor(
      tester,
      find.descendant(
        of: _keysWithPrefix('chat.message.'),
        matching: find.text(message),
      ),
    );
    expect(find.textContaining('Gönderilemedi'), findsNothing);
    await _back(tester);
    await _waitFor(tester, conversations);

    // ----------------------------------------------------------- settings
    await _tap(tester, _key('nav.profile'));
    await _waitFor(tester, _key('profile.screen'));
    await _tap(tester, _key('profile.menu'));
    await _tap(tester, _key('profile.menu.settings'));
    await _waitFor(tester, _key('settings.screen'));
    await _tap(tester, _key('settings.privacy'));
    await _waitFor(tester, _key('privacy.list'));
    await _tap(
      tester,
      _key('privacy.location.${LocationVisibility.generalized.wire}'),
    );
    await _waitUntil(
      tester,
      () =>
          FakeSettingsWorld.of(backend)
              .settingsOf(backend.users[demoId]!)
              .locationPrecision ==
          LocationVisibility.generalized,
      what: 'the setting reached the fake server',
    );
    await _back(tester);
    await _waitFor(tester, _key('settings.screen'));

    // ------------------------------------------------------------- logout
    await _tap(tester, _key('settings.signOut'));
    await _tap(tester, _key('dialog.confirm'));
    await _waitFor(tester, _key('login.submit'));
    expect(_session(tester), isA<SessionSignedOut>());
  });
}

Finder _key(String value) => find.byKey(ValueKey<String>(value));

Finder _keysWithPrefix(String prefix) => find.byWidgetPredicate((w) {
  final key = w.key;
  return key is ValueKey<String> && key.value.startsWith(prefix);
});

/// A published post of another user on screen that [me] has not liked
/// yet; scrolls the feed until one shows up.
Future<String> _likeablePost(
  WidgetTester tester,
  FakeSocialStore store,
  String me,
) async {
  for (var attempt = 0; attempt < 12; attempt++) {
    for (final element in _keysWithPrefix('feed.like.').evaluate()) {
      final key = element.widget.key! as ValueKey<String>;
      final id = key.value.substring('feed.like.'.length);
      final post = store.posts[id];
      if (post != null &&
          post.authorId != me &&
          post.status == ContentStatus.published &&
          !post.likes.contains(me)) {
        return id;
      }
    }
    await tester.drag(
      find.byType(Scrollable).hitTestable().first,
      const Offset(0, -300),
    );
    await _pumpFor(tester, const Duration(milliseconds: 400));
  }
  throw StateError('no likeable post in the feed');
}

Iterable<FakeObservation> _ownObservations(
  FakeBackend backend,
  String userId,
) => backend.observations.values.where((o) => o.ownerId == userId);

SessionState _session(WidgetTester tester) =>
    ProviderScope.containerOf(tester.element(find.byType(CircuifApp)))
        .read(sessionControllerProvider);

bool _enabled(WidgetTester tester, Finder finder) {
  final found = finder.evaluate();
  if (found.isEmpty) {
    return false;
  }
  final widget = found.first.widget;
  return widget is ButtonStyleButton && widget.onPressed != null;
}

Future<void> _pumpFor(WidgetTester tester, Duration duration) async {
  final end = DateTime.now().add(duration);
  while (DateTime.now().isBefore(end)) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

Future<void> _waitUntil(
  WidgetTester tester,
  bool Function() condition, {
  Duration timeout = const Duration(seconds: 20),
  String? what,
}) async {
  final end = DateTime.now().add(timeout);
  while (DateTime.now().isBefore(end)) {
    await tester.pump(const Duration(milliseconds: 100));
    if (condition()) {
      return;
    }
  }
  throw TimeoutException('condition not met: ${what ?? 'condition'}', timeout);
}

Future<void> _waitFor(WidgetTester tester, Finder finder) => _waitUntil(
  tester,
  () => finder.evaluate().isNotEmpty,
  what: 'found ${finder.describeMatch(Plurality.many)}',
);

/// Drags the scrollable inside [within] up until [finder] is built.
Future<void> _scrollTo(
  WidgetTester tester,
  Finder finder, {
  required Finder within,
}) async {
  await _waitFor(tester, within);
  for (var i = 0; i < 30 && finder.evaluate().isEmpty; i++) {
    await tester.drag(
      find.descendant(of: within, matching: find.byType(Scrollable)).first,
      const Offset(0, -250),
    );
    await _pumpFor(tester, const Duration(milliseconds: 250));
  }
  await _waitFor(tester, finder);
}

/// Taps [finder] once it can receive the tap (not covered, not inside a
/// running route transition).
Future<void> _tap(WidgetTester tester, Finder finder) async {
  await _waitFor(tester, finder);
  await tester.ensureVisible(finder.first);
  await tester.pump(const Duration(milliseconds: 100));
  await _waitFor(tester, finder.first.hitTestable());
  await tester.tap(finder.first);
  await tester.pump(const Duration(milliseconds: 300));
}

/// The app bar back button (Turkish tooltip "Geri").
Future<void> _back(WidgetTester tester) => _tap(tester, find.byTooltip('Geri'));
