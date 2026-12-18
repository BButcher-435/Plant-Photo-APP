/// S02 login, with the frozen-account and banned-account flows.
library;

import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/auth/presentation/auth_layout.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// S02 login (SCREENS.md S02).
///
/// - Submit is disabled while a field is empty, a request runs or a 429
///   countdown is active.
/// - 401 `invalid_credentials` clears the password.
/// - 403 `account_frozen` offers "Hesabı yeniden etkinleştir"
///   (`POST /auth/reactivate`); 403 `account_banned` explains and stays.
/// - The reason of a forced sign-out is shown above the form.
class LoginScreen extends ConsumerStatefulWidget {
  /// Creates the login screen.
  const LoginScreen({super.key});

  @override
  ConsumerState<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends ConsumerState<LoginScreen> {
  static const int _emailMax = 320;
  static const int _passwordMax = 1024;

  final _email = TextEditingController();
  final _password = TextEditingController();
  late final RateLimitCountdown _countdown = RateLimitCountdown(_refresh);
  bool _busy = false;
  Object? _error;

  @override
  void initState() {
    super.initState();
    _email.addListener(_refresh);
    _password.addListener(_refresh);
  }

  @override
  void dispose() {
    _countdown.dispose();
    _email.dispose();
    _password.dispose();
    super.dispose();
  }

  void _refresh() {
    if (mounted) {
      setState(() {});
    }
  }

  bool get _canSubmit {
    final email = _email.text.trim();
    final password = _password.text;
    return !_busy &&
        !_countdown.isActive &&
        email.isNotEmpty &&
        email.length <= _emailMax &&
        password.isNotEmpty &&
        password.length <= _passwordMax;
  }

  Future<void> _submit() async {
    if (!_canSubmit) {
      return;
    }
    final email = _email.text.trim();
    final password = _password.text;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ref
          .read(sessionControllerProvider.notifier)
          .signIn(email, password);
    } on AccountFrozenException {
      if (mounted) {
        setState(() => _busy = false);
        await _offerReactivation(email, password);
      }
    } on ApiException catch (e) {
      _fail(e);
    } finally {
      if (mounted && _busy) {
        setState(() => _busy = false);
      }
    }
  }

  void _fail(ApiException e) {
    if (!mounted) {
      return;
    }
    setState(() {
      _error = e;
      if (e is ProblemException && e.code == 'invalid_credentials') {
        _password.clear();
      }
    });
    if (e is ProblemException && e.status == 429) {
      _countdown.start(e.retryAfter ?? defaultRateLimitWait);
    }
  }

  Future<void> _offerReactivation(String email, String password) async {
    final l10n = AppLocalizations.of(context);
    final reactivate = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        key: const ValueKey('login.frozenDialog'),
        title: Text(l10n.accountFrozenTitle),
        content: Text(l10n.accountFrozenMessage),
        actions: [
          TextButton(
            key: const ValueKey('login.frozenDialog.cancel'),
            onPressed: () => Navigator.of(context).pop(false),
            child: Text(l10n.commonCancel),
          ),
          FilledButton(
            key: const ValueKey('login.reactivate'),
            onPressed: () => Navigator.of(context).pop(true),
            child: Text(l10n.accountFrozenReactivate),
          ),
        ],
      ),
    );
    if (reactivate != true || !mounted) {
      if (mounted) {
        setState(
          () => _error = const ProblemException(
            status: 403,
            code: 'account_frozen',
          ),
        );
      }
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    final messenger = ScaffoldMessenger.maybeOf(context);
    try {
      await ref
          .read(sessionControllerProvider.notifier)
          .reactivate(email, password);
      messenger?.showSnackBar(SnackBar(content: Text(l10n.accountReactivated)));
    } on ApiException catch (e) {
      _fail(e);
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  String? _errorText(AppLocalizations l10n) {
    final error = _error;
    if (error == null) {
      return null;
    }
    if (error is AccountBannedException) {
      return l10n.accountLoginBanned;
    }
    if (error is ProblemException) {
      if (error.code == 'account_banned') {
        return l10n.accountLoginBanned;
      }
      if (error.status == 429) {
        return rateLimitedMessage(l10n, _countdown.secondsLeft);
      }
    }
    return problemMessage(l10n, error);
  }

  String? _reasonText(AppLocalizations l10n, SessionState session) {
    if (session is! SessionSignedOut) {
      return null;
    }
    return switch (session.reason) {
      SignOutReason.none => null,
      SignOutReason.sessionEnded => l10n.coreSessionEnded,
      SignOutReason.sessionEndedSecurity => l10n.coreSessionEndedSecurity,
      SignOutReason.accountClosed => l10n.coreAccountClosed,
    };
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final reason = _reasonText(l10n, ref.watch(sessionControllerProvider));
    final error = _errorText(l10n);
    return AuthLayout(
      subtitle: l10n.accountLoginSubtitle,
      banner: reason == null || error != null
          ? null
          : AuthMessage(
              key: const ValueKey('login.reason'),
              text: reason,
              isError: false,
            ),
      children: [
        CircuifTextField(
          key: const ValueKey('login.email'),
          controller: _email,
          label: l10n.commonEmailLabel,
          keyboardType: TextInputType.emailAddress,
          textInputAction: TextInputAction.next,
          autofillHints: const [AutofillHints.email],
        ),
        const SizedBox(height: CircuifSpacing.md),
        CircuifTextField(
          key: const ValueKey('login.password'),
          controller: _password,
          label: l10n.commonPasswordLabel,
          isPassword: true,
          textInputAction: TextInputAction.done,
          autofillHints: const [AutofillHints.password],
          onSubmitted: (_) => unawaited(_submit()),
        ),
        if (error != null) ...[
          const SizedBox(height: CircuifSpacing.md),
          AuthMessage(key: const ValueKey('login.error'), text: error),
        ],
        const SizedBox(height: CircuifSpacing.xl),
        PrimaryButton(
          key: const ValueKey('login.submit'),
          label: l10n.commonLoginTitle,
          isLoading: _busy,
          expand: true,
          onPressed: _canSubmit ? () => unawaited(_submit()) : null,
        ),
        const SizedBox(height: CircuifSpacing.sm),
        TertiaryButton(
          key: const ValueKey('login.toRegister'),
          label: l10n.accountLoginToRegister,
          onPressed: _busy ? null : () => context.go(AppRoutes.register),
        ),
      ],
    );
  }
}
