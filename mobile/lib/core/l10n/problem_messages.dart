/// Turkish messages for API errors (SCREENS.md 0.7).
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/media/camera_capture.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';

/// The Turkish message for [error] (an [ApiException] or any other error).
///
/// Screens with their own error tables check the codes they handle first
/// and fall back to this function. The decision uses `code`, never the
/// developer `detail`. [rateLimitSecondsLeft] replaces the `Retry-After`
/// value when the caller shows a live countdown.
String problemMessage(
  AppLocalizations l10n,
  Object error, {
  int? rateLimitSecondsLeft,
}) {
  switch (error) {
    case NetworkException():
      return l10n.coreErrorNetwork;
    case ApiTimeoutException():
      return l10n.coreErrorTimeout;
    case RequestCancelledException():
      return l10n.coreErrorCancelled;
    case StorageUploadException():
      return l10n.coreErrorUploadFailed;
    case SessionExpiredException(:final security):
      return security ? l10n.coreSessionEndedSecurity : l10n.coreSessionEnded;
    case UnexpectedResponseException():
      return l10n.coreErrorGeneric;
    case AccountFrozenException():
      return l10n.coreErrorAccountFrozen;
    case AccountBannedException():
      return l10n.coreErrorAccountBanned;
    case ProblemException():
      return _problem(l10n, error, rateLimitSecondsLeft);
    case CameraUnavailableException(:final permissionDenied):
      return permissionDenied
          ? l10n.coreErrorCameraPermission
          : l10n.coreErrorCameraUnavailable;
    default:
      return l10n.coreErrorGeneric;
  }
}

/// The 429 message for a wait of [seconds]: seconds up to 2 minutes,
/// rounded-up minutes up to 2 hours, then rounded-up hours (daily limits
/// such as support tickets answer `Retry-After` of many hours).
String rateLimitedMessage(AppLocalizations l10n, int seconds) {
  if (seconds < 120) {
    return l10n.coreErrorRateLimited(seconds);
  }
  if (seconds < 7200) {
    return l10n.coreErrorRateLimitedMinutes((seconds / 60).ceil());
  }
  return l10n.coreErrorRateLimitedHours((seconds / 3600).ceil());
}

String _problem(AppLocalizations l10n, ProblemException e, int? secondsLeft) {
  switch (e.code) {
    case 'rate_limited':
      return rateLimitedMessage(
        l10n,
        secondsLeft ?? e.retryAfter?.inSeconds ?? 30,
      );
    case 'permission_denied' || 'forbidden':
      return l10n.coreErrorForbidden;
    case 'request_validation_failed' || 'empty_update':
      return l10n.coreErrorInvalidInput;
    case 'invalid_credentials':
      return l10n.coreErrorInvalidCredentials;
    case 'account_frozen':
      return l10n.coreErrorAccountFrozen;
    case 'account_banned':
      return l10n.coreErrorAccountBanned;
    case 'email_taken':
      return l10n.coreErrorEmailTaken;
    case 'username_taken':
      return l10n.coreErrorUsernameTaken;
    case 'invalid_email':
      return l10n.coreErrorInvalidEmail;
    case 'weak_password':
      final issues = weakPasswordMessages(l10n, e.weakPasswordIssues);
      return issues.isEmpty ? l10n.coreErrorWeakPassword : issues.join('\n');
    case 'invalid_password':
      return l10n.coreErrorInvalidPassword;
    case 'content_rejected':
      return l10n.coreErrorContentRejected;
    case 'invalid_cursor' || 'feed_expired':
      return l10n.coreErrorStaleList;
    case 'invalid_search_query':
      return l10n.coreErrorInvalidSearchQuery;
    case 'upload_too_large' || 'payload_too_large':
      return l10n.coreErrorUploadTooLarge;
    case 'unsupported_content_type' ||
        'invalid_image' ||
        'unsupported_media_type':
      return l10n.coreErrorUnsupportedImage;
    case 'upload_missing' || 'upload_invalid' || 'upload_changed':
      return l10n.coreErrorUploadFailed;
    case 'media_already_used':
      return l10n.coreErrorMediaAlreadyUsed;
    case 'invalid_observed_at':
      return l10n.coreErrorInvalidObservedAt;
    case 'observation_not_found':
      return l10n.coreErrorObservationNotFound;
    case 'species_not_found':
      return l10n.coreErrorSpeciesNotFound;
    case 'user_not_found':
      return l10n.coreErrorUserNotFound;
    case 'unknown_species' || 'species_category_mismatch':
      return l10n.coreErrorUnknownSpecies;
    case 'authentication_required' ||
        'invalid_token' ||
        'token_revoked' ||
        'invalid_refresh_token':
      return l10n.coreSessionEnded;
    case 'refresh_token_reused':
      return l10n.coreSessionEndedSecurity;
    case 'internal_error' || 'service_unavailable' || 'moderation_unavailable':
      return l10n.coreErrorServer;
    case 'not_found':
      return l10n.coreErrorNotFound;
  }
  if (e.code.endsWith('_not_found') || e.status == 404) {
    return l10n.coreErrorNotFound;
  }
  if (e.status >= 500) {
    return l10n.coreErrorServer;
  }
  return l10n.coreErrorGeneric;
}

/// One message per `weak_password` issue, in the given order; unknown
/// issues are skipped.
List<String> weakPasswordMessages(AppLocalizations l10n, List<String> issues) =>
    [
      for (final issue in issues)
        ?switch (issue) {
          'too_short' => l10n.coreWeakPasswordTooShort,
          'too_long' => l10n.coreWeakPasswordTooLong,
          'too_common' => l10n.coreWeakPasswordTooCommon,
          'repetitive' => l10n.coreWeakPasswordRepetitive,
          'sequential' => l10n.coreWeakPasswordSequential,
          'contains_email' => l10n.coreWeakPasswordContainsEmail,
          _ => null,
        },
    ];

/// Whether a "Tekrar dene" button makes sense for [error] (SCREENS.md 0.7).
bool isRetryable(Object error) => switch (error) {
  NetworkException() ||
  ApiTimeoutException() ||
  StorageUploadException() ||
  UnexpectedResponseException() => true,
  ProblemException(:final status, :final code) =>
    status >= 500 ||
        status == 429 ||
        code == 'invalid_cursor' ||
        code == 'feed_expired' ||
        !const {
          400,
          401,
          403,
          404,
          405,
          409,
          410,
          413,
          415,
          422,
        }.contains(status),
  _ => false,
};
