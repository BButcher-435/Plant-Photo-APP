/// Provider overrides that run the messages feature on the fake world
/// (tests in "fake mode", whatever the define says). Use next to
/// `coreFakeOverrides(backend)`.
library;

import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/fake_api/messages/fake_messages_repository.dart';
import 'package:circuif/fake_api/messages/fake_messages_socket.dart';
import 'package:circuif/fake_api/messages/fake_messages_world.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

/// Overrides of the messages repository with the fake implementation.
///
/// Without [socket] the WebSocket is off and live updates come from
/// polling only (deterministic for tests that drive `pollNow`); pass a
/// [FakeMessagesSocketConnector] to run the socket on the fake world.
List<Override> messagesFakeOverrides({
  FakeMessagesSocketConnector Function(FakeMessagesWorld world)? socket,
}) => [
  messagesRepositoryProvider.overrideWith(
    (ref) => FakeMessagesRepository(
      ref.watch(fakeMessagesWorldProvider),
      ref.read(accessTokenGateProvider),
    ),
  ),
  messagesSocketConnectorProvider.overrideWith(
    (ref) => socket?.call(ref.watch(fakeMessagesWorldProvider)),
  ),
];
