/// Providers of the species feature's data layer.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/fake_api/repositories/fake_species_repository.dart';
import 'package:circuif/features/species/data/http_species_repository.dart';
import 'package:circuif/features/species/domain/species_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The species repository.
final speciesRepositoryProvider = Provider<SpeciesRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeSpeciesRepository(
      ref.watch(fakeBackendProvider),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpSpeciesRepository(ref.watch(apiClientProvider));
});

/// The category list (cached in memory for the app's lifetime).
final speciesCategoriesProvider = FutureProvider<List<CategoryOut>>(
  (ref) => ref.watch(speciesRepositoryProvider).categories(),
);
