import 'package:circuif/app/routes.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/graph/fake_graph_world.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'social_test_app.dart';

void main() {
  late FakeBackend backend;
  late ProviderContainer container;

  setUp(() {
    backend = newTestBackend();
    container = socialContainer(backend);
    addTearDown(container.dispose);
  });

  String id(String key) => backend.userIdsByKey[key]!;

  testWidgets('S12: header counts, menu entries and no expert panel', (
    tester,
  ) async {
    await socialSignIn(container);
    tallView(tester);
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.profile),
    );
    await tester.pumpAndSettle();

    expect(find.byKey(const ValueKey('profile.header')), findsOneWidget);
    expect(
      find.descendant(
        of: find.byKey(const ValueKey('profile.header')),
        matching: find.text('Deniz Demo'),
      ),
      findsOneWidget,
    );
    expect(find.byKey(const ValueKey('profile.totals')), findsOneWidget);
    expect(find.byKey(const ValueKey('profile.reviewPanel')), findsNothing);
    expect(
      find.descendant(
        of: find.byKey(const ValueKey('profile.followers')),
        matching: find.text('2'),
      ),
      findsOneWidget,
    );

    await tester.tap(find.byKey(const ValueKey('profile.menu')));
    await tester.pumpAndSettle();
    for (final entry in [
      'settings',
      'appSettings',
      'notifications',
      'help',
      'support',
      'hub',
      'reports',
      'followRequests',
      'blocked',
      'species',
      'badges',
    ]) {
      expect(find.byKey(ValueKey('profile.menu.$entry')), findsOneWidget);
    }
    expect(
      find.byKey(const ValueKey('profile.menu.reviewPanel')),
      findsNothing,
    );
    expect(find.byKey(const ValueKey('profile.logout')), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('profile.menu.settings')));
    await tester.pumpAndSettle();
    expect(find.text('stub:${AppRoutes.settings}'), findsOneWidget);
  });

  testWidgets('S12-1: experts get the expert panel button and menu entry', (
    tester,
  ) async {
    await socialSignIn(container, email: 'uzman@example.com');
    tallView(tester);
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.profile),
    );
    await tester.pumpAndSettle();

    expect(find.byKey(const ValueKey('profile.reviewPanel')), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('profile.menu')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('profile.menu.reviewPanel')));
    await tester.pumpAndSettle();
    expect(find.text('stub:${AppRoutes.review}'), findsOneWidget);
  });

  testWidgets('S12-2: journal tab with first sighting chip; badges tab', (
    tester,
  ) async {
    await socialSignIn(container);
    tallView(tester);
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.profile),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.byKey(const ValueKey('profile.tab.journal')));
    await tester.pumpAndSettle();
    final world = FakeGraphWorld.of(backend);
    final entries = world.journal(id('demo'), id('demo'));
    final first = entries.firstWhere((e) => e.isFirstOfSpecies);
    expect(
      find.byKey(ValueKey('journal.entry.${entries.first.observationId}')),
      findsOneWidget,
    );
    if (entries.indexOf(first) < 5) {
      expect(
        find.byKey(ValueKey('journal.first.${first.observationId}')),
        findsOneWidget,
      );
    }

    await tester.ensureVisible(
      find.byKey(const ValueKey('profile.tab.badges')),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('profile.tab.badges')));
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey('badges.item.first_discovery')),
      findsOneWidget,
    );
    expect(
      find.byKey(const ValueKey('badges.locked.contest_podium')),
      findsOneWidget,
      reason: 'S12-3: not earned badges are shown greyed out',
    );
  });

  testWidgets('S13: following state, message button, posts tab', (
    tester,
  ) async {
    await socialSignIn(container);
    tallView(tester);
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.userProfile(id('elif'))),
    );
    await tester.pumpAndSettle();

    expect(find.text('Elif Yıldız'), findsWidgets);
    expect(find.text('Takip ediliyor'), findsOneWidget);
    expect(
      find.byKey(const ValueKey('userProfile.followsYou')),
      findsOneWidget,
    );
    expect(find.byKey(const ValueKey('userProfile.tab.posts')), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('userProfile.message')));
    await tester.pumpAndSettle();
    expect(
      find.text('stub:${AppRoutes.conversationWithUser(id('elif'))}'),
      findsOneWidget,
    );
  });

  testWidgets('S13: private profile shows header only; follow is pending', (
    tester,
  ) async {
    await socialSignIn(container);
    tallView(tester);
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.userProfile(id('can'))),
    );
    await tester.pumpAndSettle();

    expect(find.byKey(const ValueKey('userProfile.private')), findsOneWidget);
    expect(find.byKey(const ValueKey('userProfile.tab.posts')), findsNothing);
    await tester.tap(find.byKey(const ValueKey('userProfile.follow')));
    await tester.pumpAndSettle();
    expect(find.text('İstek gönderildi'), findsOneWidget);
    expect(
      FakeGraphWorld.of(backend).edge(id('demo'), id('can'))?.status.wire,
      'pending',
    );
  });

  testWidgets('S13-3: own id shows the own profile', (tester) async {
    await socialSignIn(container);
    tallView(tester);
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.userProfile(id('demo'))),
    );
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('profile.screen')), findsOneWidget);
  });

  testWidgets('block from the profile, then unblock there', (tester) async {
    await socialSignIn(container);
    tallView(tester);
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.userProfile(id('elif'))),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.byKey(const ValueKey('userProfile.menu')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('userProfile.block')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Engelle').last);
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('userProfile.blocked')), findsOneWidget);
    final world = FakeGraphWorld.of(backend);
    expect(world.blocked(id('demo'), id('elif')), isTrue);
    expect(world.edge(id('demo'), id('elif')), isNull);

    await tester.tap(find.text('Engeli kaldır'));
    await tester.pumpAndSettle();
    expect(world.blocked(id('demo'), id('elif')), isFalse);
    expect(find.byKey(const ValueKey('userProfile.follow')), findsOneWidget);
    expect(find.text('Takip et'), findsOneWidget);
  });

  testWidgets('S13-1: a hidden profile shows "Bu profil görüntülenemiyor."', (
    tester,
  ) async {
    await socialSignIn(container);
    FakeGraphWorld.of(backend).block(id('elif'), id('demo'));
    tallView(tester);
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.userProfile(id('elif'))),
    );
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey('userProfile.unavailable')),
      findsOneWidget,
    );
    expect(find.text('Bu profil görüntülenemiyor.'), findsOneWidget);
  });
}
