import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/l10n/enum_labels.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  late AppLocalizations l10n;

  setUpAll(() async {
    l10n = await AppLocalizations.delegate.load(const Locale('tr'));
  });

  test('section 0.7 messages by code and condition', () {
    expect(
      problemMessage(l10n, const NetworkException()),
      l10n.coreErrorNetwork,
    );
    expect(
      problemMessage(l10n, const ApiTimeoutException()),
      'Sunucu yanıt vermedi. Lütfen tekrar dene.',
    );
    expect(
      problemMessage(
        l10n,
        const ProblemException(
          status: 429,
          code: 'rate_limited',
          retryAfter: Duration(seconds: 12),
        ),
      ),
      'Çok fazla istek gönderildi. 12 saniye sonra tekrar dene.',
    );
    // Daily limits (support tickets) answer Retry-After of many hours.
    expect(
      problemMessage(
        l10n,
        const ProblemException(
          status: 429,
          code: 'rate_limited',
          retryAfter: Duration(seconds: 84893),
        ),
      ),
      'Çok fazla istek gönderildi. 24 saat sonra tekrar dene.',
    );
    expect(
      rateLimitedMessage(l10n, 119),
      'Çok fazla istek gönderildi. 119 saniye sonra tekrar dene.',
    );
    expect(
      rateLimitedMessage(l10n, 121),
      'Çok fazla istek gönderildi. 3 dakika sonra tekrar dene.',
    );
    expect(
      rateLimitedMessage(l10n, 7199),
      'Çok fazla istek gönderildi. 120 dakika sonra tekrar dene.',
    );
    expect(
      rateLimitedMessage(l10n, 7200),
      'Çok fazla istek gönderildi. 2 saat sonra tekrar dene.',
    );
    expect(
      problemMessage(
        l10n,
        const ProblemException(status: 404, code: 'contest_not_found'),
      ),
      l10n.coreErrorNotFound,
    );
    expect(
      problemMessage(l10n, const ProblemException(status: 502, code: 'x')),
      l10n.coreErrorServer,
    );
    expect(
      problemMessage(l10n, const ProblemException(status: 418, code: 'teapot')),
      'İşlem tamamlanamadı.',
    );
    expect(
      problemMessage(l10n, const SessionExpiredException(security: true)),
      l10n.coreSessionEndedSecurity,
    );
    expect(
      problemMessage(
        l10n,
        const AccountFrozenException(
          ProblemException(status: 403, code: 'account_frozen'),
        ),
      ),
      l10n.coreErrorAccountFrozen,
    );
  });

  test('weak password issues each get a message', () {
    final text = problemMessage(
      l10n,
      const ProblemException(
        status: 422,
        code: 'weak_password',
        weakPasswordIssues: ['too_short', 'brand_new_issue', 'too_common'],
      ),
    );
    expect(text.split('\n'), [
      l10n.coreWeakPasswordTooShort,
      l10n.coreWeakPasswordTooCommon,
    ]);
  });

  test('retryable classes', () {
    expect(isRetryable(const NetworkException()), isTrue);
    expect(isRetryable(const ProblemException(status: 503, code: 'x')), isTrue);
    expect(
      isRetryable(
        const ProblemException(status: 403, code: 'permission_denied'),
      ),
      isFalse,
    );
  });

  test('enum labels', () {
    expect(
      observationStatusLabel(l10n, ObservationStatus.expertReview),
      'Uzman incelemesinde',
    );
    expect(
      rejectionReasonLabel(l10n, RejectionReason.lowQuality),
      'Düşük fotoğraf kalitesi',
    );
    expect(
      contentVisibilityLabel(l10n, ContentVisibility.private),
      'Yalnızca ben',
    );
    expect(
      locationVisibilityLabel(l10n, LocationVisibility.unknown),
      'Bilinmiyor',
    );
    expect(
      locationSourceLabel(l10n, LocationSource.manual),
      'Haritadan seçildi',
    );
    expect(
      verificationMethodLabel(l10n, VerificationMethod.expert),
      'Uzman onayı',
    );
  });
}
