/// Password change (`POST /account/password`).
library;

import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/account/account_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// Password change (`AppRoutes.accountPassword`, key prefix `password`).
///
/// A wrong current password (403 `invalid_password`) keeps the session and
/// shows "Şifre yanlış." under the field; on success the new token pair
/// replaces the stored one (other devices are signed out).
class ChangePasswordScreen extends ConsumerStatefulWidget {
  /// Creates the screen.
  const ChangePasswordScreen({super.key});

  @override
  ConsumerState<ChangePasswordScreen> createState() =>
      _ChangePasswordScreenState();
}

class _ChangePasswordScreenState extends ConsumerState<ChangePasswordScreen> {
  final _current = TextEditingController();
  final _new = TextEditingController();
  final _confirm = TextEditingController();
  String? _currentError;
  String? _newError;
  Object? _error;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _current.addListener(() => _edited(clearCurrent: true));
    _new.addListener(() => _edited(clearNew: true));
    _confirm.addListener(_edited);
  }

  void _edited({bool clearCurrent = false, bool clearNew = false}) {
    if (!mounted) {
      return;
    }
    setState(() {
      if (clearCurrent) {
        _currentError = null;
      }
      if (clearNew) {
        _newError = null;
      }
    });
  }

  @override
  void dispose() {
    _current.dispose();
    _new.dispose();
    _confirm.dispose();
    super.dispose();
  }

  bool get _newValid =>
      _new.text.length >= AuthLimits.passwordMin &&
      _new.text.length <= AuthLimits.passwordMax;

  bool get _canSubmit =>
      !_busy &&
      _current.text.isNotEmpty &&
      _newValid &&
      _confirm.text == _new.text;

  Future<void> _submit() async {
    if (!_canSubmit) {
      return;
    }
    final l10n = AppLocalizations.of(context);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ref
          .read(accountActionsProvider)
          .changePassword(
            currentPassword: _current.text,
            newPassword: _new.text,
          );
      if (!mounted) {
        return;
      }
      showAppSnackBar(context, l10n.accountPasswordChanged);
      final navigator = Navigator.of(context);
      if (navigator.canPop()) {
        navigator.pop();
      } else {
        _current.clear();
        _new.clear();
        _confirm.clear();
      }
    } on ApiException catch (e) {
      if (!mounted) {
        return;
      }
      setState(() {
        if (e is ProblemException && e.code == 'invalid_password') {
          _current.clear();
          _currentError = problemMessage(l10n, e);
        } else if (e is ProblemException && e.code == 'weak_password') {
          _newError = problemMessage(l10n, e);
        } else {
          _error = e;
        }
      });
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final error = _error;
    return Scaffold(
      key: const ValueKey('password.screen'),
      appBar: AppBar(title: Text(l10n.accountChangePasswordTitle)),
      body: ListView(
        padding: const EdgeInsets.all(CircuifSpacing.lg),
        children: [
          Text(l10n.accountPasswordChangeInfo),
          const SizedBox(height: CircuifSpacing.lg),
          CircuifTextField(
            key: const ValueKey('password.current'),
            controller: _current,
            label: l10n.accountCurrentPasswordLabel,
            isPassword: true,
            autofillHints: const [AutofillHints.password],
            errorText: _currentError,
          ),
          const SizedBox(height: CircuifSpacing.md),
          CircuifTextField(
            key: const ValueKey('password.new'),
            controller: _new,
            label: l10n.accountNewPasswordLabel,
            isPassword: true,
            helperText: l10n.accountPasswordHint,
            autofillHints: const [AutofillHints.newPassword],
            errorText:
                _newError ??
                (_new.text.isNotEmpty && !_newValid
                    ? l10n.accountPasswordLength
                    : null),
          ),
          const SizedBox(height: CircuifSpacing.md),
          CircuifTextField(
            key: const ValueKey('password.confirm'),
            controller: _confirm,
            label: l10n.accountNewPasswordConfirmLabel,
            isPassword: true,
            onSubmitted: (_) => unawaited(_submit()),
            errorText: _confirm.text.isNotEmpty && _confirm.text != _new.text
                ? l10n.accountPasswordMismatch
                : null,
          ),
          if (error != null) ...[
            const SizedBox(height: CircuifSpacing.md),
            Text(
              problemMessage(l10n, error),
              key: const ValueKey('password.error'),
              style: TextStyle(color: Theme.of(context).colorScheme.error),
            ),
          ],
          const SizedBox(height: CircuifSpacing.xl),
          PrimaryButton(
            key: const ValueKey('password.submit'),
            label: l10n.accountChangePasswordTitle,
            isLoading: _busy,
            expand: true,
            onPressed: _canSubmit ? () => unawaited(_submit()) : null,
          ),
        ],
      ),
    );
  }
}
