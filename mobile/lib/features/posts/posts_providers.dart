/// Providers of the posts feature's data layer.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/fake_api/social/fake_post_repositories.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/posts/data/http_post_repository.dart';
import 'package:circuif/features/posts/domain/post_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Posts, likes, bookmarks, comments and saved items.
final postRepositoryProvider = Provider<PostRepository>((ref) {
  if (Env.useFakeApi) {
    return FakePostRepository(
      FakeSocialStore.of(ref.watch(fakeBackendProvider)),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpPostRepository(ref.watch(apiClientProvider));
});
