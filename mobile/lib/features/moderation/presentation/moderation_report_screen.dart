/// Report detail of the moderator panel: the report, a safe preview of the
/// reported target (only what the API returns) and the decisions.
library;

import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/l10n/enum_labels.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/moderation/domain/moderation_models.dart';
import 'package:circuif/features/moderation/moderation_providers.dart';
import 'package:circuif/features/moderation/presentation/moderation_labels.dart';
import 'package:circuif/features/moderation/presentation/moderation_queue_screen.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:circuif/features/social_graph/presentation/social_labels.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// `GET /admin/reports/{report_id}`.
final moderationReportProvider = FutureProvider.autoDispose
    .family<AdminReportDetailOut, String>((ref, reportId) {
      ref.watch(sessionGenerationProvider);
      return ref.watch(moderationRepositoryProvider).report(reportId);
    });

/// The decision dialog's answer: [note] is the trimmed optional note.
typedef ModerationConfirmation = ({String? note});

/// Asks to confirm a moderation step; with [withNote] the moderator may add
/// an internal note (at most [moderationNoteMaxLength] characters).
/// Resolves to `null` when cancelled.
Future<ModerationConfirmation?> showModerationConfirmDialog(
  BuildContext context, {
  required String title,
  required String message,
  required String confirmLabel,
  bool destructive = false,
  bool withNote = true,
}) => showDialog<ModerationConfirmation>(
  context: context,
  builder: (context) => _ConfirmDialog(
    title: title,
    message: message,
    confirmLabel: confirmLabel,
    destructive: destructive,
    withNote: withNote,
  ),
);

class _ConfirmDialog extends StatefulWidget {
  const _ConfirmDialog({
    required this.title,
    required this.message,
    required this.confirmLabel,
    required this.destructive,
    required this.withNote,
  });

  final String title;
  final String message;
  final String confirmLabel;
  final bool destructive;
  final bool withNote;

  @override
  State<_ConfirmDialog> createState() => _ConfirmDialogState();
}

class _ConfirmDialogState extends State<_ConfirmDialog> {
  final _note = TextEditingController();

  @override
  void dispose() {
    _note.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    return AlertDialog(
      title: Text(widget.title),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(widget.message),
            if (widget.withNote) ...[
              const SizedBox(height: CircuifSpacing.md),
              TextField(
                key: const ValueKey('moderation.dialog.note'),
                controller: _note,
                maxLength: moderationNoteMaxLength,
                minLines: 2,
                maxLines: 4,
                decoration: InputDecoration(
                  labelText: l10n.moderationNoteLabel,
                  helperText: l10n.moderationNoteHelper,
                ),
              ),
            ],
          ],
        ),
      ),
      actions: [
        TextButton(
          key: const ValueKey('dialog.cancel'),
          onPressed: () => Navigator.of(context).pop(),
          child: Text(l10n.commonCancel),
        ),
        FilledButton(
          key: const ValueKey('dialog.confirm'),
          style: widget.destructive
              ? FilledButton.styleFrom(
                  backgroundColor: scheme.error,
                  foregroundColor: scheme.onError,
                )
              : null,
          onPressed: () {
            final note = _note.text.trim();
            Navigator.of(
              context,
            ).pop<ModerationConfirmation>((note: note.isEmpty ? null : note));
          },
          child: Text(widget.confirmLabel),
        ),
      ],
    );
  }
}

/// Report detail and decisions.
class ModerationReportScreen extends ConsumerStatefulWidget {
  /// Creates the screen for [reportId].
  const ModerationReportScreen({super.key, required this.reportId});

  /// The report.
  final String reportId;

  @override
  ConsumerState<ModerationReportScreen> createState() =>
      _ModerationReportScreenState();
}

