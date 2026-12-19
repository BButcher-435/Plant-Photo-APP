import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/features/posts/data/post_operations.dart';
import 'package:circuif/features/profile/data/profile_operations.dart';
import 'package:circuif/features/social_graph/data/social_graph_operations.dart';
import 'package:circuif/features/social_graph/presentation/social_state.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'social_test_app.dart';

const _hidden = ProblemException(status: 404, code: 'user_not_found');

Finder _keysStartingWith(String prefix) => find.byWidgetPredicate(
  (w) =>
      w.key is ValueKey<String> &&
      (w.key! as ValueKey<String>).value.startsWith(prefix),
);

/// S13 lists loaded before a 404 (the viewer was blocked, the profile
/// became private): the stale items go, the neutral state comes, and the
/// profile itself is asked again.
void main() {
  late FakeBackend backend;
  late ProviderContainer container;
  String id(String key) => backend.userIdsByKey[key]!;

  setUp(() {
    backend = newTestBackend();
    container = socialContainer(backend);
    addTearDown(container.dispose);
  });

  Future<void> openTab(WidgetTester tester, String tab) async {
    await socialSignIn(container);
    tallView(tester);
    await tester.pumpWidget(
      socialTestApp(container, initial: AppRoutes.userProfile(id('elif'))),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(ValueKey('userProfile.tab.$tab')));
    await tester.pumpAndSettle();
  }

  testWidgets('journal: a 404 on refresh drops the entries and shows the '
      'neutral state', (tester) async {
    await openTab(tester, 'journal');
    expect(find.byKey(const ValueKey('journal.list')), findsOneWidget);
    final entries = _keysStartingWith('journal.entry.');
    expect(entries, findsWidgets);

    backend.failNext(ProfileOperations.userJournal.id, _hidden);
    await tester.fling(
      find.byKey(const ValueKey('journal.list')),
      const Offset(0, 400),
      1000,
    );
    await tester.pumpAndSettle();

    expect(find.byKey(const ValueKey('journal.unavailable')), findsOneWidget);
    expect(
      find.text('Bu kullanıcının ajandası görüntülenemiyor.'),
      findsOneWidget,
    );
    expect(entries, findsNothing);
    expect(find.byKey(const ValueKey('journal.list')), findsNothing);
    expect(find.byKey(const ValueKey('journal.error.retry')), findsNothing);
    expect(find.byType(SnackBar), findsNothing);
    expect(find.text('Kullanıcı bulunamadı.'), findsNothing);
    // The profile was asked again and is still visible here.
    expect(
      find.byKey(const ValueKey('userProfile.tab.journal')),
      findsOneWidget,
    );

    // Pull to refresh asks again; once viewable, the entries come back.
    await tester.fling(
      find.byKey(const ValueKey('journal.unavailable.list')),
      const Offset(0, 400),
      1000,
    );
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('journal.unavailable')), findsNothing);
    expect(entries, findsWidgets);
  });

  testWidgets('posts: a 404 on refresh drops the posts and shows the '
      'neutral state', (tester) async {
    await openTab(tester, 'posts');
    final list = find.byKey(const ValueKey('profilePosts.list'));
    expect(list, findsOneWidget);
    final cardsBefore = _keysStartingWith('profilePosts.item.');
    expect(cardsBefore, findsWidgets);

    backend.failNext(PostOperations.userPosts.id, _hidden);
    await tester.fling(list, const Offset(0, 400), 1000);
    await tester.pumpAndSettle();

    expect(
      find.byKey(const ValueKey('profilePosts.unavailable')),
      findsOneWidget,
    );
    expect(
      find.text('Bu kullanıcının gönderileri görüntülenemiyor.'),
      findsOneWidget,
    );
    expect(list, findsNothing);
    expect(cardsBefore, findsNothing);
    expect(find.byType(SnackBar), findsNothing);
  });

  testWidgets('a 404 on the journal refresh asks for the profile again; a '
      '404 there replaces the loaded profile', (tester) async {
    await openTab(tester, 'journal');
    expect(find.byKey(const ValueKey('userProfile.totals')), findsOneWidget);

    backend
      ..failNext(ProfileOperations.userJournal.id, _hidden)
      ..failNext(SocialGraphOperations.profile.id, _hidden);
    await tester.fling(
      find.byKey(const ValueKey('journal.list')),
      const Offset(0, 400),
      1000,
    );
    await tester.pumpAndSettle();

    expect(
      find.byKey(const ValueKey('userProfile.unavailable')),
      findsOneWidget,
    );
    expect(find.text('Bu profil görüntülenemiyor.'), findsOneWidget);
    expect(find.byKey(const ValueKey('userProfile.totals')), findsNothing);
    expect(find.byKey(const ValueKey('userProfile.follow')), findsNothing);
    expect(find.byKey(const ValueKey('journal.list')), findsNothing);
  });

  testWidgets('a profile reload answered with 404 drops the profile loaded '
      'before', (tester) async {
    await openTab(tester, 'posts');
    expect(find.byKey(const ValueKey('userProfile.follow')), findsOneWidget);

    backend.failNext(SocialGraphOperations.profile.id, _hidden);
    container.invalidate(userProfileProvider(id('elif')));
    await tester.pumpAndSettle();

    expect(
      find.byKey(const ValueKey('userProfile.unavailable')),
      findsOneWidget,
    );
    expect(find.byKey(const ValueKey('userProfile.follow')), findsNothing);
    expect(find.byKey(const ValueKey('userProfile.tab.posts')), findsNothing);
  });
}
