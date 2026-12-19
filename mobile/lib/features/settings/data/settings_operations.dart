/// API operations of the settings feature.
library;

import 'package:circuif/core/api/api_operation.dart';

/// `/settings/...` operations.
abstract final class SettingsOperations {
  /// `GET /settings`.
  static const ApiOperation get = ApiOperation(
    'settings.get',
    'GET',
    '/settings',
  );

  /// `PATCH /settings`.
  static const ApiOperation update = ApiOperation(
    'settings.update',
    'PATCH',
    '/settings',
  );

  /// `POST /settings/location-precision/apply`.
  static const ApiOperation applyLocationPrecision = ApiOperation(
    'settings.applyLocationPrecision',
    'POST',
    '/settings/location-precision/apply',
  );

  /// `GET /settings/notifications`.
  static const ApiOperation notifications = ApiOperation(
    'settings.notifications',
    'GET',
    '/settings/notifications',
  );

  /// `PATCH /settings/notifications`.
  static const ApiOperation updateNotifications = ApiOperation(
    'settings.updateNotifications',
    'PATCH',
    '/settings/notifications',
  );
}