class _ModerationReportScreenState
    extends ConsumerState<ModerationReportScreen> {
  bool _busy = false;

  /// Runs one moderation call; errors become Turkish snackbars and, where
  /// the state on the server changed under the moderator, a reload. After a
  /// success [success] gives the snackbar text; [leaveOnSuccess] returns to
  /// the queue, otherwise the detail reloads.
  Future<void> _act<T>(
    Future<T> Function() call, {
    required String Function(T result) success,
    bool leaveOnSuccess = false,
  }) async {
    if (_busy) {
      return;
    }
    setState(() => _busy = true);
    final l10n = AppLocalizations.of(context);
    try {
      final result = await call();
      if (!mounted) {
        return;
      }
      showAppSnackBar(context, success(result));
      if (leaveOnSuccess) {
        context.pop();
      } else {
        ref.invalidate(moderationReportProvider(widget.reportId));
      }
    } on Object catch (error) {
      if (!mounted) {
        return;
      }
      if (isModerationPermissionLost(error)) {
        leaveModerationPanel(context, ref);
        return;
      }
      final (message, reload) = _errorText(l10n, error);
      showAppSnackBar(context, message, isError: true);
      if (reload) {
        ref.invalidate(moderationReportProvider(widget.reportId));
      }
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  (String, bool) _errorText(AppLocalizations l10n, Object error) {
    if (error is ProblemException) {
      switch (error.code) {
        case 'report_already_resolved':
          return (l10n.moderationErrorAlreadyResolved, true);
        case 'cannot_moderate_self' || 'cannot_target_self':
          return (l10n.moderationErrorSelf, false);
        case 'cannot_target_staff':
          return (l10n.moderationErrorStaff, false);
        case 'not_banned':
          return (l10n.moderationErrorNotBanned, true);
        case 'post_not_found' || 'comment_not_found' || 'user_not_found':
          return (l10n.moderationErrorTargetGone, true);
        case 'report_not_found':
          return (l10n.moderationErrorReportNotFound, true);
      }
    }
    return (problemMessage(l10n, error), false);
  }

  Future<void> _resolve(
    AdminReportDetailOut detail,
    ModerationAction action,
  ) async {
    final l10n = AppLocalizations.of(context);
    final report = detail.report;
    final restorable =
        report.targetType == ReportTargetType.post ||
        report.targetType == ReportTargetType.comment;
    final (title, message) = switch (action) {
      ModerationAction.dismiss => (
        l10n.moderationActionDismiss,
        l10n.moderationConfirmDismiss,
      ),
      ModerationAction.banUser => (
        l10n.moderationActionBan,
        l10n.moderationConfirmBan(
          report.targetOwner?.username ?? l10n.coreUnknownValue,
        ),
      ),
      _ => (
        l10n.moderationActionRemove,
        restorable
            ? l10n.moderationConfirmRemove
            : l10n.moderationConfirmRemovePermanent,
      ),
    };
    final answer = await showModerationConfirmDialog(
      context,
      title: title,
      message: message,
      confirmLabel: title,
      destructive: action != ModerationAction.dismiss,
    );
    if (answer == null || !mounted) {
      return;
    }
    final repo = ref.read(moderationRepositoryProvider);
    await _act(
      () => repo.resolve(
        widget.reportId,
        ResolveRequest(action: action, note: answer.note),
      ),
      success: (out) => l10n.moderationResolved(out.resolvedReports),
      leaveOnSuccess: true,
    );
  }

  Future<void> _direct({
    required String title,
    required String message,
    required bool destructive,
    required bool withNote,
    required Future<void> Function(String? note) call,
  }) async {
    final l10n = AppLocalizations.of(context);
    final answer = await showModerationConfirmDialog(
      context,
      title: title,
      message: message,
      confirmLabel: title,
      destructive: destructive,
      withNote: withNote,
    );
    if (answer == null || !mounted) {
      return;
    }
    await _act(() => call(answer.note), success: (_) => l10n.moderationDone);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final provider = moderationReportProvider(widget.reportId);
    ref.listen(provider, (previous, next) {
      if (isModerationPermissionLost(next.error)) {
        leaveModerationPanel(context, ref);
      }
    });
    final async = ref.watch(provider);
    final detail = async.value;
    final Widget body;
    if (detail != null) {
      body = _body(context, detail);
    } else if (async.hasError) {
      final error = async.error!;
      final notFound =
          error is ProblemException && error.code == 'report_not_found';
      body = ErrorView(
        key: const ValueKey('moderationReport.error'),
        message: notFound
            ? l10n.moderationErrorReportNotFound
            : problemMessage(l10n, error),
        onRetry: notFound ? null : () => ref.invalidate(provider),
      );
    } else {
      body = const LoadingView();
    }
    return Scaffold(
      appBar: AppBar(title: Text(l10n.moderationReportTitle)),
      body: body,
    );
  }

  Widget _body(BuildContext context, AdminReportDetailOut detail) {
    final l10n = AppLocalizations.of(context);
    final text = Theme.of(context).textTheme;
    final report = detail.report;
    final me = ref.watch(currentUserProvider);
    final owner = report.targetOwner;
    final ownerIsMe = owner != null && me != null && owner.id == me.id;
    final canBan =
        owner != null &&
        !owner.isModerator &&
        !ownerIsMe &&
        owner.status != UserStatus.deleted;
    final repo = ref.read(moderationRepositoryProvider);

    final direct = <Widget>[];
    final post = detail.target.post;
    if (detail.target.available && post != null && !post.deleted) {
      if (post.status != ContentStatus.removed) {
        direct.add(
          _ActionButton(
            key: const ValueKey('moderationReport.post.remove'),
            label: l10n.moderationPostRemove,
            icon: Icons.remove_circle_outline_rounded,
            enabled: !_busy,
            onPressed: () => _direct(
              title: l10n.moderationPostRemove,
              message: l10n.moderationConfirmContentRemove,
              destructive: true,
              withNote: true,
              call: (note) => repo.removePost(post.id, note: note),
            ),
          ),
        );
      }
      if (post.status != ContentStatus.published) {
        direct.add(
          _ActionButton(
            key: const ValueKey('moderationReport.post.restore'),
            label: l10n.moderationPostRestore,
            icon: Icons.restore_rounded,
            enabled: !_busy,
            onPressed: () => _direct(
              title: l10n.moderationPostRestore,
              message: l10n.moderationConfirmContentRestore,
              destructive: false,
              withNote: true,
              call: (note) => repo.restorePost(post.id, note: note),
            ),
          ),
        );
      }
    }
    final comment = detail.target.comment;
    if (detail.target.available && comment != null && !comment.deleted) {
      if (comment.status != ContentStatus.removed) {
        direct.add(
          _ActionButton(
            key: const ValueKey('moderationReport.comment.remove'),
            label: l10n.moderationCommentRemove,
            icon: Icons.remove_circle_outline_rounded,
            enabled: !_busy,
            onPressed: () => _direct(
              title: l10n.moderationCommentRemove,
              message: l10n.moderationConfirmContentRemove,
              destructive: true,
              withNote: true,
              call: (note) => repo.removeComment(comment.id, note: note),
            ),
          ),
        );
      }
      if (comment.status != ContentStatus.published) {
        direct.add(
          _ActionButton(
            key: const ValueKey('moderationReport.comment.restore'),
            label: l10n.moderationCommentRestore,
            icon: Icons.restore_rounded,
            enabled: !_busy,
            onPressed: () => _direct(
              title: l10n.moderationCommentRestore,
              message: l10n.moderationConfirmContentRestore,
              destructive: false,
              withNote: true,
              call: (note) => repo.restoreComment(comment.id, note: note),
            ),
          ),
        );
      }
    }
    if (canBan) {
      final username = owner.username ?? l10n.coreUnknownValue;
      final banned = owner.status == UserStatus.banned;
      direct.add(
        _ActionButton(
          key: ValueKey(
            banned
                ? 'moderationReport.user.unban'
                : 'moderationReport.user.ban',
          ),
          label: banned ? l10n.moderationUserUnban : l10n.moderationUserBan,
          icon: banned ? Icons.lock_open_rounded : Icons.block_rounded,
          enabled: !_busy,
          onPressed: () => _direct(
            title: banned ? l10n.moderationUserUnban : l10n.moderationUserBan,
            message: banned
                ? l10n.moderationConfirmUserUnban(username)
                : l10n.moderationConfirmUserBan(username),
            destructive: !banned,
            withNote: false,
            call: (_) =>
                banned ? repo.unbanUser(owner.id) : repo.banUser(owner.id),
          ),
        ),
      );
    }

    return RefreshIndicator(
      onRefresh: () =>
          ref.refresh(moderationReportProvider(widget.reportId).future),
      child: ListView(
        key: const ValueKey('moderationReport.list'),
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.all(CircuifSpacing.lg),
        children: [
          _ReportSummary(report: report),
          const SizedBox(height: CircuifSpacing.xl),
          Text(l10n.moderationSectionTarget, style: text.titleMedium),
          const SizedBox(height: CircuifSpacing.sm),
          ModerationTargetPreview(target: detail.target),
          if (report.isOpen) ...[
            const SizedBox(height: CircuifSpacing.xl),
            Text(l10n.moderationSectionDecision, style: text.titleMedium),
            const SizedBox(height: CircuifSpacing.xs),
            Text(l10n.moderationDecisionHint, style: text.bodySmall),
            const SizedBox(height: CircuifSpacing.sm),
            _ActionButton(
              key: const ValueKey('moderationReport.dismiss'),
              label: l10n.moderationActionDismiss,
              icon: Icons.done_rounded,
              enabled: !_busy,
              onPressed: () => _resolve(detail, ModerationAction.dismiss),
            ),
            if (detail.target.available &&
                !(detail.target.observation?.deleted ?? false))
              _ActionButton(
                key: const ValueKey('moderationReport.remove'),
                label: l10n.moderationActionRemove,
                icon: Icons.remove_circle_outline_rounded,
                enabled: !_busy,
                onPressed: () =>
                    _resolve(detail, ModerationAction.removeContent),
              ),
            if (canBan)
              _ActionButton(
                key: const ValueKey('moderationReport.ban'),
                label: l10n.moderationActionBan,
                icon: Icons.gavel_rounded,
                enabled: !_busy,
                onPressed: () => _resolve(detail, ModerationAction.banUser),
              ),
          ],
          if (direct.isNotEmpty) ...[
            const SizedBox(height: CircuifSpacing.xl),
            Text(l10n.moderationSectionDirect, style: text.titleMedium),
            const SizedBox(height: CircuifSpacing.sm),
            ...direct,
          ],
        ],
      ),
    );
  }
}

class _ActionButton extends StatelessWidget {
  const _ActionButton({
    super.key,
    required this.label,
    required this.icon,
    required this.enabled,
    required this.onPressed,
  });

  final String label;
  final IconData icon;
  final bool enabled;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: CircuifSpacing.sm),
    child: OutlinedButton.icon(
      onPressed: enabled ? onPressed : null,
      icon: Icon(icon),
      label: Text(label),
    ),
  );
}

