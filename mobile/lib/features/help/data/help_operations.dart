/// API operations of the help feature.
library;

import 'package:circuif/core/api/api_operation.dart';

/// Operations of `/help/...`.
abstract final class HelpOperations {
  /// `GET /help/guide`.
  static const guide = ApiOperation('help.guide', 'GET', '/help/guide');

  /// `GET /help/verification-rules`.
  static const verificationRules = ApiOperation(
    'help.verificationRules',
    'GET',
    '/help/verification-rules',
  );
}
