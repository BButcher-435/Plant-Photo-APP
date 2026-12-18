/// Debug-only HTTP logging that never reveals content.
library;

import 'package:circuif/core/api/api_operation.dart';
import 'package:circuif/core/logging/app_logger.dart';
import 'package:dio/dio.dart';

/// Logs exactly: method, the operation's path template (not the concrete
/// path), status code, duration and `X-Request-ID`. Never query strings,
/// headers or bodies. `ApiClient` installs it only in debug builds.
final class SafeLogInterceptor extends Interceptor {
  /// Creates the interceptor; [log] defaults to [AppLogger.info].
  SafeLogInterceptor({void Function(String line)? log})
    : _log = log ?? AppLogger.info;

  /// Key of the `RequestOptions.extra` entry holding the [ApiOperation].
  static const String operationKey = 'circuif.op';

  static const String _startKey = 'circuif.start';

  final void Function(String line) _log;

  @override
  void onRequest(RequestOptions options, RequestInterceptorHandler handler) {
    options.extra[_startKey] = DateTime.now().microsecondsSinceEpoch;
    handler.next(options);
  }

  @override
  void onResponse(
    Response<dynamic> response,
    ResponseInterceptorHandler handler,
  ) {
    _write(response.requestOptions, response.statusCode?.toString() ?? '-');
    handler.next(response);
  }

  @override
  void onError(DioException err, ErrorInterceptorHandler handler) {
    _write(
      err.requestOptions,
      err.response?.statusCode?.toString() ?? err.type.name,
    );
    handler.next(err);
  }

  void _write(RequestOptions options, String outcome) {
    final op = options.extra[operationKey];
    final template = op is ApiOperation ? op.pathTemplate : '(external)';
    final start = options.extra[_startKey];
    final ms = start is int
        ? ((DateTime.now().microsecondsSinceEpoch - start) / 1000).round()
        : -1;
    final requestId = options.headers['X-Request-ID'] ?? '-';
    _log('${options.method} $template -> $outcome ${ms}ms rid=$requestId');
  }
}
