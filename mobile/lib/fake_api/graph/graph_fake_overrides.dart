/// Provider overrides that run profiles and the social graph on the fake
/// world in tests.
library;

import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/graph/fake_graph_repositories.dart';
import 'package:circuif/fake_api/graph/fake_graph_world.dart';
import 'package:circuif/features/profile/profile_providers.dart';
import 'package:circuif/features/social_graph/social_graph_providers.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

/// Fake graph and profile repositories on [backend]; use together with
/// `coreFakeOverrides(backend)`.
List<Override> graphFakeOverrides(FakeBackend backend) => [
  socialGraphRepositoryProvider.overrideWith(
    (ref) => FakeSocialGraphRepository(
      FakeGraphWorld.of(backend),
      ref.read(accessTokenGateProvider),
    ),
  ),
  profileRepositoryProvider.overrideWith(
    (ref) => FakeProfileRepository(
      FakeGraphWorld.of(backend),
      ref.read(accessTokenGateProvider),
    ),
  ),
];
