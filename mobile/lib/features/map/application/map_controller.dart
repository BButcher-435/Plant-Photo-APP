/// State and request discipline of the discovery map (SCREENS.md S06,
/// API_NOTES.md 12.4): 500 ms debounce after camera moves, padded
/// viewports, an in-memory cache per layer, `Retry-After` on 429 and the
/// zoom-in hint for viewports the API does not serve.
library;

import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/features/map/domain/map_models.dart';
import 'package:circuif/features/map/domain/map_repository.dart';
import 'package:circuif/features/map/domain/map_viewport.dart';
import 'package:circuif/features/map/map_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The species filter of the map, with what the map needs to know about
/// the species.
final class MapSpeciesFilter {
  /// Creates a filter.
  const MapSpeciesFilter({
    required this.id,
    required this.name,
    required this.sensitive,
  });

  /// A filter for [species] (from S10, S11 or the species picker).
  factory MapSpeciesFilter.fromSummary(SpeciesSummary species) =>
      MapSpeciesFilter(
        id: species.id,
        name: species.commonNameTr ?? species.scientificName,
        sensitive:
            species.isLocationSensitive ||
            species.isEndemic ||
            species.isProtected,
      );

  /// `species_id`.
  final String id;

  /// Display name.
  final String name;

  /// Whether the species may only appear in the heatmap: no points are
  /// requested for it (SCREENS.md S06, `map.sensitiveInfo`).
  final bool sensitive;
}

const Object _keep = Object();

/// What the map shows.
final class MapViewState {
  /// Creates a state.
  const MapViewState({
    this.category,
    this.month,
    this.species,
    this.showPoints = true,
    this.showHeatmap = true,
    this.heatmap,
    this.observations,
    this.loading = false,
    this.zoomIn = false,
    this.rateLimitedUntil,
    this.error,
    this.loaded = false,
    this.fitTurkeyRequests = 0,
  });

  /// Category filter (`category`), `null` for all.
  final String? category;

  /// Month filter of the heatmap (1-12), `null` for all months.
  final int? month;

  /// Species filter.
  final MapSpeciesFilter? species;

  /// Whether the points/clusters layer is on.
  final bool showPoints;

  /// Whether the heatmap layer is on.
  final bool showHeatmap;

  /// The drawn heatmap (kept while a new one loads).
  final HeatmapOut? heatmap;

  /// The drawn points or clusters (kept while new ones load).
  final MapObservationsOut? observations;

  /// Whether a request is running.
  final bool loading;

  /// Whether the viewport is too large to request ("Daha fazla
  /// yakınlaştır").
  final bool zoomIn;

  /// No map request is sent before this time (429 `Retry-After`).
  final DateTime? rateLimitedUntil;

  /// The last failure other than 429 and the zoom hint.
  final Object? error;

  /// Whether at least one answer arrived.
  final bool loaded;

  /// Incremented when the camera should fit Turkey (species opened from
  /// S11).
  final int fitTurkeyRequests;

  /// Whether the points layer is suppressed for a sensitive species.
  bool get pointsSuppressed => species?.sensitive ?? false;

  /// Whether the drawn layers hold nothing.
  bool get isEmpty =>
      (heatmap?.cells.isEmpty ?? true) && (observations?.isEmpty ?? true);

  MapViewState _copy({
    Object? category = _keep,
    Object? month = _keep,
    Object? species = _keep,
    bool? showPoints,
    bool? showHeatmap,
    Object? heatmap = _keep,
    Object? observations = _keep,
    bool? loading,
    bool? zoomIn,
    Object? rateLimitedUntil = _keep,
    Object? error = _keep,
    bool? loaded,
    int? fitTurkeyRequests,
  }) => MapViewState(
    category: identical(category, _keep) ? this.category : category as String?,
    month: identical(month, _keep) ? this.month : month as int?,
    species: identical(species, _keep)
        ? this.species
        : species as MapSpeciesFilter?,
    showPoints: showPoints ?? this.showPoints,
    showHeatmap: showHeatmap ?? this.showHeatmap,
    heatmap: identical(heatmap, _keep) ? this.heatmap : heatmap as HeatmapOut?,
    observations: identical(observations, _keep)
        ? this.observations
        : observations as MapObservationsOut?,
    loading: loading ?? this.loading,
    zoomIn: zoomIn ?? this.zoomIn,
    rateLimitedUntil: identical(rateLimitedUntil, _keep)
        ? this.rateLimitedUntil
        : rateLimitedUntil as DateTime?,
    error: identical(error, _keep) ? this.error : error,
    loaded: loaded ?? this.loaded,
    fitTurkeyRequests: fitTurkeyRequests ?? this.fitTurkeyRequests,
  );
}

final class _CacheEntry<T> {
  _CacheEntry(this.key, this.zoom, this.box, this.fetchedAt, this.value);

