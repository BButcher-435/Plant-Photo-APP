/// Support tickets: list, new ticket and ticket detail with close.
library;

import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/support/domain/support_models.dart';
import 'package:circuif/features/support/support_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Label of a [SupportCategory].
String supportCategoryLabel(AppLocalizations l10n, SupportCategory c) =>
    switch (c) {
      SupportCategory.account => l10n.panelSupportCategoryAccount,
      SupportCategory.verification => l10n.panelSupportCategoryVerification,
      SupportCategory.bug => l10n.panelSupportCategoryBug,
      SupportCategory.abuse => l10n.panelSupportCategoryAbuse,
      SupportCategory.other => l10n.panelSupportCategoryOther,
      SupportCategory.unknown => l10n.coreUnknownValue,
    };

/// Label of a [TicketStatus].
String ticketStatusLabel(AppLocalizations l10n, TicketStatus s) => switch (s) {
  TicketStatus.open => l10n.panelSupportStatusOpen,
  TicketStatus.inProgress => l10n.panelSupportStatusInProgress,
  TicketStatus.resolved => l10n.panelSupportStatusResolved,
  TicketStatus.closed => l10n.panelSupportStatusClosed,
  TicketStatus.unknown => l10n.coreUnknownValue,
};

/// The Turkish message of a support error.
String supportErrorMessage(AppLocalizations l10n, Object error) =>
    switch (error) {
      ProblemException(code: 'too_many_open_tickets') =>
        l10n.panelSupportTooManyOpen,
      ProblemException(code: 'ticket_closed') => l10n.panelSupportAlreadyClosed,
      ProblemException(code: 'ticket_not_found') => l10n.panelSupportNotFound,
      _ => problemMessage(l10n, error),
    };

/// The caller's tickets, newest first.
final supportTicketsProvider =
    NotifierProvider.autoDispose<CursorPager<TicketOut>, PagedState<TicketOut>>(
      () => CursorPager<TicketOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(supportRepositoryProvider);
          return (cursor) => repo.list(cursor: cursor);
        },
        idOf: (t) => t.id,
      ),
    );

class _StatusChip extends StatelessWidget {
  const _StatusChip(this.status);

  final TicketStatus status;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final l10n = AppLocalizations.of(context);
    final color = switch (status) {
      TicketStatus.open || TicketStatus.inProgress => scheme.tertiary,
      TicketStatus.resolved => scheme.primary,
      TicketStatus.closed || TicketStatus.unknown => scheme.outline,
    };
    return InfoChip(label: ticketStatusLabel(l10n, status), foreground: color);
  }
}

/// The support ticket list with a "Yeni talep" button.
class SupportScreen extends ConsumerWidget {
  /// Creates the screen.
  const SupportScreen({super.key});

  Future<void> _create(BuildContext context, WidgetRef ref) async {
    final l10n = AppLocalizations.of(context);
    final pager = ref.read(supportTicketsProvider.notifier);
    final created = await context.push<TicketOut>(AppRoutes.supportNew);
    if (created != null && context.mounted) {
      pager.prepend(created);
      showAppSnackBar(context, l10n.panelSupportCreated);
    }
  }

