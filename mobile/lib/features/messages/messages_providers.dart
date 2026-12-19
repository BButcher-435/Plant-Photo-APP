/// Providers of the messages feature's data layer.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/fake_api/messages/fake_messages_repository.dart';
import 'package:circuif/fake_api/messages/fake_messages_socket.dart';
import 'package:circuif/fake_api/messages/fake_messages_world.dart';
import 'package:circuif/features/messages/data/http_messages_repository.dart';
import 'package:circuif/features/messages/data/io_messages_socket.dart';
import 'package:circuif/features/messages/data/messages_socket_protocol.dart';
import 'package:circuif/features/messages/domain/messages_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The fake messages state on the fake backend (fake mode and tests).
final fakeMessagesWorldProvider = Provider<FakeMessagesWorld>(
  (ref) => FakeMessagesWorld(ref.watch(fakeBackendProvider)),
);

/// The messages repository.
final messagesRepositoryProvider = Provider<MessagesRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeMessagesRepository(
      ref.watch(fakeMessagesWorldProvider),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpMessagesRepository(ref.watch(apiClientProvider));
});

/// The WebSocket of live messages (`/messages/ws` next to the API root of
/// the [ApiClient](apiClientProvider), or the fake server). `null` turns
/// the socket off: the sync controller then only polls.
final messagesSocketConnectorProvider = Provider<MessagesSocketConnector?>((
  ref,
) {
  if (Env.useFakeApi) {
    return FakeMessagesSocketConnector(ref.watch(fakeMessagesWorldProvider));
  }
  return IoMessagesSocketConnector(
    messagesSocketUri(ref.watch(apiClientProvider).dio.options.baseUrl),
  );
});
