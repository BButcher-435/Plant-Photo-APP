/// Providers of the support feature's data layer.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/fake_api/panel/fake_panel_repositories.dart';
import 'package:circuif/fake_api/panel/fake_panel_world.dart';
import 'package:circuif/features/support/data/http_support_repository.dart';
import 'package:circuif/features/support/domain/support_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The support repository.
final supportRepositoryProvider = Provider<SupportRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeSupportRepository(
      ref.watch(fakePanelWorldProvider),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpSupportRepository(ref.watch(apiClientProvider));
});
