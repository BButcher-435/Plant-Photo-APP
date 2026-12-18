/// API operations of the journal and badges.
library;

import 'package:circuif/core/api/api_operation.dart';

/// `/journal`, `/badges` and their `/users/{user_id}/...` variants.
abstract final class ProfileOperations {
  /// `GET /journal`.
  static const ApiOperation myJournal = ApiOperation(
    'profile.myJournal',
    'GET',
    '/journal',
  );

  /// `GET /journal/summary`.
  static const ApiOperation mySummary = ApiOperation(
    'profile.mySummary',
    'GET',
    '/journal/summary',
  );

  /// `GET /users/{user_id}/journal`.
  static const ApiOperation userJournal = ApiOperation(
    'profile.userJournal',
    'GET',
    '/users/{user_id}/journal',
  );

  /// `GET /users/{user_id}/journal/summary`.
  static const ApiOperation userSummary = ApiOperation(
    'profile.userSummary',
    'GET',
    '/users/{user_id}/journal/summary',
  );

  /// `GET /badges/mine`.
  static const ApiOperation myBadges = ApiOperation(
    'profile.myBadges',
    'GET',
    '/badges/mine',
  );

  /// `GET /users/{user_id}/badges`.
  static const ApiOperation userBadges = ApiOperation(
    'profile.userBadges',
    'GET',
    '/users/{user_id}/badges',
  );

  /// `GET /badges`.
  static const ApiOperation catalogue = ApiOperation(
    'profile.catalogue',
    'GET',
    '/badges',
    auth: AuthMode.none,
  );
}
