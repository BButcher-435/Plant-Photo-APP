/// Providers of the notifications feature's data layer.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/fake_api/panel/fake_panel_repositories.dart';
import 'package:circuif/fake_api/panel/fake_panel_world.dart';
import 'package:circuif/features/notifications/data/http_notifications_repository.dart';
import 'package:circuif/features/notifications/domain/notifications_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The notifications repository.
final notificationsRepositoryProvider = Provider<NotificationsRepository>((
  ref,
) {
  if (Env.useFakeApi) {
    return FakeNotificationsRepository(
      ref.watch(fakePanelWorldProvider),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpNotificationsRepository(ref.watch(apiClientProvider));
});
