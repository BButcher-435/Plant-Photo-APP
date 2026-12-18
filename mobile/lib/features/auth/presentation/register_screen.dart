/// S03 register.
library;

import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/auth/presentation/auth_layout.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// The register form fields (keys of server field errors).
enum _Field { email, username, displayName, password }

/// S03 register (SCREENS.md S03): client rules first, then the server's
/// field errors under the matching field. An empty display name is not
/// sent.
class RegisterScreen extends ConsumerStatefulWidget {
  /// Creates the register screen.
  const RegisterScreen({super.key});

  @override
  ConsumerState<RegisterScreen> createState() => _RegisterScreenState();
}

class _RegisterScreenState extends ConsumerState<RegisterScreen> {
  static const int _emailMax = 320;

  final _email = TextEditingController();
  final _username = TextEditingController();
  final _displayName = TextEditingController();
  final _password = TextEditingController();
  final _confirm = TextEditingController();
  late final RateLimitCountdown _countdown = RateLimitCountdown(_refresh);

  final Map<_Field, String> _serverErrors = {};
  bool _busy = false;
  Object? _error;

  @override
  void initState() {
    super.initState();
    for (final (field, controller) in [
      (_Field.email, _email),
      (_Field.username, _username),
      (_Field.displayName, _displayName),
      (_Field.password, _password),
      (null, _confirm),
    ]) {
      controller.addListener(() {
        if (field != null) {
          _serverErrors.remove(field);
        }
        _refresh();
      });
    }
  }

  @override
  void dispose() {
    _countdown.dispose();
    for (final c in [_email, _username, _displayName, _password, _confirm]) {
      c.dispose();
    }
    super.dispose();
  }

  void _refresh() {
    if (mounted) {
      setState(() {});
    }
  }

  bool get _emailValid {
    final email = _email.text.trim();
    return email.isNotEmpty && email.length <= _emailMax && email.contains('@');
  }

  bool get _usernameValid {
    final username = _username.text.trim();
    return username.length >= AuthLimits.usernameMin &&
        username.length <= AuthLimits.usernameMax &&
        AuthLimits.usernamePattern.hasMatch(username);
  }

  bool get _displayNameValid =>
      _displayName.text.trim().length <= AuthLimits.displayNameMax;

  bool get _passwordValid =>
      _password.text.length >= AuthLimits.passwordMin &&
      _password.text.length <= AuthLimits.passwordMax;

  bool get _confirmValid => _confirm.text == _password.text;

  bool get _canSubmit =>
      !_busy &&
      !_countdown.isActive &&
      _emailValid &&
      _usernameValid &&
      _displayNameValid &&
      _passwordValid &&
      _confirm.text.isNotEmpty &&
      _confirmValid;

