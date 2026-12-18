/// Providers of the social graph feature's data layer.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/fake_api/graph/fake_graph_repositories.dart';
import 'package:circuif/fake_api/graph/fake_graph_world.dart';
import 'package:circuif/features/social_graph/data/http_social_graph_repository.dart';
import 'package:circuif/features/social_graph/domain/social_graph_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Profiles, follows, follow requests, blocks and reports.
final socialGraphRepositoryProvider = Provider<SocialGraphRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeSocialGraphRepository(
      FakeGraphWorld.of(ref.watch(fakeBackendProvider)),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpSocialGraphRepository(ref.watch(apiClientProvider));
});