  Future<void> _open(BuildContext context, WidgetRef ref, TicketOut t) async {
    final pager = ref.read(supportTicketsProvider.notifier);
    await context.push<void>(AppRoutes.supportTicket(t.id));
    unawaited(pager.refresh());
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final now = ref.watch(clockProvider).now();
    return Scaffold(
      appBar: AppBar(title: Text(l10n.panelSupportTitle)),
      floatingActionButton: FloatingActionButton.extended(
        key: const ValueKey('support.new'),
        onPressed: () => _create(context, ref),
        icon: const Icon(Icons.add_rounded),
        label: Text(l10n.panelSupportNew),
      ),
      body: PagedListView<TicketOut>(
        provider: supportTicketsProvider,
        keyPrefix: 'support',
        padding: const EdgeInsets.fromLTRB(
          CircuifSpacing.lg,
          CircuifSpacing.md,
          CircuifSpacing.lg,
          96,
        ),
        empty: EmptyView(
          key: const ValueKey('support.empty'),
          icon: Icons.support_agent_rounded,
          title: l10n.panelSupportEmptyTitle,
          message: l10n.panelSupportEmptyMessage,
        ),
        errorMessage: (context, error) => supportErrorMessage(l10n, error),
        itemBuilder: (context, t) => CircuifCard(
          key: ValueKey('support.item.${t.id}'),
          onTap: () => _open(context, ref, t),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(t.subject, style: Theme.of(context).textTheme.titleSmall),
              const SizedBox(height: CircuifSpacing.sm),
              Wrap(
                spacing: CircuifSpacing.sm,
                runSpacing: CircuifSpacing.xs,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  _StatusChip(t.status),
                  InfoChip(label: supportCategoryLabel(l10n, t.category)),
                  Text(
                    formatRelativeTime(l10n, t.createdAt, now),
                    style: Theme.of(context).textTheme.bodySmall,
                  ),
                ],
              ),
              if (t.response != null) ...[
                const SizedBox(height: CircuifSpacing.sm),
                Text(
                  l10n.panelSupportAnswered,
                  style: Theme.of(context).textTheme.labelMedium,
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

/// New ticket: category, one-line subject (3-200) and body (10-5000).
/// Pops with the created [TicketOut].
class NewSupportTicketScreen extends ConsumerStatefulWidget {
  /// Creates the screen.
  const NewSupportTicketScreen({super.key});

  @override
  ConsumerState<NewSupportTicketScreen> createState() =>
      _NewSupportTicketScreenState();
}

class _NewSupportTicketScreenState
    extends ConsumerState<NewSupportTicketScreen> {
  final TextEditingController _subject = TextEditingController();
  final TextEditingController _body = TextEditingController();
  SupportCategory? _category;
  bool _sending = false;
  bool _showErrors = false;
  String? _error;

  @override
  void dispose() {
    _subject.dispose();
    _body.dispose();
    super.dispose();
  }

  String? _subjectError(AppLocalizations l10n) {
    final length = _subject.text.trim().length;
    return length < TicketCreate.subjectMin || length > TicketCreate.subjectMax
        ? l10n.panelSupportSubjectInvalid
        : null;
  }

  String? _bodyError(AppLocalizations l10n) {
    final length = _body.text.trim().length;
    return length < TicketCreate.bodyMin || length > TicketCreate.bodyMax
        ? l10n.panelSupportBodyInvalid
        : null;
  }

  Future<void> _submit() async {
    final l10n = AppLocalizations.of(context);
    final category = _category;
    setState(() => _showErrors = true);
    if (category == null ||
        _subjectError(l10n) != null ||
        _bodyError(l10n) != null) {
      return;
    }
    setState(() {
      _sending = true;
      _error = null;
    });
    try {
      final ticket = await ref
          .read(supportRepositoryProvider)
          .create(
            TicketCreate(
              category: category,
              subject: _subject.text.trim(),
              body: _body.text.trim(),
            ),
          );
      if (mounted) {
        context.pop(ticket);
      }
    } on ApiException catch (e) {
      if (mounted) {
        setState(() => _error = supportErrorMessage(l10n, e));
      }
    } finally {
      if (mounted) {
        setState(() => _sending = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    return Scaffold(
      appBar: AppBar(title: Text(l10n.panelSupportNewTitle)),
      body: ListView(
        padding: const EdgeInsets.all(CircuifSpacing.lg),
        children: [
          Text(
            l10n.panelSupportCategoryLabel,
            style: Theme.of(context).textTheme.titleSmall,
          ),
          const SizedBox(height: CircuifSpacing.sm),
          Wrap(
            spacing: CircuifSpacing.sm,
            runSpacing: CircuifSpacing.xs,
            children: [
              for (final c in SupportCategory.selectable)
                SelectChip(
                  key: ValueKey('supportNew.category.${c.wire}'),
                  label: supportCategoryLabel(l10n, c),
                  selected: _category == c,
                  onSelected: _sending
                      ? null
                      : (_) => setState(() => _category = c),
                ),
            ],
          ),
          if (_showErrors && _category == null)
            Padding(
              padding: const EdgeInsets.only(top: CircuifSpacing.xs),
              child: Text(
                l10n.panelSupportCategoryRequired,
                style: TextStyle(color: scheme.error),
              ),
            ),
          const SizedBox(height: CircuifSpacing.lg),
          CircuifTextField(
            key: const ValueKey('supportNew.subject'),
            controller: _subject,
            label: l10n.panelSupportSubjectLabel,
            maxLength: TicketCreate.subjectMax,
            enabled: !_sending,
            textInputAction: TextInputAction.next,
            inputFormatters: [
              FilteringTextInputFormatter.deny(RegExp('[\n\r]')),
            ],
            errorText: _showErrors ? _subjectError(l10n) : null,
            onChanged: (_) => setState(() {}),
          ),
          const SizedBox(height: CircuifSpacing.md),
          CircuifTextField(
            key: const ValueKey('supportNew.body'),
            controller: _body,
            label: l10n.panelSupportBodyLabel,
            maxLength: TicketCreate.bodyMax,
            minLines: 5,
            maxLines: 10,
            enabled: !_sending,
            keyboardType: TextInputType.multiline,
            errorText: _showErrors ? _bodyError(l10n) : null,
            onChanged: (_) => setState(() {}),
          ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(top: CircuifSpacing.md),
              child: Text(
                _error!,
                key: const ValueKey('supportNew.error'),
                style: TextStyle(color: scheme.error),
              ),
            ),
          const SizedBox(height: CircuifSpacing.lg),
          PrimaryButton(
            key: const ValueKey('supportNew.submit'),
            label: l10n.panelSupportSubmit,
            isLoading: _sending,
            onPressed: _sending ? null : _submit,
          ),
        ],
      ),
    );
  }
}

/// One ticket, loaded by id.
final supportTicketProvider = FutureProvider.autoDispose
    .family<TicketOut, String>((ref, ticketId) {
      ref.watch(sessionGenerationProvider);
      return ref.watch(supportRepositoryProvider).get(ticketId);
    }, retry: (retryCount, error) => null);

/// Ticket detail: texts, staff answer and "Talebi kapat".
class SupportTicketScreen extends ConsumerStatefulWidget {
  /// Creates the screen for [ticketId].
  const SupportTicketScreen({super.key, required this.ticketId});

  /// The ticket id.
  final String ticketId;

  @override
  ConsumerState<SupportTicketScreen> createState() =>
      _SupportTicketScreenState();
}

class _SupportTicketScreenState extends ConsumerState<SupportTicketScreen> {
  TicketOut? _updated;
  bool _closing = false;

  Future<void> _close(TicketOut ticket) async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await showConfirmDialog(
      context,
      title: l10n.panelSupportCloseTitle,
      message: l10n.panelSupportCloseMessage,
      confirmLabel: l10n.panelSupportClose,
    );
    if (!confirmed || !mounted) {
      return;
    }
    setState(() => _closing = true);
    try {
      final closed = await ref.read(supportRepositoryProvider).close(ticket.id);
      if (mounted) {
        setState(() => _updated = closed);
        showAppSnackBar(context, l10n.panelSupportClosed);
      }
    } on ApiException catch (e) {
      if (mounted) {
        showAppSnackBar(context, supportErrorMessage(l10n, e), isError: true);
        if (e is ProblemException && e.code == 'ticket_closed') {
          ref.invalidate(supportTicketProvider(widget.ticketId));
        }
      }
    } finally {
      if (mounted) {
        setState(() => _closing = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final provider = supportTicketProvider(widget.ticketId);
    final loaded = ref.watch(provider);
    final ticket = _updated ?? loaded.value;
    return Scaffold(
      appBar: AppBar(title: Text(l10n.panelSupportTicketTitle)),
      body: ticket != null
          ? _TicketBody(
              ticket: ticket,
              closing: _closing,
              onClose: () => _close(ticket),
            )
          : loaded.hasError
          ? ErrorView(
              key: const ValueKey('supportTicket.error'),
              retryKey: const ValueKey('supportTicket.error.retry'),
              message: supportErrorMessage(l10n, loaded.error!),
              onRetry: () => ref.invalidate(provider),
            )
          : const LoadingView(key: ValueKey('supportTicket.loading')),
    );
  }
}

class _TicketBody extends StatelessWidget {
  const _TicketBody({
    required this.ticket,
    required this.closing,
    required this.onClose,
  });

  final TicketOut ticket;
  final bool closing;
  final VoidCallback onClose;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final text = Theme.of(context).textTheme;
    final scheme = Theme.of(context).colorScheme;
    final response = ticket.response;
    return ListView(
      key: const ValueKey('supportTicket.body'),
      padding: const EdgeInsets.all(CircuifSpacing.lg),
      children: [
        Text(ticket.subject, style: text.titleLarge),
        const SizedBox(height: CircuifSpacing.sm),
        Wrap(
          spacing: CircuifSpacing.sm,
          runSpacing: CircuifSpacing.xs,
          children: [
            _StatusChip(ticket.status),
            InfoChip(label: supportCategoryLabel(l10n, ticket.category)),
          ],
        ),
        const SizedBox(height: CircuifSpacing.sm),
        Text(
          l10n.panelSupportCreatedAt(formatAbsoluteDateTime(ticket.createdAt)),
          style: text.bodySmall,
        ),
        const SizedBox(height: CircuifSpacing.lg),
        Text(ticket.body),
        const SizedBox(height: CircuifSpacing.xl),
        Text(l10n.panelSupportResponseTitle, style: text.titleMedium),
        const SizedBox(height: CircuifSpacing.sm),
        if (response == null)
          Text(
            l10n.panelSupportNoResponse,
            key: const ValueKey('supportTicket.noResponse'),
            style: text.bodyMedium?.copyWith(color: scheme.onSurfaceVariant),
          )
        else
          CircuifCard(
            key: const ValueKey('supportTicket.response'),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(response),
                if (ticket.respondedAt != null) ...[
                  const SizedBox(height: CircuifSpacing.sm),
                  Text(
                    formatAbsoluteDateTime(ticket.respondedAt!),
                    style: text.bodySmall,
                  ),
                ],
              ],
            ),
          ),
        if (ticket.status.canClose) ...[
          const SizedBox(height: CircuifSpacing.xl),
          SecondaryButton(
            key: const ValueKey('supportTicket.close'),
            label: l10n.panelSupportClose,
            icon: Icons.lock_outline_rounded,
            isLoading: closing,
            onPressed: closing ? null : onClose,
          ),
        ],
      ],
    );
  }
}
