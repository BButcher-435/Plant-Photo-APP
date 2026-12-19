/// Provider overrides that run the map on the fake world in tests.
library;

import 'package:circuif/core/h3/h3_providers.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/map/fake_map_repository.dart';
import 'package:circuif/features/map/map_providers.dart';
import 'package:flutter_riverpod/misc.dart' show Override;

/// The fake map repository on [backend] and no map tiles; use together
/// with `coreFakeOverrides(backend)`.
List<Override> mapFakeOverrides(FakeBackend backend) => [
  mapRepositoryProvider.overrideWith(
    (ref) => FakeMapRepository(backend, h3: ref.watch(h3ServiceProvider)),
  ),
  mapTilesEnabledProvider.overrideWithValue(false),
];
