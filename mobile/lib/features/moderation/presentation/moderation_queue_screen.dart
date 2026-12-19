/// Moderator report queue (role `moderator` only).
library;

import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/moderation/domain/moderation_models.dart';
import 'package:circuif/features/moderation/moderation_providers.dart';
import 'package:circuif/features/moderation/presentation/moderation_labels.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:circuif/features/social_graph/presentation/social_labels.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// The report list for a filter.
final moderationQueueProvider = NotifierProvider.autoDispose
    .family<
      CursorPager<AdminReportOut>,
      PagedState<AdminReportOut>,
      ReportQueueFilter
    >(
      (filter) => CursorPager<AdminReportOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(moderationRepositoryProvider);
          return (cursor) => repo.reports(filter: filter, cursor: cursor);
        },
        idOf: (report) => report.id,
        // A 403 on a refresh or a later page drops the loaded reports too:
        // a caller who lost the role keeps no reporter names or details.
        isUnavailable: isModerationPermissionLost,
      ),
    );

/// Leaves the moderator panel after 403 `permission_denied` (the role
/// changed): back to the profile and a fresh `GET /auth/me`.
void leaveModerationPanel(BuildContext context, WidgetRef ref) {
  // Best effort: when the refresh fails the session keeps the current user
  // and the next sign-in or app start loads the role again; the panel is
  // left either way, so nothing waits for the result.
  ref.read(sessionControllerProvider.notifier).refreshUser().ignore();
  context.go(AppRoutes.profile);
}

/// Whether [error] is the 403 of a caller who is no longer a moderator.
bool isModerationPermissionLost(Object? error) =>
    error is ProblemException && error.code == 'permission_denied';

/// The moderator's report queue: status chips (open queue by priority,
/// actioned and dismissed history newest first) and target type, reason and
/// source filters.
class ModerationQueueScreen extends ConsumerStatefulWidget {
  /// Creates the screen.
  const ModerationQueueScreen({super.key});

  @override
  ConsumerState<ModerationQueueScreen> createState() =>
      _ModerationQueueScreenState();
}

class _ModerationQueueScreenState extends ConsumerState<ModerationQueueScreen> {
  ReportQueueFilter _filter = const ReportQueueFilter();

  void _setFilter({
    ReportStatus? status,
    ReportTargetType? targetType,
    ReportReason? reason,
    ReportSource? source,
  }) => setState(
    () => _filter = ReportQueueFilter(
      status: status,
      targetType: targetType,
      reason: reason,
      source: source,
    ),
  );

