/// "Şikayetlerim": the caller's reports and their status.
library;

import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:circuif/features/social_graph/presentation/social_labels.dart';
import 'package:circuif/features/social_graph/presentation/social_state.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// `GET /me/reports`: target type, reason, status and dates.
///
/// Keys: `reports.item.<id>`, `reports.status.<id>`, `reports.empty`.
class MyReportsScreen extends ConsumerWidget {
  /// Creates the screen.
  const MyReportsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final colors = CircuifColors.of(context);
    return Scaffold(
      key: const ValueKey('reports.screen'),
      appBar: AppBar(title: Text(l10n.socialReportsTitle)),
      body: PagedListView<MyReportOut>(
        provider: myReportsPagerProvider,
        keyPrefix: 'reports',
        errorMessage: (context, error) => problemMessage(l10n, error),
        padding: const EdgeInsets.all(CircuifSpacing.lg),
        empty: EmptyView(
          key: const ValueKey('reports.empty'),
          icon: Icons.flag_outlined,
          message: l10n.socialReportsEmpty,
        ),
        itemBuilder: (context, report) {
          final handled = report.handledAt;
          return CircuifCard(
            key: ValueKey('reports.item.${report.id}'),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        reportTargetLabel(l10n, report.targetType),
                        style: theme.textTheme.titleSmall,
                      ),
                    ),
                    InfoChip(
                      key: ValueKey('reports.status.${report.id}'),
                      label: reportStatusLabel(l10n, report.status),
                      foreground: switch (report.status) {
                        ReportStatus.actioned => colors.statusVerified,
                        ReportStatus.open ||
                        ReportStatus.reviewing => colors.statusPending,
                        _ => null,
                      },
                    ),
                  ],
                ),
                const SizedBox(height: CircuifSpacing.xs),
                Text(reportReasonLabel(l10n, report.reason)),
                const SizedBox(height: CircuifSpacing.xs),
                Text(
                  [
                    l10n.socialReportCreated(
                      formatAbsoluteDate(report.createdAt),
                    ),
                    if (handled != null)
                      l10n.socialReportHandled(formatAbsoluteDate(handled)),
                  ].join(' · '),
                  style: theme.textTheme.bodySmall,
                ),
              ],
            ),
          );
        },
      ),
    );
  }
}
