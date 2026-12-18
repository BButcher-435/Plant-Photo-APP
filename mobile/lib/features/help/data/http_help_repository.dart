/// [HelpRepository] over HTTP.
library;

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/features/help/data/help_operations.dart';
import 'package:circuif/features/help/domain/help_models.dart';
import 'package:circuif/features/help/domain/help_repository.dart';

/// [HelpRepository] on the [ApiClient]; always asks for Turkish texts.
final class HttpHelpRepository implements HelpRepository {
  /// Creates the repository.
  HttpHelpRepository(this._api);

  final ApiClient _api;

  static const Map<String, Object?> _turkish = {'lang': 'tr'};

  @override
  Future<HelpGuideOut> guide() async => HelpGuideOut.fromJson(
    await _api.getJson(HelpOperations.guide, query: _turkish),
  );

  @override
  Future<VerificationRulesOut> verificationRules() async =>
      VerificationRulesOut.fromJson(
        await _api.getJson(HelpOperations.verificationRules, query: _turkish),
      );
}
