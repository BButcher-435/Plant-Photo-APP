/// Providers of the observations feature's data layer.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/fake_api/repositories/fake_observation_repository.dart';
import 'package:circuif/features/observations/data/http_observation_repository.dart';
import 'package:circuif/features/observations/domain/observation_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The observation repository.
final observationRepositoryProvider = Provider<ObservationRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeObservationRepository(
      ref.watch(fakeBackendProvider),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpObservationRepository(ref.watch(apiClientProvider));
});