  final String key;
  final int zoom;
  final MapBbox box;
  final DateTime fetchedAt;
  final T value;
}

/// In-memory LRU cache of one layer (API_NOTES.md 12.4): an entry is
/// reused for the same filters and zoom when its padded box contains the
/// visible bounds and it is younger than [ttl]. Never written to disk.
final class MapLayerCache<T> {
  /// Creates a cache.
  MapLayerCache({required this.ttl, this.capacity = 20});

  /// Lifetime of an entry.
  final Duration ttl;

  /// Largest number of entries.
  final int capacity;

  final List<_CacheEntry<T>> _entries = [];

  /// Number of entries.
  int get length => _entries.length;

  /// The cached answer for [viewport], or `null`.
  T? lookup(String key, MapViewport viewport, DateTime now) {
    final zoom = viewport.requestZoom;
    for (var i = _entries.length - 1; i >= 0; i--) {
      final entry = _entries[i];
      if (now.difference(entry.fetchedAt) >= ttl) {
        _entries.removeAt(i);
        continue;
      }
      if (entry.key == key &&
          entry.zoom == zoom &&
          entry.box.containsViewport(viewport)) {
        _entries
          ..removeAt(i)
          ..add(entry);
        return entry.value;
      }
    }
    return null;
  }

  /// Stores [value] for [box] at [zoom].
  void put(String key, int zoom, MapBbox box, DateTime now, T value) {
    _entries.add(_CacheEntry(key, zoom, box, now, value));
    while (_entries.length > capacity) {
      _entries.removeAt(0);
    }
  }

  /// Drops every entry.
  void clear() => _entries.clear();
}

/// The discovery map state, kept for the app's lifetime and reset at every
/// sign-in and sign-out.
final mapControllerProvider = NotifierProvider<MapViewController, MapViewState>(
  MapViewController.new,
);

/// Loads the map layers for the camera's viewport.
class MapViewController extends Notifier<MapViewState> {
  /// Wait after the last camera move before requesting.
  static const Duration debounce = Duration(milliseconds: 500);

  /// Cache lifetime of heatmaps.
  static const Duration heatmapTtl = Duration(seconds: 120);

  /// Cache lifetime of points and clusters.
  static const Duration pointsTtl = Duration(seconds: 60);

  /// Wait on 429 without a `Retry-After` value.
  static const Duration defaultRetryAfter = Duration(seconds: 30);

  final MapLayerCache<HeatmapOut> _heatmaps = MapLayerCache(ttl: heatmapTtl);
  final MapLayerCache<MapObservationsOut> _points = MapLayerCache(
    ttl: pointsTtl,
  );
  Timer? _debounce;
  Timer? _retry;
  MapViewport? _viewport;
  int _generation = 0;

  @override
  MapViewState build() {
    ref.watch(sessionGenerationProvider);
    ref.onDispose(() {
      _debounce?.cancel();
      _retry?.cancel();
    });
    _heatmaps.clear();
    _points.clear();
    _viewport = null;
    _generation++;
    return const MapViewState();
  }

  /// The camera moved to [viewport]; layers load 500 ms after the last move.
  void onCameraChanged(MapViewport viewport) {
    _viewport = viewport;
    _schedule();
  }

  /// Sets the category filter (`null`: all categories).
  void setCategory(String? category) {
    if (category == state.category) {
      return;
    }
    state = state._copy(category: category);
    _schedule();
  }

  /// Sets the heatmap month filter (`null`: all months).
  void setMonth(int? month) {
    if (month == state.month) {
      return;
    }
    state = state._copy(month: month);
    _schedule();
  }

  /// Sets or clears the species filter. A sensitive species drops the
  /// points layer at once.
  void setSpecies(MapSpeciesFilter? species) {
    state = state._copy(
      species: species,
      observations: (species?.sensitive ?? false) ? null : _keep,
    );
    _schedule();
  }

  /// Opens the map for [species] fitted to Turkey (S11 "Haritada göster").
  void showSpecies(MapSpeciesFilter species) {
    state = state._copy(
      species: species,
      category: null,
      observations: species.sensitive ? null : _keep,
      fitTurkeyRequests: state.fitTurkeyRequests + 1,
    );
    _schedule();
  }

  /// Turns the points/clusters layer on or off.
  void setShowPoints(bool show) {
    state = state._copy(showPoints: show, observations: show ? _keep : null);
    if (show) {
      _schedule();
    }
  }

  /// Turns the heatmap layer on or off.
  void setShowHeatmap(bool show) {
    state = state._copy(showHeatmap: show, heatmap: show ? _keep : null);
    if (show) {
      _schedule();
    }
  }

  void _schedule() {
    _debounce?.cancel();
    _debounce = Timer(debounce, () => unawaited(refresh()));
  }

