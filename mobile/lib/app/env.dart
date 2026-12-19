/// Compile-time configuration. The only place that reads `--dart-define`s.
library;

import 'dart:io';

import 'package:flutter/foundation.dart';

/// Why the configuration cannot start the app.
enum EnvProblem {
  /// Fake mode is off and `CIRCUIF_API_BASE_URL` is empty.
  missingBaseUrl,

  /// The base URL is not `scheme://host[:port]` without path, query or
  /// trailing slash.
  malformedBaseUrl,

  /// A release build was given an `http` base URL.
  insecureBaseUrl,
}

/// Values of the `--dart-define`s (TASK.md section 5).
abstract final class Env {
  /// `CIRCUIF_FAKE_API`: every repository is the in-memory fake.
  static const bool useFakeApi = bool.fromEnvironment('CIRCUIF_FAKE_API');

  /// `CIRCUIF_API_BASE_URL`: scheme, host and port of the API. The client
  /// appends `/api/v1`.
  static const String apiBaseUrl = String.fromEnvironment(
    'CIRCUIF_API_BASE_URL',
    defaultValue: 'http://10.0.2.2:8000',
  );

  /// `MAP_TILE_URL`: raster tile template (never with an API key).
  static const String mapTileUrl = String.fromEnvironment(
    'MAP_TILE_URL',
    defaultValue: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
  );

  /// `MAP_TILE_ATTRIBUTION`: attribution text; empty means the ARB default
  /// for OpenStreetMap.
  static const String mapTileAttribution = String.fromEnvironment(
    'MAP_TILE_ATTRIBUTION',
  );

  /// `MAP_TILE_ATTRIBUTION_URL`: opened when the attribution is tapped.
  static const String mapTileAttributionUrl = String.fromEnvironment(
    'MAP_TILE_ATTRIBUTION_URL',
    defaultValue: 'https://www.openstreetmap.org/copyright',
  );

  /// The API root used by `ApiClient`: [apiBaseUrl] plus `/api/v1`.
  static String get apiRoot => '$apiBaseUrl/api/v1';

  /// Whether the camera and the gallery are the device's own. Always outside
  /// fake mode; in fake mode only on a phone or tablet (Android, iOS), so a
  /// demo on a real device takes real photos while every other piece of data
  /// stays in the fake world. Desktop builds and host tests keep the bundled
  /// fixture photos.
  static bool get useDeviceMedia => deviceMediaFor(
    useFakeApi: useFakeApi,
    mobilePlatform: !kIsWeb && (Platform.isAndroid || Platform.isIOS),
  );

  /// The rule behind [useDeviceMedia].
  static bool deviceMediaFor({
    required bool useFakeApi,
    required bool mobilePlatform,
  }) => !useFakeApi || mobilePlatform;

  /// Checks the configuration; `null` means it can start.
  static EnvProblem? validate() => validateValues(
    useFakeApi: useFakeApi,
    baseUrl: apiBaseUrl,
    releaseBuild: kReleaseMode,
  );

  /// Pure validation of the given values (tested directly).
  static EnvProblem? validateValues({
    required bool useFakeApi,
    required String baseUrl,
    required bool releaseBuild,
  }) {
    if (useFakeApi) {
      return null;
    }
    final trimmed = baseUrl.trim();
    if (trimmed.isEmpty) {
      return EnvProblem.missingBaseUrl;
    }
    final uri = Uri.tryParse(trimmed);
    if (uri == null ||
        trimmed != baseUrl ||
        !(uri.scheme == 'http' || uri.scheme == 'https') ||
        uri.host.isEmpty ||
        uri.path.isNotEmpty ||
        uri.hasQuery ||
        uri.hasFragment ||
        uri.userInfo.isNotEmpty) {
      return EnvProblem.malformedBaseUrl;
    }
    if (releaseBuild && uri.scheme != 'https') {
      return EnvProblem.insecureBaseUrl;
    }
    return null;
  }
}
