import 'package:circuif/app/routes.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import '../feed/feed_test_app.dart';

/// The seeded photo post of the demo user with a comment thread.
FakePost _demoPhotoPost(FakeBackend backend) => FakeSocialStore.of(backend)
    .posts
    .values
    .firstWhere(
      (p) =>
          p.authorId == backend.userIdsByKey['demo'] &&
          p.kind == PostKind.photo,
    );

void main() {
  late FakeBackend backend;
  late ProviderContainer container;

  void tallView(WidgetTester tester) {
    tester.view.physicalSize = const Size(360, 3000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
  }

  setUp(() async {
    backend = newTestBackend();
    container = feedContainer(backend);
    addTearDown(container.dispose);
    await feedSignIn(container);
  });

  testWidgets('post detail lists comments; replies only on top-level', (
    tester,
  ) async {
    final post = _demoPhotoPost(backend);
    final store = FakeSocialStore.of(backend);
    final top = store.topLevelComments(post.id);
    final withReply = top.firstWhere(
      (c) => store.comments.values.any((r) => r.parentId == c.id),
    );
    tallView(tester);
    await tester.pumpWidget(
      feedTestApp(container, initial: AppRoutes.postDetail(post.id)),
    );
    await tester.pumpAndSettle();

    expect(find.byKey(ValueKey('postDetail.item.${post.id}')), findsOneWidget);
    for (final c in top) {
      expect(
        find.byKey(ValueKey('postDetail.comment.${c.id}')),
        findsOneWidget,
      );
      expect(find.byKey(ValueKey('postDetail.reply.${c.id}')), findsOneWidget);
    }
    await tester.tap(
      find.byKey(ValueKey('postDetail.showReplies.${withReply.id}')),
    );
    await tester.pumpAndSettle();
    final reply = store.comments.values.firstWhere(
      (r) => r.parentId == withReply.id,
    );
    expect(
      find.byKey(ValueKey('postDetail.comment.${reply.id}')),
      findsOneWidget,
    );
    expect(find.byKey(ValueKey('postDetail.reply.${reply.id}')), findsNothing);

    // Reply to the top-level comment through the composer.
    await tester.tap(find.byKey(ValueKey('postDetail.reply.${withReply.id}')));
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey('postDetail.replyTarget')),
      findsOneWidget,
    );
    await tester.enterText(
      find.byKey(const ValueKey('postDetail.input')),
      'Teşekkürler!',
    );
    await tester.tap(find.byKey(const ValueKey('postDetail.send')));
    await tester.pumpAndSettle();
    final created = store.comments.values.last;
    expect(created.body, 'Teşekkürler!');
    expect(created.parentId, withReply.id);
    expect(
      find.byKey(ValueKey('postDetail.comment.${created.id}')),
      findsOneWidget,
    );
    expect(find.byKey(const ValueKey('postDetail.replyTarget')), findsNothing);
  });

  testWidgets('a new top-level comment appears and can be deleted', (
    tester,
  ) async {
    final post = _demoPhotoPost(backend);
    final store = FakeSocialStore.of(backend);
    tallView(tester);
    await tester.pumpWidget(
      feedTestApp(container, initial: AppRoutes.postDetail(post.id)),
    );
    await tester.pumpAndSettle();
    final countText = find.byKey(
      ValueKey('postDetail.commentCount.${post.id}'),
    );
    final before = int.parse(tester.widget<Text>(countText).data!);

    await tester.enterText(
      find.byKey(const ValueKey('postDetail.input')),
      'Çok güzel bir manzara',
    );
    await tester.tap(find.byKey(const ValueKey('postDetail.send')));
    await tester.pumpAndSettle();
    final created = store.comments.values.last;
    expect(
      find.byKey(ValueKey('postDetail.comment.${created.id}')),
      findsOneWidget,
    );
    expect(tester.widget<Text>(countText).data, '${before + 1}');

    await tester.scrollUntilVisible(
      find.byKey(ValueKey('postDetail.deleteComment.${created.id}')),
      200,
      scrollable: find
          .descendant(
            of: find.byKey(const ValueKey('postDetail.comments.list')),
            matching: find.byType(Scrollable),
          )
          .first,
    );
    await tester.tap(
      find.byKey(ValueKey('postDetail.deleteComment.${created.id}')),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('dialog.confirm')));
    await tester.pumpAndSettle();
    expect(created.deleted, isTrue);
    expect(
      find.byKey(ValueKey('postDetail.comment.${created.id}')),
      findsNothing,
    );
    expect(tester.widget<Text>(countText).data, '$before');
  });

  testWidgets('a rejected comment keeps the text and shows the reason', (
    tester,
  ) async {
    final post = _demoPhotoPost(backend);
    tallView(tester);
    await tester.pumpWidget(
      feedTestApp(container, initial: AppRoutes.postDetail(post.id)),
    );
    await tester.pumpAndSettle();
    await tester.enterText(
      find.byKey(const ValueKey('postDetail.input')),
      'Kumar sitesi',
    );
    await tester.tap(find.byKey(const ValueKey('postDetail.send')));
    await tester.pumpAndSettle();
    expect(
      find.text('Bu içerik topluluk kurallarına uymuyor.'),
      findsOneWidget,
    );
    expect(find.text('Kumar sitesi'), findsOneWidget);
  });

  testWidgets('posts and comments of other users offer "Şikayet et"', (
    tester,
  ) async {
    final store = FakeSocialStore.of(backend);
    final demoId = backend.userIdsByKey['demo'];
    final post = store.posts.values.firstWhere(
      (p) =>
          p.authorId != demoId &&
          p.status == ContentStatus.published &&
          store.topLevelComments(p.id).isNotEmpty,
    );
    final others = store
        .topLevelComments(post.id)
        .where((c) => c.authorId != demoId)
        .toList();
    tallView(tester);
    await tester.pumpWidget(
      feedTestApp(container, initial: AppRoutes.postDetail(post.id)),
    );
    await tester.pumpAndSettle();

    for (final c in others) {
      expect(
        find.byKey(ValueKey('postDetail.reportComment.${c.id}')),
        findsOneWidget,
      );
    }
    await tester.tap(find.byKey(ValueKey('postDetail.menu.${post.id}')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(ValueKey('postDetail.menu.report.${post.id}')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('report.sheet')), findsOneWidget);
  });

  testWidgets('own comments have no report action', (tester) async {
    final post = _demoPhotoPost(backend);
    final store = FakeSocialStore.of(backend);
    final demoId = backend.userIdsByKey['demo'];
    tallView(tester);
    await tester.pumpWidget(
      feedTestApp(container, initial: AppRoutes.postDetail(post.id)),
    );
    await tester.pumpAndSettle();
    for (final c in store.topLevelComments(post.id)) {
      expect(
        find.byKey(ValueKey('postDetail.reportComment.${c.id}')),
        c.authorId == demoId ? findsNothing : findsOneWidget,
      );
    }
    expect(
      find.byKey(ValueKey('postDetail.menu.report.${post.id}')),
      findsNothing,
    );
  });

  testWidgets('a missing post shows the gone state', (tester) async {
    await tester.pumpWidget(
      feedTestApp(container, initial: AppRoutes.postDetail('missing')),
    );
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('postDetail.gone')), findsOneWidget);
    expect(find.text('Bu içerik artık mevcut değil.'), findsOneWidget);
  });

  testWidgets('compose a note: it is created and shown at the top', (
    tester,
  ) async {
    await tester.pumpWidget(feedTestApp(container));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('feed.compose')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('compose.submit')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('compose.error')), findsOneWidget);

    await tester.enterText(
      find.byKey(const ValueKey('compose.body')),
      'Bugün ilk kırlangıçları gördüm.',
    );
    await tester.tap(find.byKey(const ValueKey('compose.submit')));
    await tester.pumpAndSettle();
    final created = FakeSocialStore.of(backend).posts.values.last;
    expect(created.body, 'Bugün ilk kırlangıçları gördüm.');
    expect(created.kind, PostKind.note);
    expect(find.byKey(const ValueKey('compose.screen')), findsNothing);
    expect(find.byKey(ValueKey('feed.item.${created.id}')), findsOneWidget);
    expect(find.text('Gönderin paylaşıldı.'), findsOneWidget);
  });

  testWidgets('compose a photo post from the gallery', (tester) async {
    await tester.pumpWidget(
      feedTestApp(container, initial: AppRoutes.postCompose),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.text('Fotoğraf'));
    await tester.pumpAndSettle();
    await tester.runAsync(() async {
      await tester.tap(find.byKey(const ValueKey('compose.addPhoto')));
      await Future<void>.delayed(const Duration(milliseconds: 300));
    });
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('compose.photo.0')), findsOneWidget);
    await tester.runAsync(() async {
      await tester.tap(find.byKey(const ValueKey('compose.submit')));
      await Future<void>.delayed(const Duration(milliseconds: 500));
    });
    await tester.pumpAndSettle();
    final created = FakeSocialStore.of(backend).posts.values.last;
    expect(created.kind, PostKind.photo);
    expect(created.mediaUrls, hasLength(1));
  });

  testWidgets('edit an own note', (tester) async {
    final store = FakeSocialStore.of(backend);
    final note = store.posts.values.firstWhere(
      (p) =>
          p.authorId == backend.userIdsByKey['demo'] && p.kind == PostKind.note,
    );
    await tester.pumpWidget(
      feedTestApp(container, initial: AppRoutes.postEdit(note.id)),
    );
    await tester.pumpAndSettle();
    await tester.enterText(
      find.byKey(const ValueKey('editPost.body')),
      'Yürüyüş notlarım hazır.',
    );
    await tester.tap(find.text('Takipçiler'));
    await tester.tap(find.byKey(const ValueKey('editPost.save')));
    await tester.pumpAndSettle();
    expect(note.body, 'Yürüyüş notlarım hazır.');
    expect(note.visibility, ContentVisibility.followers);
    expect(note.status, ContentStatus.published);
  });

  testWidgets('saved items: posts, species filter and remove', (tester) async {
    final store = FakeSocialStore.of(backend);
    final demo = backend.userIdsByKey['demo']!;
    final speciesId = backend.speciesIdsByKey['crocus_ancyrensis']!;
    backend.speciesBookmarks.add('$demo|$speciesId');
    tallView(tester);
    await tester.pumpWidget(feedTestApp(container, initial: AppRoutes.saved));
    await tester.pumpAndSettle();
    final savedPosts = store.posts.values.where(
      (p) => p.bookmarks.containsKey(demo),
    );
    for (final p in savedPosts) {
      expect(
        find.byKey(ValueKey('saved.item.${p.bookmarks[demo]!.id}')),
        findsOneWidget,
      );
    }
    await tester.tap(find.byKey(const ValueKey('saved.filter.species')));
    await tester.pumpAndSettle();
    expect(find.text('Ankara çiğdemi'), findsOneWidget);
    expect(find.byKey(ValueKey('saved.iridescent.$speciesId')), findsOneWidget);
    await tester.tap(find.textContaining('Kaldır').first);
    await tester.pumpAndSettle();
    expect(backend.speciesBookmarks.contains('$demo|$speciesId'), isFalse);
    expect(find.byKey(const ValueKey('saved.empty')), findsOneWidget);
  });
}
