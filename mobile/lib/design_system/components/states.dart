import 'package:circuif/design_system/components/buttons.dart';
import 'package:circuif/design_system/components/caustic_background.dart';
import 'package:circuif/design_system/tokens.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Centered loading indicator (SCREENS.md C1). Give it the screen's
/// `'<screen>.loading'` key.
class LoadingView extends StatelessWidget {
  /// Creates a loading view.
  const LoadingView({super.key});

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Semantics(
        label: AppLocalizations.of(context).commonLoading,
        child: const CircularProgressIndicator(),
      ),
    );
  }
}

/// Empty state with a `CausticOrb` around [icon], title, message and
/// optional action (DESIGN_SYSTEM.md 7.12).
class EmptyView extends StatelessWidget {
  /// Creates an empty state; texts default to the common ARB texts.
  const EmptyView({
    super.key,
    this.icon = Icons.eco_rounded,
    this.title,
    this.message,
    this.actionLabel,
    this.onAction,
  });

  final IconData icon;
  final String? title;
  final String? message;
  final String? actionLabel;
  final VoidCallback? onAction;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return _StateLayout(
      illustration: CausticOrb(icon: icon),
      title: title ?? l10n.commonEmptyTitle,
      message: message ?? l10n.commonEmptyMessage,
      action: actionLabel != null && onAction != null
          ? PrimaryButton(label: actionLabel!, onPressed: onAction)
          : null,
    );
  }
}

/// First-load error state with a retry button (SCREENS.md C2).
///
/// [message] is the Turkish problem message; [retryKey] should be
/// `'<screen>.error.retry'`.
class ErrorView extends StatelessWidget {
  /// Creates an error state.
  const ErrorView({
    super.key,
    required this.message,
    this.onRetry,
    this.retryKey,
    this.title,
    this.retryEnabled = true,
  });

  final String message;
  final VoidCallback? onRetry;
  final Key? retryKey;
  final String? title;

  /// `false` shows the retry button disabled (a 429 wait is running).
  final bool retryEnabled;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return _StateLayout(
      illustration: Icon(
        Icons.cloud_off_rounded,
        size: 48,
        color: Theme.of(context).colorScheme.error,
      ),
      title: title ?? l10n.commonErrorTitle,
      message: message,
      action: onRetry == null
          ? null
          : SecondaryButton(
              key: retryKey,
              label: l10n.commonRetry,
              icon: Icons.refresh_rounded,
              onPressed: retryEnabled ? onRetry : null,
            ),
    );
  }
}

class _StateLayout extends StatelessWidget {
  const _StateLayout({
    required this.illustration,
    required this.title,
    required this.message,
    required this.action,
  });

  final Widget illustration;
  final String title;
  final String message;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    final colors = CircuifColors.of(context);
    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(CircuifSpacing.xxl),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 420),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              illustration,
              const SizedBox(height: CircuifSpacing.lg),
              Text(title, style: text.titleMedium, textAlign: TextAlign.center),
              const SizedBox(height: CircuifSpacing.sm),
              Text(
                message,
                style: text.bodyMedium?.copyWith(color: colors.textSecondary),
                textAlign: TextAlign.center,
              ),
              if (action != null) ...[
                const SizedBox(height: CircuifSpacing.xl),
                action!,
              ],
            ],
          ),
        ),
      ),
    );
  }
}

/// Compact error row with a retry button, used below a list when the next
/// page fails (DESIGN_SYSTEM.md 7.12).
class InlineErrorRow extends StatelessWidget {
  /// Creates an inline error row.
  const InlineErrorRow({
    super.key,
    required this.message,
    required this.onRetry,
    this.retryKey,
    this.retryEnabled = true,
  });

  final String message;
  final VoidCallback onRetry;
  final Key? retryKey;

  /// `false` shows the retry button disabled (a 429 wait is running).
  final bool retryEnabled;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.symmetric(
        horizontal: CircuifSpacing.lg,
        vertical: CircuifSpacing.sm,
      ),
      child: Row(
        children: [
          Icon(Icons.error_outline_rounded, color: scheme.error),
          const SizedBox(width: CircuifSpacing.md),
          Expanded(
            child: Text(message, style: Theme.of(context).textTheme.bodySmall),
          ),
          TertiaryButton(
            key: retryKey,
            label: AppLocalizations.of(context).commonRetry,
            onPressed: retryEnabled ? onRetry : null,
          ),
        ],
      ),
    );
  }
}

/// Banner shown when a refresh failed but older data is still visible
/// (SCREENS.md C3). Key: `offline.banner`.
class OfflineBanner extends StatelessWidget {
  /// Creates the offline banner.
  const OfflineBanner({super.key = const ValueKey('offline.banner')});

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return ColoredBox(
      color: scheme.errorContainer,
      child: Padding(
        padding: const EdgeInsets.symmetric(
          horizontal: CircuifSpacing.lg,
          vertical: CircuifSpacing.sm,
        ),
        child: Row(
          children: [
            Icon(Icons.wifi_off_rounded, color: scheme.onErrorContainer),
            const SizedBox(width: CircuifSpacing.md),
            Expanded(
              child: Text(
                AppLocalizations.of(context).commonOfflineBanner,
                style: Theme.of(context).textTheme.bodySmall
                    ?.copyWith(color: scheme.onErrorContainer),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