  String get _filterKey =>
      '${state.category}|${state.species?.id}|${state.month}';

  /// Loads the layers of the last viewport now (cache first). Does nothing
  /// while a 429 wait is running.
  Future<void> refresh() async {
    _debounce?.cancel();
    final viewport = _viewport;
    if (viewport == null) {
      return;
    }
    final clock = ref.read(clockProvider);
    final now = clock.now();
    final until = state.rateLimitedUntil;
    if (until != null && now.isBefore(until)) {
      return;
    }
    final box = MapBbox.forViewport(viewport);
    if (box == null) {
      state = state._copy(zoomIn: true, loading: false, rateLimitedUntil: null);
      return;
    }
    final wantHeat = state.showHeatmap;
    final wantPoints = state.showPoints && !state.pointsSuppressed;
    final heatKey = _filterKey;
    final pointsKey = '${state.category}|${state.species?.id}';
    final cachedHeat = wantHeat
        ? _heatmaps.lookup(heatKey, viewport, now)
        : null;
    final cachedPoints = wantPoints
        ? _points.lookup(pointsKey, viewport, now)
        : null;
    final needHeat = wantHeat && cachedHeat == null;
    final needPoints = wantPoints && cachedPoints == null;
    final generation = ++_generation;
    if (!needHeat && !needPoints) {
      state = state._copy(
        heatmap: cachedHeat,
        observations: cachedPoints,
        loading: false,
        zoomIn: false,
        rateLimitedUntil: null,
        error: null,
        loaded: true,
      );
      return;
    }
    state = state._copy(loading: true, zoomIn: false, rateLimitedUntil: null);
    final repo = ref.read(mapRepositoryProvider);
    final zoom = viewport.requestZoom;
    final species = state.species?.id;
    final category = state.category;
    Future<List<Object?>> fetch(MapBbox requested) => Future.wait<Object?>([
      if (needHeat)
        repo.heatmap(
          MapLayerQuery(
            bbox: requested.query,
            zoom: zoom,
            category: category,
            speciesId: species,
            month: state.month,
          ),
        )
      else
        Future.value(cachedHeat),
      if (needPoints)
        repo.observations(
          MapLayerQuery(
            bbox: requested.query,
            zoom: zoom,
            category: category,
            speciesId: species,
          ),
        )
      else
        Future.value(cachedPoints),
    ]);
    try {
      var used = box;
      List<Object?> answers;
      try {
        answers = await fetch(box);
      } on ProblemException catch (e) {
        // A tall phone viewport padded by 25 % per side can hold more
        // heatmap cells than the server allows (422 `bbox_too_large`) while
        // the viewport itself fits: ask once more without the padding.
        final tight = MapBbox.forViewport(viewport, padding: 0);
        if (e.code != 'bbox_too_large' ||
            tight == null ||
            tight.query == box.query ||
            !ref.mounted ||
            generation != _generation) {
          rethrow;
        }
        used = tight;
        answers = await fetch(tight);
      }
      if (!ref.mounted || generation != _generation) {
        return;
      }
      final heat = answers[0] as HeatmapOut?;
      final points = _withoutSensitive(answers[1] as MapObservationsOut?);
      final stored = clock.now();
      if (needHeat && heat != null) {
        _heatmaps.put(heatKey, zoom, used, stored, heat);
      }
      if (needPoints && points != null) {
        _points.put(pointsKey, zoom, used, stored, points);
      }
      state = state._copy(
        heatmap: heat,
        observations: points,
        loading: false,
        error: null,
        loaded: true,
      );
    } on ProblemException catch (e) {
      if (!ref.mounted || generation != _generation) {
        return;
      }
      if (e.status == 429) {
        final wait = e.retryAfter ?? defaultRetryAfter;
        state = state._copy(
          loading: false,
          rateLimitedUntil: clock.now().add(wait),
        );
        _retry?.cancel();
        _retry = Timer(wait, () => unawaited(refresh()));
      } else if (e.code == 'bbox_too_large' || e.code == 'invalid_bbox') {
        state = state._copy(loading: false, zoomIn: true);
      } else {
        state = state._copy(loading: false, error: e);
      }
    } on ApiException catch (e) {
      if (!ref.mounted || generation != _generation) {
        return;
      }
      state = state._copy(loading: false, error: e);
    }
  }

  /// Defence in depth (TASK.md P6): points of endemic, protected or
  /// location-sensitive species are dropped, whatever the server sent.
  static MapObservationsOut? _withoutSensitive(MapObservationsOut? answer) =>
      switch (answer) {
        MapPointsOut(:final points) => MapPointsOut(
          points: [
            for (final point in points)
              if (!point.species.cellsOnly) point,
          ],
        ),
        _ => answer,
      };
}
