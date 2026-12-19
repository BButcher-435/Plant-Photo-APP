/// Small building blocks of the settings and account screens.
library;

import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// A section title in a settings list.
class SettingsSectionHeader extends StatelessWidget {
  /// Creates the header.
  const SettingsSectionHeader(this.title, {super.key});

  /// The title.
  final String title;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.fromLTRB(
        CircuifSpacing.lg,
        CircuifSpacing.xl,
        CircuifSpacing.lg,
        CircuifSpacing.xs,
      ),
      child: Text(
        title,
        style: theme.textTheme.titleSmall?.copyWith(
          color: theme.colorScheme.primary,
        ),
      ),
    );
  }
}

/// A small explanation text under a settings group.
class SettingsHelpText extends StatelessWidget {
  /// Creates the text.
  const SettingsHelpText(this.text, {super.key});

  /// The text.
  final String text;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(
      horizontal: CircuifSpacing.lg,
      vertical: CircuifSpacing.xs,
    ),
    child: Text(text, style: Theme.of(context).textTheme.bodySmall),
  );
}

/// One option of a single-choice group: a row with a check mark when
/// [selected].
class SettingsChoiceTile extends StatelessWidget {
  /// Creates the tile.
  const SettingsChoiceTile({
    super.key,
    required this.label,
    required this.selected,
    required this.onTap,
    this.subtitle,
  });

  /// The option text.
  final String label;

  /// Optional explanation.
  final String? subtitle;

  /// Whether this option is the current value.
  final bool selected;

  /// Selects the option; `null` disables the row.
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) => ListTile(
    title: Text(label),
    subtitle: subtitle == null ? null : Text(subtitle!),
    selected: selected,
    enabled: onTap != null,
    trailing: selected ? const Icon(Icons.check_rounded) : null,
    onTap: selected ? null : onTap,
  );
}

/// Shows the Turkish message of a failed change in a snackbar.
void showSaveFailed(BuildContext context, Object error) {
  final l10n = AppLocalizations.of(context);
  showAppSnackBar(
    context,
    l10n.accountSaveFailed(problemMessage(l10n, error)),
    isError: true,
  );
}

/// Loading and error states of a settings screen that loads one document
/// (SCREENS.md C1, C2): `'<prefix>.loading'`, `'<prefix>.error'`,
/// `'<prefix>.error.retry'`.
Widget settingsLoadState({
  required BuildContext context,
  required String keyPrefix,
  required Object? error,
  required VoidCallback onRetry,
}) {
  if (error == null) {
    return LoadingView(key: ValueKey('$keyPrefix.loading'));
  }
  return ErrorView(
    key: ValueKey('$keyPrefix.error'),
    message: problemMessage(AppLocalizations.of(context), error),
    retryKey: ValueKey('$keyPrefix.error.retry'),
    onRetry: isRetryable(error) ? onRetry : null,
  );
}
