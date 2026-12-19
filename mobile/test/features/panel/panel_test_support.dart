import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/panel/fake_panel_world.dart';
import 'package:circuif/fake_api/panel/panel_fake_overrides.dart';
import 'package:circuif/fake_api/social/social_fake_overrides.dart';
import 'package:circuif/features/observations/presentation/map_tiles.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

/// Password accepted by the fake server for every seed account.
const String testPassword = 'dogaseverim1';

/// Every override the panel tests need on [backend].
List<Override> panelTestOverrides(FakeBackend backend) => [
  ...coreFakeOverrides(backend),
  ...socialFakeOverrides(backend),
  ...panelFakeOverrides(),
  observationMapTilesEnabledProvider.overrideWithValue(false),
];

/// A container signed in as [email] on a fresh zero-latency fake world.
Future<(ProviderContainer, FakeBackend, FakePanelWorld)> signedInPanel({
  String email = 'demo@example.com',
}) async {
  final backend = newTestBackend();
  final container = ProviderContainer(overrides: panelTestOverrides(backend));
  await container
      .read(sessionControllerProvider.notifier)
      .signIn(email, testPassword);
  return (container, backend, container.read(fakePanelWorldProvider));
}