  Future<void> _open(AdminReportOut report) async {
    final provider = moderationQueueProvider(_filter);
    await context.push<void>(AppRoutes.moderationReport(report.id));
    if (!mounted) {
      return;
    }
    // A decision closes every open report of the target and a direct
    // action changes counts: reload the list the moderator returns to.
    unawaited(ref.read(provider.notifier).refresh());
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final provider = moderationQueueProvider(_filter);
    ref.listen(provider, (previous, next) {
      if (isModerationPermissionLost(
        next.firstError ?? next.moreError ?? next.refreshError,
      )) {
        leaveModerationPanel(context, ref);
      }
    });
    final now = ref.watch(clockProvider).now();
    final handled = _filter.status != null;
    final f = _filter;

    final header = Padding(
      padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.lg),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: CircuifSpacing.sm,
            runSpacing: CircuifSpacing.xs,
            children: [
              for (final status in moderationQueueStatuses)
                SelectChip(
                  key: ValueKey('moderation.status.${status.wire}'),
                  label: moderationStatusChipLabel(l10n, status),
                  selected: status == ReportStatus.open
                      ? f.status == null
                      : f.status == status,
                  onSelected: (_) => _setFilter(
                    status: status == ReportStatus.open ? null : status,
                    targetType: f.targetType,
                    reason: f.reason,
                    source: f.source,
                  ),
                ),
            ],
          ),
          const SizedBox(height: CircuifSpacing.sm),
          Wrap(
            spacing: CircuifSpacing.md,
            runSpacing: CircuifSpacing.xs,
            children: [
              _FilterMenu<ReportTargetType>(
                keyBase: 'moderation.filter.type',
                label: l10n.moderationFilterType,
                value: f.targetType,
                values: const [
                  ReportTargetType.user,
                  ReportTargetType.post,
                  ReportTargetType.comment,
                  ReportTargetType.observation,
                  ReportTargetType.message,
                ],
                labelOf: (v) => reportTargetLabel(l10n, v),
                wireOf: (v) => v.wire,
                onChanged: (v) => _setFilter(
                  status: f.status,
                  targetType: v,
                  reason: f.reason,
                  source: f.source,
                ),
              ),
              _FilterMenu<ReportReason>(
                keyBase: 'moderation.filter.reason',
                label: l10n.moderationFilterReason,
                value: f.reason,
                values: ReportReason.selectable,
                labelOf: (v) => reportReasonLabel(l10n, v),
                wireOf: (v) => v.wire,
                onChanged: (v) => _setFilter(
                  status: f.status,
                  targetType: f.targetType,
                  reason: v,
                  source: f.source,
                ),
              ),
              _FilterMenu<ReportSource>(
                keyBase: 'moderation.filter.source',
                label: l10n.moderationFilterSource,
                value: f.source,
                values: ReportSource.selectable,
                labelOf: (v) => reportSourceLabel(l10n, v),
                wireOf: (v) => v.wire,
                onChanged: (v) => _setFilter(
                  status: f.status,
                  targetType: f.targetType,
                  reason: f.reason,
                  source: v,
                ),
              ),
            ],
          ),
        ],
      ),
    );

    final listKey = [
      f.status?.wire,
      f.targetType?.wire,
      f.reason?.wire,
      f.source?.wire,
    ].join('|');
    return Scaffold(
      appBar: AppBar(title: Text(l10n.moderationTitle)),
      body: PagedListView<AdminReportOut>(
        key: ValueKey('moderation.list.$listKey'),
        provider: provider,
        keyPrefix: 'moderation',
        header: header,
        empty: EmptyView(
          key: const ValueKey('moderation.empty'),
          icon: Icons.verified_user_outlined,
          title: handled
              ? l10n.moderationEmptyHandled
              : l10n.moderationEmptyOpen,
        ),
        errorMessage: (context, error) => problemMessage(l10n, error),
        itemBuilder: (context, item) => Padding(
          padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.lg),
          child: ModerationReportRow(
            report: item,
            now: now,
            onTap: () => _open(item),
          ),
        ),
      ),
    );
  }
}

/// A menu choice; `value == null` is "Tümü" (a `null` menu value would
/// count as a dismissed menu).
final class _Choice<T extends Object> {
  const _Choice(this.value);

  final T? value;
}

/// A compact filter: the current choice and a menu with "Tümü" first.
class _FilterMenu<T extends Object> extends StatelessWidget {
  const _FilterMenu({
    required this.keyBase,
    required this.label,
    required this.value,
    required this.values,
    required this.labelOf,
    required this.wireOf,
    required this.onChanged,
  });

  final String keyBase;
  final String label;
  final T? value;
  final List<T> values;
  final String Function(T value) labelOf;
  final String Function(T value) wireOf;
  final ValueChanged<T?> onChanged;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final current = value;
    return PopupMenuButton<_Choice<T>>(
      key: ValueKey(keyBase),
      tooltip: label,
      onSelected: (choice) => onChanged(choice.value),
      itemBuilder: (context) => [
        PopupMenuItem<_Choice<T>>(
          key: ValueKey('$keyBase.all'),
          value: _Choice<T>(null),
          child: Text(l10n.moderationFilterAll),
        ),
        for (final v in values)
          PopupMenuItem<_Choice<T>>(
            key: ValueKey('$keyBase.${wireOf(v)}'),
            value: _Choice<T>(v),
            child: Text(labelOf(v)),
          ),
      ],
      child: Chip(
        avatar: const Icon(Icons.filter_list_rounded, size: 18),
        label: Text(
          '$label: ${current == null ? l10n.moderationFilterAll : labelOf(current)}',
        ),
      ),
    );
  }
}

/// One report of the queue.
class ModerationReportRow extends StatelessWidget {
  /// Creates a row.
  const ModerationReportRow({
    super.key,
    required this.report,
    required this.now,
    this.onTap,
  });