class _ReportSummary extends StatelessWidget {
  const _ReportSummary({required this.report});

  final AdminReportOut report;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final text = Theme.of(context).textTheme;
    final scheme = Theme.of(context).colorScheme;
    final r = report;
    final owner = r.targetOwner;
    final details = r.details;
    final action = r.action;
    final handledAt = r.handledAt;
    final handledBy = r.handledBy?.username;
    final note = r.resolutionNote;
    return CircuifCard(
      key: const ValueKey('moderationReport.summary'),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(moderationTargetIcon(r.targetType)),
              const SizedBox(width: CircuifSpacing.sm),
              Expanded(
                child: Text(
                  '${reportTargetLabel(l10n, r.targetType)} · '
                  '${reportReasonLabel(l10n, r.reason)}',
                  style: text.titleMedium,
                ),
              ),
            ],
          ),
          const SizedBox(height: CircuifSpacing.sm),
          Wrap(
            spacing: CircuifSpacing.xs,
            runSpacing: CircuifSpacing.xs,
            children: [
              InfoChip(label: reportStatusLabel(l10n, r.status)),
              if (r.isOpen)
                InfoChip(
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
          // A system report's details are the server's fixed rule text,
          // already shown in Turkish by the origin line below.
          if (r.source != ReportSource.system &&
              details != null &&
              details.trim().isNotEmpty) ...[
            const SizedBox(height: CircuifSpacing.sm),
            Text(details, style: text.bodyLarge),
          ],
          const SizedBox(height: CircuifSpacing.sm),
          Text(reportOriginText(l10n, r), style: text.bodyMedium),
          Text(reportOwnerText(l10n, owner), style: text.bodyMedium),
          if (owner != null)
            Padding(
              padding: const EdgeInsets.only(top: CircuifSpacing.xs),
              child: Wrap(
                spacing: CircuifSpacing.xs,
                children: [
                  InfoChip(label: moderationRoleLabel(l10n, owner.role)),
                  InfoChip(
                    key: const ValueKey('moderationReport.ownerStatus'),
                    label: moderationUserStatusLabel(l10n, owner.status),
                    foreground: owner.status == UserStatus.banned
                        ? scheme.error
                        : null,
                  ),
                ],
              ),
            ),
          const SizedBox(height: CircuifSpacing.xs),
          Text(
            l10n.moderationCreatedAt(formatAbsoluteDateTime(r.createdAt)),
            style: text.bodySmall,
          ),
          if (r.isOpen && r.openReportsOnTarget > 1)
            Text(
              l10n.moderationOpenCount(r.openReportsOnTarget),
              style: text.bodySmall,
            ),
          if (handledAt != null)
            Text(
              l10n.moderationHandledAt(formatAbsoluteDateTime(handledAt)),
              style: text.bodySmall,
            ),
          if (handledBy != null)
            Text(l10n.moderationHandledBy(handledBy), style: text.bodySmall),
          if (note != null && note.trim().isNotEmpty)
            Text(l10n.moderationResolutionNote(note), style: text.bodySmall),
        ],
      ),
    );
  }
}

