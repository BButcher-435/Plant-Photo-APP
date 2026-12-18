import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/h3/h3_providers.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/location/near_cell.dart';
import 'package:circuif/core/location/nearby.dart';
import 'package:circuif/fake_api/fake_coarse_location.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/social/social_fake_overrides.dart';
import 'package:circuif/features/feed/domain/feed_repository.dart';
import 'package:circuif/features/feed/feed_providers.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import '../../helpers/test_h3_service.dart';
import 'feed_test_app.dart';

/// Records the `near` of every page request.
final class _RecordingFeed implements FeedRepository {
  final List<(FeedTab, String?, NearCell?)> calls = [];

  @override
  Future<CursorPage<PostCardOut>> page(
    FeedTab tab, {
    String? cursor,
    int limit = 20,
    NearCell? near,
  }) async {
    calls.add((tab, cursor, near));
    return const CursorPage<PostCardOut>(items: []);
  }
}

void main() {
  late _RecordingFeed feed;
  late FakeCoarseLocationService location;
  late ProviderContainer container;

  setUp(() {
    final backend = newTestBackend();
    feed = _RecordingFeed();
    location = FakeCoarseLocationService(
      const TestH3Service(),
      permissionPromptPending: true,
    );
    container = ProviderContainer(
      overrides: [
        ...coreFakeOverrides(backend),
        socialFakeOverrides(backend)[1],
        feedRepositoryProvider.overrideWithValue(feed),
        h3ServiceProvider.overrideWithValue(const TestH3Service()),
        coarseLocationServiceProvider.overrideWithValue(location),
      ],
    );
  });

  tearDown(() => container.dispose());

  Future<void> pumpFeed(WidgetTester tester) async {
    await feedSignIn(container);
    await tester.pumpWidget(feedTestApp(container));
    await tester.pumpAndSettle();
  }

  testWidgets('S05-6: without the opt-in no request carries near and no '
      'location is read', (tester) async {
    await pumpFeed(tester);
    expect(feed.calls, isNotEmpty);
    expect(feed.calls.every((c) => c.$3 == null), isTrue);
    expect(location.calls, 0);
    expect(find.byKey(const ValueKey('feed.near')), findsOneWidget);
  });

  testWidgets('S05-6: "Yakınımda" explains first, then sends the '
      'resolution-6 cell of the position', (tester) async {
    await pumpFeed(tester);
    feed.calls.clear();
    await tester.tap(find.byKey(const ValueKey('feed.near')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('capture.locationRationale')), findsOne);
    expect(location.calls, 0, reason: 'no prompt before the explanation');
    // The near-me explanation: only an approximate area, sent while the
    // option is on; not the capture flow's "only with this observation".
    expect(
      find.byKey(const ValueKey('locationRationale.body.nearbyFeed')),
      findsOneWidget,
    );
    expect(find.textContaining('36 km²'), findsOneWidget);
    expect(find.textContaining('bu gözlemle'), findsNothing);

    await tester.tap(
      find.byKey(const ValueKey('capture.locationRationale.continue')),
    );
    await tester.pumpAndSettle();
    expect(location.calls, 1);
    expect(container.read(nearbyProvider).enabled, isTrue);
    expect(find.byKey(const ValueKey('feed.near.active')), findsOneWidget);
    final firstPages = feed.calls.where((c) => c.$2 == null).toList();
    expect(firstPages, isNotEmpty);
    for (final call in firstPages) {
      expect(call.$3?.value, spilCell6);
    }

    feed.calls.clear();
    await tester.tap(find.byKey(const ValueKey('feed.near')));
    await tester.pumpAndSettle();
    expect(container.read(nearbyProvider).enabled, isFalse);
    expect(feed.calls, isNotEmpty);
    expect(feed.calls.every((c) => c.$3 == null), isTrue);
  });

  testWidgets('"Şimdi değil" and a refusal keep the feed without near', (
    tester,
  ) async {
    await pumpFeed(tester);
    await tester.tap(find.byKey(const ValueKey('feed.near')));
    await tester.pumpAndSettle();
    await tester.tap(
      find.byKey(const ValueKey('capture.locationRationale.notNow')),
    );
    await tester.pumpAndSettle();
    expect(location.calls, 0);
    expect(container.read(nearbyProvider).enabled, isFalse);

    location.failure = LocationFailure.denied;
    await tester.tap(find.byKey(const ValueKey('feed.near')));
    await tester.pumpAndSettle();
    await tester.tap(
      find.byKey(const ValueKey('capture.locationRationale.continue')),
    );
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('nearby.failure')), findsOneWidget);
    expect(container.read(nearbyProvider).enabled, isFalse);
    expect(feed.calls.every((c) => c.$3 == null), isTrue);
  });
}
