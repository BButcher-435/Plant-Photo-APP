/// Provider overrides that run the moderator panel on the fake world
/// (tests in "fake mode", whatever the define says). Use next to
/// `coreFakeOverrides(backend)`.
library;

import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/fake_api/moderation/fake_moderation_repository.dart';
import 'package:circuif/fake_api/moderation/fake_moderation_world.dart';
import 'package:circuif/features/moderation/moderation_providers.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

/// Overrides of the moderation repository with the fake implementation.
List<Override> moderationFakeOverrides() => [
  moderationRepositoryProvider.overrideWith(
    (ref) => FakeModerationRepository(
      ref.watch(fakeModerationWorldProvider),
      ref.read(accessTokenGateProvider),
    ),
  ),
];
