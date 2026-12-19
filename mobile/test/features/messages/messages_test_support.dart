import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_overrides.dart';
import 'package:circuif/fake_api/messages/fake_messages_overrides.dart';
import 'package:circuif/fake_api/messages/fake_messages_world.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

/// Password accepted by the fake server for every seed account.
const String testPassword = 'dogaseverim1';

/// Every override the messages tests need on [backend].
List<Override> messagesTestOverrides(FakeBackend backend) => [
  ...coreFakeOverrides(backend),
  ...messagesFakeOverrides(),
];

/// A container signed in as [email] on a fresh zero-latency fake world.
Future<(ProviderContainer, FakeBackend, FakeMessagesWorld)> signedInContainer({
  String email = 'demo@example.com',
}) async {
  final backend = newTestBackend();
  final container = ProviderContainer(
    overrides: messagesTestOverrides(backend),
  );
  await container
      .read(sessionControllerProvider.notifier)
      .signIn(email, testPassword);
  return (container, backend, container.read(fakeMessagesWorldProvider));
}
