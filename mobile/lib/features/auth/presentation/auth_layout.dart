/// Shared layout and helpers of the login and register screens.
library;

import 'dart:async';
import 'dart:math';

import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Caustic background with a centred card holding the app name, a subtitle
/// and the form (S02, S03).
class AuthLayout extends StatelessWidget {
  /// Creates the layout.
  const AuthLayout({
    super.key,
    required this.subtitle,
    required this.children,
    this.banner,
  });

  /// Line under the app name.
  final String subtitle;

  /// Optional message above the form (for example why the session ended).
  final Widget? banner;

  /// Form fields and buttons.
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    return Scaffold(
      body: CausticBackground(
        child: SafeArea(
          child: Center(
            child: SingleChildScrollView(
              padding: const EdgeInsets.all(CircuifSpacing.lg),
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 440),
                child: CircuifCard(
                  padding: const EdgeInsets.all(CircuifSpacing.xl),
                  child: AutofillGroup(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(
                          l10n.commonAppName,
                          textAlign: TextAlign.center,
                          style: theme.textTheme.headlineMedium,
                        ),
                        const SizedBox(height: CircuifSpacing.xs),
                        Text(
                          subtitle,
                          textAlign: TextAlign.center,
                          style: theme.textTheme.bodyMedium,
                        ),
                        const SizedBox(height: CircuifSpacing.lg),
                        if (banner != null) ...[
                          banner!,
                          const SizedBox(height: CircuifSpacing.md),
                        ],
                        ...children,
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// An error or notice box inside the auth card.
class AuthMessage extends StatelessWidget {
  /// Creates the message box.
  const AuthMessage({super.key, required this.text, this.isError = true});

  /// The text.
  final String text;

  /// Error colours when true, neutral colours otherwise.
  final bool isError;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return DecoratedBox(
      decoration: BoxDecoration(
        color: isError ? scheme.errorContainer : scheme.secondaryContainer,
        borderRadius: BorderRadius.circular(CircuifRadii.md),
      ),
      child: Padding(
        padding: const EdgeInsets.all(CircuifSpacing.md),
        child: Text(
          text,
          style: TextStyle(
            color: isError
                ? scheme.onErrorContainer
                : scheme.onSecondaryContainer,
          ),
        ),
      ),
    );
  }
}

/// A live countdown after a 429 answer: [secondsLeft] goes down once per
/// second and [onTick] runs after every change (call `setState` there).
final class RateLimitCountdown {
  /// Creates the countdown.
  RateLimitCountdown(this.onTick);

  /// Called after every change.
  final void Function() onTick;

  Timer? _timer;

  /// Seconds until the next attempt is allowed; 0 when free.
  int secondsLeft = 0;

  /// Whether the user must still wait.
  bool get isActive => secondsLeft > 0;

  /// Starts waiting [wait] (at least one second).
  void start(Duration wait) {
    _timer?.cancel();
    secondsLeft = max(1, (wait.inMilliseconds / 1000).ceil());
    onTick();
    _timer = Timer.periodic(const Duration(seconds: 1), (timer) {
      secondsLeft--;
      if (secondsLeft <= 0) {
        secondsLeft = 0;
        timer.cancel();
        _timer = null;
      }
      onTick();
    });
  }

  /// Stops the timer.
  void dispose() {
    _timer?.cancel();
    _timer = null;
  }
}

/// Default wait after a 429 without `Retry-After`.
const Duration defaultRateLimitWait = Duration(seconds: 30);