/// The reported target as the API previews it: texts, statuses and
/// EXIF-free images; an observation only with its public location kind
/// (never coordinates), a message without the rest of its conversation.
class ModerationTargetPreview extends StatelessWidget {
  /// Creates the preview.
  const ModerationTargetPreview({super.key, required this.target});

  /// The preview.
  final ReportTargetPreviewOut target;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final text = Theme.of(context).textTheme;
    final scheme = Theme.of(context).colorScheme;
    if (!target.available) {
      return CircuifCard(
        key: const ValueKey('moderationReport.target.gone'),
        child: Text(l10n.moderationTargetGone, style: text.bodyMedium),
      );
    }
    final post = target.post;
    final comment = target.comment;
    final user = target.user;
    final observation = target.observation;
    final message = target.message;
    Widget body(String? value) => Text(
      value == null || value.trim().isEmpty ? l10n.moderationNoText : value,
      style: text.bodyLarge,
    );
    Widget thumbs(Iterable<String?> urls) {
      final list = [for (final u in urls) ?u];
      if (list.isEmpty) {
        return const SizedBox.shrink();
      }
      return Padding(
        padding: const EdgeInsets.only(top: CircuifSpacing.sm),
        child: Wrap(
          spacing: CircuifSpacing.sm,
          runSpacing: CircuifSpacing.sm,
          children: [
            for (final url in list)
              RemoteImage(
                url: url,
                width: 96,
                height: 96,
                borderRadius: CircuifRadii.smAll,
              ),
          ],
        ),
      );
    }

