/// Providers of the review feature's data layer.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/fake_api/panel/fake_panel_repositories.dart';
import 'package:circuif/fake_api/panel/fake_panel_world.dart';
import 'package:circuif/features/review/data/http_review_repository.dart';
import 'package:circuif/features/review/domain/review_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The review repository.
final reviewRepositoryProvider = Provider<ReviewRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeReviewRepository(
      ref.watch(fakePanelWorldProvider),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpReviewRepository(ref.watch(apiClientProvider));
});
