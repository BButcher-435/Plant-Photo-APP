/// Provider overrides that run the messages feature on the fake world
/// (tests in "fake mode", whatever the define says). Use next to
/// `coreFakeOverrides(backend)`.
library;

import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/fake_api/messages/fake_messages_repository.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

/// Overrides of the messages repository with the fake implementation.
List<Override> messagesFakeOverrides() => [
  messagesRepositoryProvider.overrideWith(
    (ref) => FakeMessagesRepository(
      ref.watch(fakeMessagesWorldProvider),
      ref.read(accessTokenGateProvider),
    ),
  ),
];