    final children = <Widget>[];
    if (post != null) {
      children.addAll([
        Wrap(
          spacing: CircuifSpacing.xs,
          runSpacing: CircuifSpacing.xs,
          children: [
            InfoChip(label: moderationPostKindLabel(l10n, post.kind)),
            InfoChip(
              key: const ValueKey('moderationReport.target.status'),
              label: moderationContentStatusLabel(l10n, post.status),
              foreground: post.status == ContentStatus.published
                  ? null
                  : scheme.error,
            ),
            InfoChip(label: contentVisibilityLabel(l10n, post.visibility)),
            if (post.deleted) InfoChip(label: l10n.moderationDeletedByAuthor),
          ],
        ),
        const SizedBox(height: CircuifSpacing.sm),
        body(post.body),
        thumbs(post.media.map((m) => m.thumbUrl ?? m.displayUrl)),
      ]);
    } else if (comment != null) {
      children.addAll([
        Wrap(
          spacing: CircuifSpacing.xs,
          runSpacing: CircuifSpacing.xs,
          children: [
            if (comment.parentId != null) InfoChip(label: l10n.moderationReply),
            InfoChip(
              key: const ValueKey('moderationReport.target.status'),
              label: moderationContentStatusLabel(l10n, comment.status),
              foreground: comment.status == ContentStatus.published
                  ? null
                  : scheme.error,
            ),
            if (comment.deleted)
              InfoChip(label: l10n.moderationDeletedByAuthor),
          ],
        ),
        const SizedBox(height: CircuifSpacing.sm),
        body(comment.body),
      ]);
    } else if (user != null) {
      final display = user.displayName;
      final bio = user.bio;
      children.addAll([
        Row(
          children: [
            UserAvatar(
              name: display ?? '@${user.username}',
              imageUrl: user.avatarUrl,
              size: 48,
            ),
            const SizedBox(width: CircuifSpacing.md),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (display != null && display.trim().isNotEmpty)
                    Text(display, style: text.titleSmall),
                  Text('@${user.username}', style: text.bodyMedium),
                ],
              ),
            ),
            InfoChip(
              key: const ValueKey('moderationReport.target.status'),
              label: moderationUserStatusLabel(l10n, user.status),
            ),
          ],
        ),
        if (bio != null && bio.trim().isNotEmpty) ...[
          const SizedBox(height: CircuifSpacing.sm),
          Text(bio, style: text.bodyMedium),
        ],
        const SizedBox(height: CircuifSpacing.xs),
        Text(
          l10n.moderationMemberSince(formatAbsoluteDate(user.createdAt)),
          style: text.bodySmall,
        ),
      ]);
    } else if (observation != null) {
      final species = observation.species;
      final location = observation.location;
      children.addAll([
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            RemoteImage(
              url: observation.media.thumbUrl,
              width: 96,
              height: 96,
              borderRadius: CircuifRadii.smAll,
              categoryCode: species?.categoryCode,
            ),
            const SizedBox(width: CircuifSpacing.md),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    species?.displayName ?? l10n.moderationNoSpecies,
                    style: text.titleSmall,
                  ),
                  if (species != null)
                    ScientificName(
                      species.scientificName,
                      style: text.bodySmall,
                    ),
                  const SizedBox(height: CircuifSpacing.xs),
                  Wrap(
                    spacing: CircuifSpacing.xs,
                    runSpacing: CircuifSpacing.xs,
                    children: [
                      InfoChip(
                        key: const ValueKey('moderationReport.target.status'),
                        label: observationStatusLabel(l10n, observation.status),
                      ),
                      if (observation.deleted)
                        InfoChip(
                          key: const ValueKey(
                            'moderationReport.target.deleted',
                          ),
                          label: l10n.moderationDeleted,
                          foreground: scheme.error,
                        ),
                      InfoChip(
                        label: contentVisibilityLabel(
                          l10n,
                          observation.visibility,
                        ),
                      ),
                      if (species?.isEndemic ?? false) const EndemicChip(),
                      if (species?.isProtected ?? false) const ProtectedChip(),
                    ],
                  ),
                  const SizedBox(height: CircuifSpacing.xs),
                  Text(
                    l10n.moderationObservedAt(
                      formatAbsoluteDate(observation.observedAt),
                    ),
                    style: text.bodySmall,
                  ),
                  Text(
                    location.visibility == LocationVisibility.hidden
                        ? l10n.moderationLocationHidden
                        : l10n.moderationLocationShown(
                            locationVisibilityLabel(l10n, location.visibility),
                          ),
                    key: const ValueKey('moderationReport.target.location'),
                    style: text.bodySmall,
                  ),
                ],
              ),
            ),
          ],
        ),
      ]);
    } else if (message != null) {
      final sender = message.sender?.username;
      children.addAll([
        Wrap(
          spacing: CircuifSpacing.xs,
          runSpacing: CircuifSpacing.xs,
          children: [
            InfoChip(label: moderationMessageKindLabel(l10n, message.kind)),
            // `deleted` is also set when a moderator removed the message,
            // so the chip does not say who deleted it.
            if (message.deleted)
              InfoChip(
                key: const ValueKey('moderationReport.target.deleted'),
                label: l10n.moderationDeleted,
                foreground: scheme.error,
              ),
          ],
        ),
        if (sender != null) ...[
          const SizedBox(height: CircuifSpacing.xs),
          Text(l10n.moderationMessageSender(sender), style: text.bodySmall),
        ],
        const SizedBox(height: CircuifSpacing.sm),
        body(message.body),
        thumbs([message.image?.thumbUrl ?? message.image?.displayUrl]),
        const SizedBox(height: CircuifSpacing.sm),
        Text(l10n.moderationMessageOnly, style: text.bodySmall),
      ]);
    } else {
      children.add(Text(l10n.moderationTargetGone, style: text.bodyMedium));
    }
    return CircuifCard(
      key: const ValueKey('moderationReport.target'),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: children,
      ),
    );
  }
}
