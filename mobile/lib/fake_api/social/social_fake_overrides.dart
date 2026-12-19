/// Provider overrides that run feed and posts on the fake world in tests.
library;

import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/social/fake_post_repositories.dart';
import 'package:circuif/fake_api/social/fake_social_store.dart';
import 'package:circuif/features/feed/feed_providers.dart';
import 'package:circuif/features/posts/posts_providers.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

/// Fake feed and post repositories on [backend]; use together with
/// `coreFakeOverrides(backend)`.
List<Override> socialFakeOverrides(FakeBackend backend) => [
  feedRepositoryProvider.overrideWith(
    (ref) => FakeFeedRepository(
      FakeSocialStore.of(backend),
      ref.read(accessTokenGateProvider),
    ),
  ),
  postRepositoryProvider.overrideWith(
    (ref) => FakePostRepository(
      FakeSocialStore.of(backend),
      ref.read(accessTokenGateProvider),
    ),
  ),
];
