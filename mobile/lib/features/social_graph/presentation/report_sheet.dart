/// Reusable report sheet (`POST /reports`) for users, posts, comments,
/// observations and messages.
library;

import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:circuif/features/social_graph/presentation/social_labels.dart';
import 'package:circuif/features/social_graph/presentation/social_state.dart';
import 'package:circuif/features/social_graph/social_graph_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// What is reported.
final class ReportTarget {
  /// Creates a target.
  const ReportTarget(this.type, this.id);

  /// A user.
  const ReportTarget.user(this.id) : type = ReportTargetType.user;

  /// A post.
  const ReportTarget.post(this.id) : type = ReportTargetType.post;

  /// A comment.
  const ReportTarget.comment(this.id) : type = ReportTargetType.comment;

  /// An observation.
  const ReportTarget.observation(this.id) : type = ReportTargetType.observation;

  /// A direct message.
  const ReportTarget.message(this.id) : type = ReportTargetType.message;

  /// `target_type`.
  final ReportTargetType type;

  /// `target_id`.
  final String id;
}

/// Opens the report sheet for [target]: reason (required), optional
/// details (at most 2000 characters), then `POST /reports`. Returns true
/// when the report was sent ("Şikayetin alındı" is shown).
///
/// Keys: `report.sheet`, `report.reason.<wire>`, `report.details`,
/// `report.submit`, `report.error`.
Future<bool> showReportSheet(BuildContext context, ReportTarget target) async {
  final sent = await showCircuifBottomSheet<bool>(
    context,
    builder: (context) => _ReportSheet(target: target),
  );
  if ((sent ?? false) && context.mounted) {
    showAppSnackBar(context, AppLocalizations.of(context).socialReportSent);
  }
  return sent ?? false;
}

class _ReportSheet extends ConsumerStatefulWidget {
  const _ReportSheet({required this.target});

  final ReportTarget target;

  @override
  ConsumerState<_ReportSheet> createState() => _ReportSheetState();
}

class _ReportSheetState extends ConsumerState<_ReportSheet> {
  final TextEditingController _details = TextEditingController();
  ReportReason? _reason;
  bool _sending = false;
  String? _error;

  @override
  void dispose() {
    _details.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final reason = _reason;
    if (reason == null || _sending) {
      return;
    }
    final l10n = AppLocalizations.of(context);
    setState(() {
      _sending = true;
      _error = null;
    });
    try {
      await ref
          .read(socialGraphRepositoryProvider)
          .report(
            ReportCreate(
              targetType: widget.target.type,
              targetId: widget.target.id,
              reason: reason,
              details: _details.text.trim().isEmpty
                  ? null
                  : _details.text.trim(),
            ),
          );
      ref.invalidate(myReportsPagerProvider);
      if (mounted) {
        Navigator.of(context).pop(true);
      }
    } on Object catch (error) {
      if (mounted) {
        setState(() {
          _sending = false;
          _error = problemMessage(l10n, error);
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    return SafeArea(
      key: const ValueKey('report.sheet'),
      child: Padding(
        padding: EdgeInsets.only(
          left: CircuifSpacing.lg,
          right: CircuifSpacing.lg,
          top: CircuifSpacing.lg,
          bottom: MediaQuery.viewInsetsOf(context).bottom + CircuifSpacing.lg,
        ),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(l10n.socialReportTitle, style: theme.textTheme.titleLarge),
              const SizedBox(height: CircuifSpacing.sm),
              Text(l10n.socialReportReason, style: theme.textTheme.bodyMedium),
              const SizedBox(height: CircuifSpacing.sm),
              RadioGroup<ReportReason>(
                groupValue: _reason,
                onChanged: (value) => setState(() => _reason = value),
                child: Column(
                  children: [
                    for (final reason in ReportReason.selectable)
                      RadioListTile<ReportReason>(
                        key: ValueKey('report.reason.${reason.wire}'),
                        value: reason,
                        contentPadding: EdgeInsets.zero,
                        title: Text(reportReasonLabel(l10n, reason)),
                      ),
                  ],
                ),
              ),
              const SizedBox(height: CircuifSpacing.sm),
              TextField(
                key: const ValueKey('report.details'),
                controller: _details,
                maxLength: ReportCreate.maxDetails,
                minLines: 2,
                maxLines: 5,
                decoration: InputDecoration(
                  labelText: l10n.socialReportDetails,
                ),
              ),
              if (_error != null) ...[
                const SizedBox(height: CircuifSpacing.sm),
                Text(
                  _error!,
                  key: const ValueKey('report.error'),
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.error,
                  ),
                ),
              ],
              const SizedBox(height: CircuifSpacing.md),
              PrimaryButton(
                key: const ValueKey('report.submit'),
                label: l10n.socialReportSubmit,
                isLoading: _sending,
                expand: true,
                onPressed: _reason == null ? null : _submit,
              ),
            ],
          ),
        ),
      ),
    );
  }
}
