/// Freeze or delete the account, each confirmed with the password.
library;

import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/account/account_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// Freeze and delete (`AppRoutes.accountClose`, key prefix `close`).
///
/// Each action opens a dialog that requires the password (`close.dialog.*`);
/// deletion also requires ticking an acknowledgement. A wrong password
/// stays in the dialog ("Şifre yanlış."); success signs out locally and the
/// router shows the login screen.
class CloseAccountScreen extends ConsumerWidget {
  /// Creates the screen.
  const CloseAccountScreen({super.key});

  Future<void> _run(
    BuildContext context,
    WidgetRef ref, {
    required bool delete,
  }) async {
    final actions = ref.read(accountActionsProvider);
    final done = await showDialog<bool>(
      context: context,
      builder: (context) => _PasswordConfirmDialog(
        delete: delete,
        action: delete ? actions.delete : actions.freeze,
      ),
    );
    if (done == true) {
      await actions.endClosedSession();
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    return Scaffold(
      key: const ValueKey('close.screen'),
      appBar: AppBar(title: Text(l10n.accountCloseTitle)),
      body: ListView(
        padding: const EdgeInsets.all(CircuifSpacing.lg),
        children: [
          CircuifCard(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  l10n.accountFreezeTitle,
                  style: theme.textTheme.titleLarge,
                ),
                const SizedBox(height: CircuifSpacing.sm),
                Text(l10n.accountFreezeBody),
                const SizedBox(height: CircuifSpacing.lg),
                SecondaryButton(
                  key: const ValueKey('close.freeze'),
                  label: l10n.accountFreezeTitle,
                  icon: Icons.ac_unit_rounded,
                  onPressed: () => unawaited(_run(context, ref, delete: false)),
                ),
              ],
            ),
          ),
          const SizedBox(height: CircuifSpacing.lg),
          CircuifCard(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  l10n.accountDeleteTitle,
                  style: theme.textTheme.titleLarge?.copyWith(
                    color: theme.colorScheme.error,
                  ),
                ),
                const SizedBox(height: CircuifSpacing.sm),
                Text(l10n.accountDeleteBody),
                const SizedBox(height: CircuifSpacing.lg),
                PrimaryButton(
                  key: const ValueKey('close.delete'),
                  label: l10n.accountDeleteButton,
                  icon: Icons.delete_forever_rounded,
                  destructive: true,
                  onPressed: () => unawaited(_run(context, ref, delete: true)),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _PasswordConfirmDialog extends StatefulWidget {
  const _PasswordConfirmDialog({required this.delete, required this.action});

  final bool delete;
  final Future<void> Function(String password) action;

  @override
  State<_PasswordConfirmDialog> createState() => _PasswordConfirmDialogState();
}

class _PasswordConfirmDialogState extends State<_PasswordConfirmDialog> {
  final _password = TextEditingController();
  bool _acknowledged = false;
  bool _busy = false;
  Object? _error;

  @override
  void initState() {
    super.initState();
    _password.addListener(() {
      if (mounted) {
        setState(() => _error = null);
      }
    });
  }

  @override
  void dispose() {
    _password.dispose();
    super.dispose();
  }

  bool get _canConfirm =>
      !_busy && _password.text.isNotEmpty && (!widget.delete || _acknowledged);

  Future<void> _confirm() async {
    if (!_canConfirm) {
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.action(_password.text);
      if (mounted) {
        Navigator.of(context).pop(true);
      }
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _busy = false;
          _error = e;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final error = _error;
    return AlertDialog(
      title: Text(
        widget.delete
            ? l10n.accountDeleteConfirmTitle
            : l10n.accountFreezeConfirmTitle,
      ),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (widget.delete) ...[
              Text(l10n.accountDeleteBody),
              const SizedBox(height: CircuifSpacing.md),
            ],
            CircuifTextField(
              key: const ValueKey('close.dialog.password'),
              controller: _password,
              label: l10n.commonPasswordLabel,
              isPassword: true,
              autofocus: true,
              autofillHints: const [AutofillHints.password],
              errorText: error == null ? null : problemMessage(l10n, error),
            ),
            if (widget.delete)
              CheckboxListTile(
                key: const ValueKey('close.dialog.ack'),
                contentPadding: EdgeInsets.zero,
                controlAffinity: ListTileControlAffinity.leading,
                value: _acknowledged,
                onChanged: _busy
                    ? null
                    : (v) => setState(() => _acknowledged = v ?? false),
                title: Text(l10n.accountDeleteAcknowledge),
              ),
          ],
        ),
      ),
      actions: [
        TextButton(
          key: const ValueKey('close.dialog.cancel'),
          onPressed: _busy ? null : () => Navigator.of(context).pop(false),
          child: Text(l10n.commonCancel),
        ),
        PrimaryButton(
          key: const ValueKey('close.dialog.confirm'),
          label: widget.delete
              ? l10n.accountDeleteButton
              : l10n.accountFreezeTitle,
          destructive: true,
          isLoading: _busy,
          onPressed: _canConfirm ? () => unawaited(_confirm()) : null,
        ),
      ],
    );
  }
}
