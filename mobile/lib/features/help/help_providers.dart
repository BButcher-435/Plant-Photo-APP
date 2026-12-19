/// Providers of the help feature's data layer.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/fake_api/panel/fake_panel_repositories.dart';
import 'package:circuif/fake_api/panel/fake_panel_world.dart';
import 'package:circuif/features/help/data/http_help_repository.dart';
import 'package:circuif/features/help/domain/help_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The help repository.
final helpRepositoryProvider = Provider<HelpRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeHelpRepository(
      ref.watch(fakePanelWorldProvider),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpHelpRepository(ref.watch(apiClientProvider));
});
