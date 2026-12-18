/// Providers of the map feature's data layer.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/h3/h3_providers.dart';
import 'package:circuif/fake_api/map/fake_map_repository.dart';
import 'package:circuif/features/map/data/http_map_repository.dart';
import 'package:circuif/features/map/domain/map_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The map repository.
final mapRepositoryProvider = Provider<MapRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeMapRepository(
      ref.watch(fakeBackendProvider),
      h3: ref.watch(h3ServiceProvider),
    );
  }
  return HttpMapRepository(ref.watch(apiClientProvider));
});

/// Whether the discovery map loads raster tiles. Tests override it with
/// `false` so no tile request leaves the test.
final mapTilesEnabledProvider = Provider<bool>((ref) => true);
