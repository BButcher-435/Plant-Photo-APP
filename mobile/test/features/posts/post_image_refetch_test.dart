import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/domain/post_repository.dart';
import 'package:circuif/features/posts/posts_providers.dart';
import 'package:circuif/features/posts/presentation/post_state.dart';
import 'package:circuif/features/posts/presentation/widgets/post_card.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

const String _expired = 'asset://assets/fixtures/images/expired_photo.jpg';
const String _fresh = 'asset://assets/fixtures/images/avatar_1.jpg';
const String _stillBroken = 'asset://assets/fixtures/images/still_broken.jpg';

PostCardOut _card(String url, {int likes = 0}) => PostCardOut.fromJson({
  'post': {
    'id': 'p1',
    'kind': 'photo',
    'body': 'Spil Dağı',
    'visibility': 'followers',
    'status': 'published',
    'like_count': likes,
    'comment_count': 0,
    'bookmark_count': 0,
    'liked_by_me': false,
    'bookmarked_by_me': false,
    'created_at': '2026-04-12T07:10:00Z',
    'edited_at': null,
  },
  'author': null,
  'observation': null,
  'media': [
    {
      'position': 0,
      'thumb_url': url,
      'display_url': url,
      'width': 800,
      'height': 1000,
      'expires_at': '2026-04-12T08:10:00Z',
    },
  ],
});

/// `GET /posts/{id}` answering from [answers] in order (the last repeats).
final class _Posts extends Fake implements PostRepository {
  _Posts(this.answers);

  final List<Object> answers;
  int gets = 0;

  @override
  Future<PostCardOut> get(String postId) async {
    final answer = answers[gets < answers.length ? gets : answers.length - 1];
    gets++;
    if (answer is ApiException) {
      throw answer;
    }
    return answer as PostCardOut;
  }
}

ProviderContainer _container(_Posts repo) {
  final container = ProviderContainer(
    overrides: [
      ...coreFakeOverrides(newTestBackend()),
      postRepositoryProvider.overrideWithValue(repo),
    ],
  );
  addTearDown(container.dispose);
  return container;
}

Widget _app(ProviderContainer container, PostCardOut card) =>
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(
          body: SingleChildScrollView(
            child: PostCard(card: card, keyPrefix: 'feed'),
          ),
        ),
      ),
    );

/// Lets the bundle report missing assets and runs the frames after it.
Future<void> _settleImages(WidgetTester tester) async {
  for (var i = 0; i < 8; i++) {
    await tester.runAsync(
      () => Future<void>.delayed(const Duration(milliseconds: 20)),
    );
    await tester.pump();
  }
}

Finder _imageWith(String url) =>
    find.byWidgetPredicate((w) => w is RemoteImage && w.url == url);

void main() {
  testWidgets('an image that fails to load fetches the post once and shows '
      'the fresh URL', (tester) async {
    final repo = _Posts([_card(_fresh, likes: 3)]);
    final container = _container(repo);
    await tester.pumpWidget(_app(container, _card(_expired)));
    await _settleImages(tester);

    expect(tester.takeException(), isNull);
    expect(repo.gets, 1);
    expect(_imageWith(_fresh), findsOneWidget);
    expect(_imageWith(_expired), findsNothing);
    expect(find.text('Fotoğraf yüklenemedi'), findsNothing);
    // The answer also refreshed the post's counters.
    expect(container.read(postCacheProvider).posts['p1']!.likeCount, 3);
  });

  testWidgets('a fresh URL that fails again does not fetch again (no loop)', (
    tester,
  ) async {
    final repo = _Posts([_card(_stillBroken)]);
    final container = _container(repo);
    await tester.pumpWidget(_app(container, _card(_expired)));
    await _settleImages(tester);
    await _settleImages(tester);

    expect(tester.takeException(), isNull);
    expect(repo.gets, 1);
    expect(_imageWith(_stillBroken), findsOneWidget);
    expect(find.text('Fotoğraf yüklenemedi'), findsOneWidget);
  });

  testWidgets('a failed refetch keeps the placeholder and does not retry', (
    tester,
  ) async {
    final repo = _Posts([const NetworkException()]);
    final container = _container(repo);
    await tester.pumpWidget(_app(container, _card(_expired)));
    await _settleImages(tester);
    await tester.pumpWidget(_app(container, _card(_expired)));
    await _settleImages(tester);

    expect(tester.takeException(), isNull);
    expect(repo.gets, 1);
    expect(find.text('Fotoğraf yüklenemedi'), findsOneWidget);
  });

  testWidgets('a 404 on the refetch drops the post', (tester) async {
    final repo = _Posts([
      const ProblemException(status: 404, code: 'post_not_found'),
    ]);
    final container = _container(repo);
    await tester.pumpWidget(_app(container, _card(_expired)));
    await _settleImages(tester);

    expect(repo.gets, 1);
    expect(container.read(postCacheProvider).deleted, contains('p1'));
    expect(find.byKey(const ValueKey('feed.item.p1')), findsNothing);
  });

  testWidgets('the post detail answer replaces an older refetched card', (
    tester,
  ) async {
    // The list's image fails, the refetch answers a URL that has expired
    // by the time the detail opens; the detail's GET answers fresh URLs.
    final repo = _Posts([_card(_stillBroken), _card(_fresh, likes: 5)]);
    final container = _container(repo);
    await tester.pumpWidget(_app(container, _card(_expired)));
    await _settleImages(tester);
    expect(repo.gets, 1);
    expect(_imageWith(_stillBroken), findsOneWidget);

    final detail = await tester.runAsync(
      () => container.read(postDetailProvider('p1').future),
    );
    expect(repo.gets, 2);
    await tester.pumpWidget(_app(container, detail!));
    await _settleImages(tester);

    expect(tester.takeException(), isNull);
    expect(_imageWith(_fresh), findsOneWidget);
    expect(_imageWith(_stillBroken), findsNothing);
    expect(find.text('Fotoğraf yüklenemedi'), findsNothing);
    final cache = container.read(postCacheProvider);
    expect(cache.cards['p1']!.media.single.displayUrl, _fresh);
    expect(cache.imageRefetches, isEmpty);
    expect(cache.posts['p1']!.likeCount, 5);
  });

  test('a list load replaces the refetched card and allows one more '
      'refetch', () async {
    final repo = _Posts([_card(_fresh), _card(_fresh)]);
    final container = _container(repo);
    final actions = container.read(postActionsProvider);

    await actions.refetchAfterImageError('p1');
    await actions.refetchAfterImageError('p1');
    expect(repo.gets, 1);
    expect(container.read(postCacheProvider).cards['p1'], isNotNull);

    container.read(postCacheProvider.notifier).rememberLoaded([
      _card(_expired).post,
    ]);
    expect(container.read(postCacheProvider).cards, isEmpty);
    expect(container.read(postCacheProvider).imageRefetches, isEmpty);

    await actions.refetchAfterImageError('p1');
    expect(repo.gets, 2);
  });
}
