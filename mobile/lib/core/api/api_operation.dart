/// The registry type for API operations.
library;

/// Whether an operation sends the bearer token.
enum AuthMode {
  /// The operation declares `security` in openapi: always send the token
  /// (through `AccessTokenGate.authorized`).
  required,

  /// Public operation: never send a token.
  none,
}

/// One API operation: the only way the app addresses an endpoint.
///
/// Declare each as a `const` in a feature's `data/<feature>_operations.dart`
/// (core ones in `lib/core/api/core_operations.dart`), always written as
/// `ApiOperation('<id>', '<METHOD>', '<path template>')` on one call so the
/// contract test (`test/contract/api_operations_test.dart`) can find it and
/// check method and path against `openapi_phase4.json`.
///
/// [pathTemplate] is relative to `/api/v1` and uses the openapi parameter
/// names, e.g. `/observations/{observation_id}`.
final class ApiOperation {
  /// Creates an operation.
  const ApiOperation(
    this.id,
    this.method,
    this.pathTemplate, {
    this.auth = AuthMode.required,
  });

  /// App-level id, e.g. `auth.login`. Used by logs and fake error injection.
  final String id;

  /// HTTP method in upper case.
  final String method;

  /// Path below `/api/v1` with `{param}` placeholders.
  final String pathTemplate;

  /// Whether the bearer token is sent.
  final AuthMode auth;

  /// Whether a transient failure may be retried automatically (safe
  /// methods; other calls opt in per request).
  bool get isIdempotentMethod =>
      method == 'GET' || method == 'PUT' || method == 'DELETE';

  /// The concrete path for [params]; every placeholder must be given.
  /// Values are percent-encoded.
  String resolve([Map<String, String> params = const {}]) {
    final path = pathTemplate.replaceAllMapped(RegExp(r'\{([a-z_]+)\}'), (m) {
      final value = params[m.group(1)];
      if (value == null || value.isEmpty) {
        throw ArgumentError('Missing path parameter ${m.group(1)} for $id');
      }
      return Uri.encodeComponent(value);
    });
    return path;
  }

  @override
  String toString() => '$method $pathTemplate';
}
