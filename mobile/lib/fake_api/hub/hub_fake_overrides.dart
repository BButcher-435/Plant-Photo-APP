/// Provider overrides that run the hub on the fake world in tests.
library;

import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/hub/fake_hub_repository.dart';
import 'package:circuif/fake_api/hub/fake_hub_world.dart';
import 'package:circuif/features/hub/hub_providers.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

/// The fake hub repository on [backend]; use together with
/// `coreFakeOverrides(backend)`.
List<Override> hubFakeOverrides(FakeBackend backend) => [
  hubRepositoryProvider.overrideWith(
    (ref) => FakeHubRepository(
      FakeHubWorld.of(backend),
      ref.read(accessTokenGateProvider),
    ),
  ),
];