  /// The report.
  final AdminReportOut report;

  /// The current time for the age.
  final DateTime now;

  /// Opens the report.
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final text = Theme.of(context).textTheme;
    final scheme = Theme.of(context).colorScheme;
    final r = report;
    final details = r.details;
    final action = r.action;
    return CircuifCard(
      key: ValueKey('moderation.item.${r.id}'),
      onTap: onTap,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(moderationTargetIcon(r.targetType), size: 20),
              const SizedBox(width: CircuifSpacing.sm),
              Expanded(
                child: Text(
                  '${reportTargetLabel(l10n, r.targetType)} · '
                  '${reportReasonLabel(l10n, r.reason)}',
                  style: text.titleSmall,
                ),
              ),
              Text(
                formatRelativeTime(l10n, r.createdAt, now),
                style: text.bodySmall,
              ),
            ],
          ),
          const SizedBox(height: CircuifSpacing.xs),
          Wrap(
            spacing: CircuifSpacing.xs,
            runSpacing: CircuifSpacing.xs,
            children: [
              if (r.isOpen)
                InfoChip(
                  key: ValueKey('moderation.item.${r.id}.priority'),
                  label: r.priority == 0
                      ? l10n.moderationPriorityUrgent
                      : l10n.moderationPriority(r.priority),
                  foreground: r.priority <= 1 ? scheme.error : null,
                ),
              InfoChip(label: reportSourceLabel(l10n, r.source)),
              if (action != null)
                InfoChip(
                  label: moderationActionLabel(l10n, action),
                  foreground: scheme.tertiary,
                ),
            ],
          ),
          if (details != null && details.trim().isNotEmpty) ...[
            const SizedBox(height: CircuifSpacing.xs),
            Text(
              details,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: text.bodyMedium,
            ),
          ],
          const SizedBox(height: CircuifSpacing.xs),
          Text(reportOriginText(l10n, r), style: text.bodySmall),
          Text(reportOwnerText(l10n, r.targetOwner), style: text.bodySmall),
          if (r.isOpen && r.openReportsOnTarget > 1)
            Text(
              l10n.moderationOpenCount(r.openReportsOnTarget),
              style: text.bodySmall,
            ),
        ],
      ),
    );
  }
}

/// Icon of a report target type.
IconData moderationTargetIcon(ReportTargetType type) => switch (type) {
  ReportTargetType.user => Icons.person_outline_rounded,
  ReportTargetType.post => Icons.article_outlined,
  ReportTargetType.comment => Icons.chat_bubble_outline_rounded,
  ReportTargetType.observation => Icons.local_florist_outlined,
  ReportTargetType.message => Icons.mail_outline_rounded,
  ReportTargetType.unknown => Icons.help_outline_rounded,
};

/// "Şikâyet eden: @kullanıcı" or the rule of a system report.
String reportOriginText(AppLocalizations l10n, AdminReportOut report) {
  if (report.source == ReportSource.system) {
    return l10n.moderationSystemRule(
      moderationRuleLabel(l10n, report.ruleName),
    );
  }
  final username = report.reporter?.username;
  return username == null
      ? l10n.moderationReporterGone
      : l10n.moderationReporter(username);
}

/// Turkish name of a server moderation rule (`rule_name` of a system report).
String moderationRuleLabel(AppLocalizations l10n, String? rule) =>
    switch (rule) {
      'blocked_terms' => l10n.moderationRuleBlockedTerms,
      'reserved_names' => l10n.moderationRuleReservedNames,
      'link_limit' => l10n.moderationRuleLinkLimit,
      'coordinate_disclosure' => l10n.moderationRuleCoordinateDisclosure,
      'image_labels' => l10n.moderationRuleImageLabels,
      'moderation_unavailable' => l10n.moderationRuleUnavailable,
      _ => l10n.moderationRuleOther,
    };

/// "İçerik sahibi: @kullanıcı".
String reportOwnerText(AppLocalizations l10n, AdminUserOut? owner) {
  final username = owner?.username;
  return username == null
      ? l10n.moderationOwnerGone
      : l10n.moderationOwner(username);
}
