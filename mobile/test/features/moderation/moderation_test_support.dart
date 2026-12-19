import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/graph/graph_fake_overrides.dart';
import 'package:circuif/fake_api/moderation/fake_moderation_world.dart';
import 'package:circuif/fake_api/moderation/moderation_fake_overrides.dart';
import 'package:circuif/fake_api/social/social_fake_overrides.dart';
import 'package:circuif/features/observations/presentation/map_tiles.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

/// Password accepted by the fake server for every account.
const String testPassword = 'dogaseverim1';

/// E-mail of the fake moderator account (the local part sets the role).
const String moderatorEmail = 'moderator@example.com';

/// Every override the moderation tests need on [backend].
List<Override> moderationTestOverrides(FakeBackend backend) => [
  ...coreFakeOverrides(backend),
  ...socialFakeOverrides(backend),
  ...graphFakeOverrides(backend),
  ...moderationFakeOverrides(),
  observationMapTilesEnabledProvider.overrideWithValue(false),
];

/// A container signed in as [email] on a fresh zero-latency fake world.
Future<(ProviderContainer, FakeBackend, FakeModerationWorld)>
signedInModeration({String email = moderatorEmail}) async {
  final backend = newTestBackend();
  final container = ProviderContainer(
    overrides: moderationTestOverrides(backend),
  );
  await container
      .read(sessionControllerProvider.notifier)
      .signIn(email, testPassword);
  return (container, backend, container.read(fakeModerationWorldProvider));
}
