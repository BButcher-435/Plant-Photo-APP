/// API operations used by core services.
library;

import 'package:circuif/core/api/api_operation.dart';

/// Operations of `lib/core/`.
abstract final class CoreOperations {
  /// `POST /media/uploads`: upload intent (presigned form).
  static const ApiOperation mediaUpload = ApiOperation(
    'media.upload',
    'POST',
    '/media/uploads',
  );
}