  Future<void> _submit() async {
    if (!_canSubmit) {
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _serverErrors.clear();
    });
    final displayName = _displayName.text.trim();
    try {
      await ref
          .read(sessionControllerProvider.notifier)
          .register(
            RegisterRequest(
              email: _email.text.trim(),
              password: _password.text,
              username: _username.text.trim(),
              displayName: displayName.isEmpty ? null : displayName,
            ),
          );
    } on ApiException catch (e) {
      _fail(e);
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  void _fail(ApiException e) {
    if (!mounted) {
      return;
    }
    final l10n = AppLocalizations.of(context);
    setState(() {
      if (e is! ProblemException) {
        _error = e;
        return;
      }
      switch (e.code) {
        case 'invalid_email' || 'email_taken':
          _serverErrors[_Field.email] = problemMessage(l10n, e);
        case 'username_taken':
          _serverErrors[_Field.username] = problemMessage(l10n, e);
        case 'weak_password':
          _serverErrors[_Field.password] = problemMessage(l10n, e);
        case 'request_validation_failed':
          final fields = {
            for (final error in e.errors)
              ?switch (error.bodyField ?? error.loc.lastOrNull) {
                'email' => _Field.email,
                'username' => _Field.username,
                'display_name' => _Field.displayName,
                'password' => _Field.password,
                _ => null,
              },
          };
          if (fields.isEmpty) {
            _error = e;
          }
          for (final field in fields) {
            _serverErrors[field] = l10n.coreErrorInvalidInput;
          }
        default:
          _error = e;
      }
    });
    if (e is ProblemException && e.status == 429) {
      _countdown.start(e.retryAfter ?? defaultRateLimitWait);
    }
  }

  String? _fieldError(_Field field, String? clientError) =>
      _serverErrors[field] ?? clientError;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final error = _error;
    final errorText = error == null
        ? null
        : error is ProblemException && error.status == 429
        ? rateLimitedMessage(l10n, _countdown.secondsLeft)
        : problemMessage(l10n, error);
    return AuthLayout(
      subtitle: l10n.accountRegisterSubtitle,
      children: [
        CircuifTextField(
          key: const ValueKey('register.email'),
          controller: _email,
          label: l10n.commonEmailLabel,
          keyboardType: TextInputType.emailAddress,
          textInputAction: TextInputAction.next,
          autofillHints: const [AutofillHints.email],
          errorText: _fieldError(
            _Field.email,
            _email.text.trim().isNotEmpty && !_emailValid
                ? l10n.accountEmailInvalid
                : null,
          ),
        ),
        const SizedBox(height: CircuifSpacing.md),
        CircuifTextField(
          key: const ValueKey('register.username'),
          controller: _username,
          label: l10n.accountUsernameLabel,
          helperText: l10n.accountUsernameHelp,
          textInputAction: TextInputAction.next,
          autofillHints: const [AutofillHints.newUsername],
          errorText: _fieldError(
            _Field.username,
            _username.text.isNotEmpty && !_usernameValid
                ? l10n.accountUsernameInvalid
                : null,
          ),
        ),
        const SizedBox(height: CircuifSpacing.md),
        CircuifTextField(
          key: const ValueKey('register.displayName'),
          controller: _displayName,
          label: l10n.accountDisplayNameOptionalLabel,
          textInputAction: TextInputAction.next,
          autofillHints: const [AutofillHints.name],
          errorText: _fieldError(
            _Field.displayName,
            _displayNameValid ? null : l10n.accountDisplayNameTooLong,
          ),
        ),
        const SizedBox(height: CircuifSpacing.md),
        CircuifTextField(
          key: const ValueKey('register.password'),
          controller: _password,
          label: l10n.commonPasswordLabel,
          isPassword: true,
          helperText: l10n.accountPasswordHint,
          textInputAction: TextInputAction.next,
          autofillHints: const [AutofillHints.newPassword],
          errorText: _fieldError(
            _Field.password,
            _password.text.isNotEmpty && !_passwordValid
                ? l10n.accountPasswordLength
                : null,
          ),
        ),
        const SizedBox(height: CircuifSpacing.md),
        CircuifTextField(
          key: const ValueKey('register.passwordConfirm'),
          controller: _confirm,
          label: l10n.accountPasswordConfirmLabel,
          isPassword: true,
          textInputAction: TextInputAction.done,
          onSubmitted: (_) => unawaited(_submit()),
          errorText: _confirm.text.isNotEmpty && !_confirmValid
              ? l10n.accountPasswordMismatch
              : null,
        ),
        if (errorText != null) ...[
          const SizedBox(height: CircuifSpacing.md),
          AuthMessage(key: const ValueKey('register.error'), text: errorText),
        ],
        const SizedBox(height: CircuifSpacing.xl),
        PrimaryButton(
          key: const ValueKey('register.submit'),
          label: l10n.commonRegisterTitle,
          isLoading: _busy,
          expand: true,
          onPressed: _canSubmit ? () => unawaited(_submit()) : null,
        ),
        const SizedBox(height: CircuifSpacing.sm),
        TertiaryButton(
          key: const ValueKey('register.toLogin'),
          label: l10n.accountRegisterToLogin,
          onPressed: _busy ? null : () => context.go(AppRoutes.login),
        ),
      ],
    );
  }
}
