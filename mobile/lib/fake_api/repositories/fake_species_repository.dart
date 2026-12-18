/// Fake [SpeciesRepository] on [FakeBackend].
library;

import 'package:circuif/core/api/access_token_gate.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/fake_api/fake_paging.dart';
import 'package:circuif/features/species/data/species_operations.dart';
import 'package:circuif/features/species/domain/species_repository.dart';

/// [SpeciesRepository] answering from the fake world.
final class FakeSpeciesRepository implements SpeciesRepository {
  /// Creates the repository.
  FakeSpeciesRepository(this._backend, this._gate);

  final FakeBackend _backend;
  final AccessTokenGate _gate;

  @override
  Future<List<CategoryOut>> categories() async {
    await _backend.call(SpeciesOperations.categories.id);
    return _backend.categories
        .map((c) => CategoryOut.fromJson(c.toJson()))
        .toList(growable: false);
  }

  @override
  Future<CursorPage<SpeciesSummary>> list(
    SpeciesQuery query, {
    String? cursor,
    int limit = 20,
  }) async {
    await _backend.call(SpeciesOperations.list.id);
    final hasQ = query.q != null && query.q!.trim().isNotEmpty;
    if (hasQ && cursor != null) {
      throw const ProblemException(status: 422, code: 'invalid_cursor');
    }
    final found = _backend.searchSpecies(query);
    final scope =
        'species|${query.category}|${query.endemic}|${query.protected}|${query.sensitive}';
    final page = hasQ
        ? CursorPage(items: found.take(limit).toList())
        : fakePage(found, scope: scope, cursor: cursor, limit: limit);
    return CursorPage(
      items: page.items
          .map((s) => SpeciesSummary.fromJson(s.summary.toJson()))
          .toList(growable: false),
      nextCursor: page.nextCursor,
    );
  }

  @override
  Future<SpeciesDetail> detail(String speciesId) async {
    await _backend.call(SpeciesOperations.detail.id);
    return SpeciesDetail.fromJson(
      _backend.requireSpecies(speciesId).detail.toJson(),
    );
  }

  @override
  Future<bool> isBookmarked(String speciesId) =>
      _gate.authorized((token) async {
        await _backend.call(SpeciesOperations.bookmarkState.id);
        final user = _backend.userForToken(token);
        _backend.requireSpecies(speciesId);
        return _backend.speciesBookmarks.contains('${user.id}|$speciesId');
      });

  @override
  Future<bool> bookmark(String speciesId) => _gate.authorized((token) async {
    await _backend.call(SpeciesOperations.bookmark.id);
    final user = _backend.userForToken(token);
    _backend.requireSpecies(speciesId);
    _backend.speciesBookmarks.add('${user.id}|$speciesId');
    return true;
  });

  @override
  Future<void> unbookmark(String speciesId) => _gate.authorized((token) async {
    await _backend.call(SpeciesOperations.unbookmark.id);
    final user = _backend.userForToken(token);
    _backend.requireSpecies(speciesId);
    _backend.speciesBookmarks.remove('${user.id}|$speciesId');
  });

  @override
  Future<CursorPage<ObservationCardOut>> observations(
    String speciesId, {
    String? cursor,
    int limit = 20,
  }) => _gate.authorized((token) async {
    await _backend.call(SpeciesOperations.observations.id);
    _backend.userForToken(token);
    _backend.requireSpecies(speciesId);
    final page = fakePage(
      _backend.publicObservationsOfSpecies(speciesId),
      scope: 'species-observations|$speciesId',
      cursor: cursor,
      limit: limit,
      maxLimit: 50,
    );
    return CursorPage(
      items: page.items
          .map(
            (o) => ObservationCardOut.fromJson(_backend.observationCardJson(o)),
          )
          .toList(growable: false),
      nextCursor: page.nextCursor,
    );
  });
}
