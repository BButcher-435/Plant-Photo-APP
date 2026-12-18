/// State of the species encyclopedia (S10, S11).
library;

import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/social_graph/presentation/social_state.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Filters of the encyclopedia list. [q] non-null means search mode: one
/// page of at most 50 results, never a cursor (SCREENS.md S10).
typedef SpeciesFilter = ({
  String? q,
  String? category,
  bool endemic,
  bool protected,
});

/// Whether [text] is long enough to search: at least 2 letters or digits.
bool isSearchable(String text) =>
    RegExp(r'[\p{L}\p{N}]', unicode: true).allMatches(text).length >= 2;

/// The species list for one filter.
final speciesPagerProvider = NotifierProvider.autoDispose
    .family<
      CursorPager<SpeciesSummary>,
      PagedState<SpeciesSummary>,
      SpeciesFilter
    >(
      (filter) => CursorPager<SpeciesSummary>(
        fetcher: (ref) {
          final repo = ref.watch(speciesRepositoryProvider);
          final query = SpeciesQuery(
            q: filter.q,
            category: filter.category,
            endemic: filter.endemic ? true : null,
            protected: filter.protected ? true : null,
          );
          final q = filter.q;
          return (cursor) => q != null
              ? repo.list(query, limit: 50)
              : repo.list(query, cursor: cursor);
        },
        idOf: (s) => s.id,
      ),
    );

/// `GET /species/{species_id}`.
final speciesDetailProvider = FutureProvider.autoDispose
    .family<SpeciesDetail, String>(
      (ref, speciesId) =>
          ref.watch(speciesRepositoryProvider).detail(speciesId),
      retry: socialNoRetry,
    );

/// `GET /species/{species_id}/bookmark`.
final speciesBookmarkProvider = FutureProvider.autoDispose.family<bool, String>(
  (ref, speciesId) {
    ref.watch(sessionGenerationProvider);
    return ref.watch(speciesRepositoryProvider).isBookmarked(speciesId);
  },
  retry: socialNoRetry,
);

/// Public verified observations of a species, newest first.
final speciesObservationsPagerProvider = NotifierProvider.autoDispose
    .family<
      CursorPager<ObservationCardOut>,
      PagedState<ObservationCardOut>,
      String
    >(
      (speciesId) => CursorPager<ObservationCardOut>(
        fetcher: (ref) {
          final repo = ref.watch(speciesRepositoryProvider);
          return (cursor) => repo.observations(speciesId, cursor: cursor);
        },
        idOf: (o) => o.id,
      ),
    );
