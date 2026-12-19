/// Viewport rules of the discovery map (API_NOTES.md section 12): `bbox`
/// padding, clamping and rounding, `zoom`, the client cache and the
/// heatmap intensity.
///
/// Viewports are not personal data. Values here are never logged.
library;

import 'dart:math' as math;

/// The visible part of the map in degrees. [west]/[east] may leave
/// -180..180 when the view crosses the antimeridian.
final class MapViewport {
  /// Creates a viewport.
  const MapViewport({
    required this.west,
    required this.south,
    required this.east,
    required this.north,
    required this.zoom,
  });

  /// Western edge (longitude).
  final double west;

  /// Southern edge (latitude).
  final double south;

  /// Eastern edge (longitude).
  final double east;

  /// Northern edge (latitude).
  final double north;

  /// Camera zoom (fractional).
  final double zoom;

  /// The integer `zoom` sent to the API: floor, clamped to 0..22.
  int get requestZoom => zoom.floor().clamp(0, 22);

  /// Width in degrees.
  double get width => east - west;

  /// Whether nothing may be requested: the view is 180 degrees wide or
  /// more, or crosses the antimeridian (API_NOTES.md 12.1).
  bool get tooWide => width >= 180 || west < -180 || east > 180;
}

/// A request bounding box (`min_lon,min_lat,max_lon,max_lat`).
final class MapBbox {
  /// Creates a box.
  const MapBbox({
    required this.minLon,
    required this.minLat,
    required this.maxLon,
    required this.maxLat,
  });

  /// Smallest longitude.
  final double minLon;

  /// Smallest latitude.
  final double minLat;

  /// Largest longitude.
  final double maxLon;

  /// Largest latitude.
  final double maxLat;

  /// Latitude limit of the API.
  static const double latitudeLimit = 85;

  /// Fraction of the width/height added on each side.
  static const double padding = 0.25;

  /// The padded request box for [viewport], or `null` when the viewport
  /// must not be requested ([MapViewport.tooWide]).
  ///
  /// Each side is padded by [padding] (default 25 %) of the width/height
  /// (less when the padded width would reach 180 degrees), clamped to
  /// -180..180 and -85..85 and rounded outward to 4 decimals.
  static MapBbox? forViewport(
    MapViewport viewport, {
    double padding = MapBbox.padding,
  }) {
    if (viewport.tooWide) {
      return null;
    }
    final width = viewport.width;
    final height = viewport.north - viewport.south;
    var padX = width * padding;
    if (width + 2 * padX >= 179.99) {
      padX = math.max(0, (179.99 - width) / 2);
    }
    final padY = height * padding;
    final minLon = _floor4((viewport.west - padX).clamp(-180.0, 180.0));
    final maxLon = _ceil4((viewport.east + padX).clamp(-180.0, 180.0));
    final minLat = _floor4(
      (viewport.south - padY).clamp(-latitudeLimit, latitudeLimit),
    );
    final maxLat = _ceil4(
      (viewport.north + padY).clamp(-latitudeLimit, latitudeLimit),
    );
    if (!(minLon < maxLon && minLat < maxLat)) {
      return null;
    }
    return MapBbox(
      minLon: minLon,
      minLat: minLat,
      maxLon: maxLon,
      maxLat: maxLat,
    );
  }

  /// The query value: four numbers with at most 4 decimals.
  String get query => [minLon, minLat, maxLon, maxLat].map(_format).join(',');

  /// Whether the box contains the visible part of [viewport].
  bool containsViewport(MapViewport viewport) =>
      minLon <= viewport.west &&
      maxLon >= viewport.east &&
      minLat <= math.max(viewport.south, -latitudeLimit) &&
      maxLat >= math.min(viewport.north, latitudeLimit);

  /// Whether the point lies in the box.
  bool contains(double latitude, double longitude) =>
      latitude >= minLat &&
      latitude <= maxLat &&
      longitude >= minLon &&
      longitude <= maxLon;

  /// Parses a query value; `null` when it breaks the API rules
  /// (422 `invalid_bbox` on the server).
  static MapBbox? tryParse(String value) {
    if (value.length > 200) {
      return null;
    }
    final parts = value.split(',');
    if (parts.length != 4) {
      return null;
    }
    final numbers = parts.map((p) => double.tryParse(p.trim())).toList();
    if (numbers.any((n) => n == null || !n.isFinite)) {
      return null;
    }
    final box = MapBbox(
      minLon: numbers[0]!,
      minLat: numbers[1]!,
      maxLon: numbers[2]!,
      maxLat: numbers[3]!,
    );
    final valid =
        box.minLon < box.maxLon &&
        box.minLat < box.maxLat &&
        box.minLon >= -180 &&
        box.maxLon <= 180 &&
        box.minLat >= -latitudeLimit &&
        box.maxLat <= latitudeLimit &&
        box.maxLon - box.minLon < 180;
    return valid ? box : null;
  }

  static double _floor4(double value) =>
      (value * 10000).floorToDouble() / 10000;

  static double _ceil4(double value) => (value * 10000).ceilToDouble() / 10000;

  static String _format(double value) {
    var text = value.toStringAsFixed(4);
    if (text.contains('.')) {
      text = text.replaceFirst(RegExp(r'0+$'), '');
      if (text.endsWith('.')) {
        text = text.substring(0, text.length - 1);
      }
    }
    return text == '-0' ? '0' : text;
  }
}

/// Heatmap resolution the server uses for a request zoom (API_NOTES.md
/// 12.3): zoom <= 6 -> 4, 7-8 -> 5, >= 9 -> 6.
int heatmapResolutionForZoom(int zoom) => zoom <= 6
    ? 4
    : zoom <= 8
    ? 5
    : 6;

/// Cluster resolution of `/map/observations`: `clamp(zoom - 3, 2, 9)`.
int clusterResolutionForZoom(int zoom) => (zoom - 3).clamp(2, 9);

/// Heatmap intensity `log(1 + count) / log(1 + max_count)` in 0..1
/// (API_NOTES.md 12.5); 0 when [maxCount] is 0.
double heatmapIntensity(int count, int maxCount) {
  if (maxCount <= 0 || count <= 0) {
    return 0;
  }
  return (math.log(1 + count) / math.log(1 + maxCount)).clamp(0.0, 1.0);
}

/// Circumradius in metres of an average H3 cell of [resolution] (equal to
/// its average edge length). The app draws cells as circles of this radius
/// around the API's cell centre: no H3 library on the device.
double cellRadiusMeters(int resolution) => switch (resolution) {
  <= 0 => 1281256,
  1 => 483057,
  2 => 182513,
  3 => 68979,
  4 => 26072,
  5 => 9854,
  6 => 3725,
  7 => 1406,
  8 => 531,
  9 => 201,
  10 => 76,
  _ => 29,
};

/// Metres per screen pixel at [latitude] and [zoom] (Web Mercator, 256 px
/// tiles).
double metersPerPixel(double latitude, double zoom) =>
    156543.03392 * math.cos(latitude * math.pi / 180) / math.pow(2, zoom);
