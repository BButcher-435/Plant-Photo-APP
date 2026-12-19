/// Provider overrides that run the settings and account features on a
/// [FakeBackend] (tests in fake mode, whatever the define says).
library;

import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/settings/fake_settings_repository.dart';
import 'package:circuif/features/account/account_providers.dart';
import 'package:circuif/features/settings/settings_providers.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

/// Overrides of the settings and account repositories; use together with
/// `coreFakeOverrides(backend)`.
List<Override> accountFakeOverrides(FakeBackend backend) => [
  settingsRepositoryProvider.overrideWith(
    (ref) =>
        FakeSettingsRepository(backend, ref.read(accessTokenGateProvider)),
  ),
  accountRepositoryProvider.overrideWith(
    (ref) => FakeAccountRepository(backend, ref.read(accessTokenGateProvider)),
  ),
];
