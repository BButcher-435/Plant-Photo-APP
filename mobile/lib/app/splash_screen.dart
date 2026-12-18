import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// Builds the Turkish message for a failed session restore; [SplashScreen]
/// uses `problemMessage` of the core layer when none is given.
typedef RestoreErrorText = String Function(BuildContext context, Object error);

/// S01 splash: shown while `SessionController` restores the session. The
/// router leaves it as soon as the state is signed in or signed out.
///
/// When restoring fails but the stored session is kept (offline, server
/// error), shows the error and `Key('splash.retry')`.
class SplashScreen extends ConsumerWidget {
  /// Creates the splash screen.
  const SplashScreen({super.key, this.errorText});

  /// Optional mapping of the restore error to a message.
  final RestoreErrorText? errorText;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final session = ref.watch(sessionControllerProvider);
    final error = session is SessionUnknown ? session.restoreError : null;
    final text = Theme.of(context).textTheme;
    return Scaffold(
      body: CausticBackground(
        child: SafeArea(
          child: Center(
            child: Padding(
              padding: const EdgeInsets.all(CircuifSpacing.xxl),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(
                    Icons.eco_rounded,
                    size: 64,
                    color: Theme.of(context).colorScheme.primary,
                  ),
                  const SizedBox(height: CircuifSpacing.lg),
                  Text(l10n.commonAppName, style: text.headlineMedium),
                  const SizedBox(height: CircuifSpacing.xxl),
                  if (error == null) ...[
                    const CircularProgressIndicator(
                      key: ValueKey('splash.loading'),
                    ),
                    const SizedBox(height: CircuifSpacing.md),
                    Text(l10n.commonSplashRestoring, style: text.bodyMedium),
                  ] else ...[
                    Text(
                      errorText?.call(context, error) ??
                          problemMessage(l10n, error),
                      key: const ValueKey('splash.error'),
                      textAlign: TextAlign.center,
                      style: text.bodyMedium,
                    ),
                    const SizedBox(height: CircuifSpacing.lg),
                    PrimaryButton(
                      key: const ValueKey('splash.retry'),
                      label: l10n.commonRetry,
                      icon: Icons.refresh_rounded,
                      onPressed: () => ref
                          .read(sessionControllerProvider.notifier)
                          .restore(),
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
