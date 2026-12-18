/// Providers of the profile feature's data layer.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/fake_api/graph/fake_graph_repositories.dart';
import 'package:circuif/fake_api/graph/fake_graph_world.dart';
import 'package:circuif/features/profile/data/http_profile_repository.dart';
import 'package:circuif/features/profile/domain/profile_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Journal, journal summary and badges.
final profileRepositoryProvider = Provider<ProfileRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeProfileRepository(
      FakeGraphWorld.of(ref.watch(fakeBackendProvider)),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpProfileRepository(ref.watch(apiClientProvider));
});
