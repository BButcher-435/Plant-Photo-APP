/// Repository of the static help content.
library;

import 'package:circuif/features/help/domain/help_models.dart';

/// Help content (API_NOTES_PHASE4.md 8): static, cacheable for the session.
abstract interface class HelpRepository {
  /// `GET /help/guide?lang=tr`.
  Future<HelpGuideOut> guide();

  /// `GET /help/verification-rules?lang=tr`.
  Future<VerificationRulesOut> verificationRules();
}
