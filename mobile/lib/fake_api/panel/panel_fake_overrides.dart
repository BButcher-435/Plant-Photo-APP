/// Provider overrides that run notifications, help, support and expert
/// review on the fake world (tests in "fake mode", whatever the define
/// says). Use next to `coreFakeOverrides(backend)`.
library;

import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/fake_api/panel/fake_panel_repositories.dart';
import 'package:circuif/fake_api/panel/fake_panel_world.dart';
import 'package:circuif/features/help/help_providers.dart';
import 'package:circuif/features/notifications/notifications_providers.dart';
import 'package:circuif/features/review/review_providers.dart';
import 'package:circuif/features/support/support_providers.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

/// Overrides of the panel repositories with the fake implementations.
List<Override> panelFakeOverrides() => [
  notificationsRepositoryProvider.overrideWith(
    (ref) => FakeNotificationsRepository(
      ref.watch(fakePanelWorldProvider),
      ref.read(accessTokenGateProvider),
    ),
  ),
  helpRepositoryProvider.overrideWith(
    (ref) => FakeHelpRepository(
      ref.watch(fakePanelWorldProvider),
      ref.read(accessTokenGateProvider),
    ),
  ),
  supportRepositoryProvider.overrideWith(
    (ref) => FakeSupportRepository(
      ref.watch(fakePanelWorldProvider),
      ref.read(accessTokenGateProvider),
    ),
  ),
  reviewRepositoryProvider.overrideWith(
    (ref) => FakeReviewRepository(
      ref.watch(fakePanelWorldProvider),
      ref.read(accessTokenGateProvider),
    ),
  ),
];
