import 'package:circuif/features/moderation/domain/moderation_models.dart';
import 'package:circuif/features/moderation/presentation/moderation_queue_screen.dart';
import 'package:circuif/l10n/generated/app_localizations_tr.dart';
import 'package:flutter_test/flutter_test.dart';

import 'moderation_fixtures.dart';

void main() {
  final l10n = AppLocalizationsTr();

  test('every server moderation rule has a Turkish name', () {
    expect(moderationRuleLabel(l10n, 'blocked_terms'), 'Yasaklı ifade');
    expect(moderationRuleLabel(l10n, 'reserved_names'), 'Ayrılmış ad');
    expect(moderationRuleLabel(l10n, 'link_limit'), 'Bağlantı sınırı');
    expect(
      moderationRuleLabel(l10n, 'coordinate_disclosure'),
      'Koordinat paylaşımı',
    );
    expect(moderationRuleLabel(l10n, 'image_labels'), 'Görsel denetimi');
    expect(
      moderationRuleLabel(l10n, 'moderation_unavailable'),
      'Denetim hizmetine ulaşılamadı',
    );
  });

  test('an unknown or missing rule never shows its raw code', () {
    expect(moderationRuleLabel(l10n, 'future_rule'), 'Diğer kural');
    expect(moderationRuleLabel(l10n, null), 'Diğer kural');
  });

  test('a system report names its rule in Turkish', () {
    final report = AdminReportOut.fromJson(adminReportJson(source: 'system'));
    expect(
      reportOriginText(l10n, report),
      'Otomatik denetim kuralı: Bağlantı sınırı',
    );
  });
}
