import 'package:circuif/design_system/tokens.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Shows a confirmation dialog and resolves to `true` only when the user
/// taps the confirm button.
///
/// [destructive] colours the confirm button with the error colour.
Future<bool> showConfirmDialog(
  BuildContext context, {
  String? title,
  required String message,
  String? confirmLabel,
  String? cancelLabel,
  bool destructive = false,
}) async {
  final l10n = AppLocalizations.of(context);
  final result = await showDialog<bool>(
    context: context,
    builder: (context) {
      final scheme = Theme.of(context).colorScheme;
      return AlertDialog(
        title: Text(title ?? l10n.commonConfirmTitle),
        content: Text(message),
        actions: [
          TextButton(
            key: const ValueKey('dialog.cancel'),
            onPressed: () => Navigator.of(context).pop(false),
            child: Text(cancelLabel ?? l10n.commonCancel),
          ),
          FilledButton(
            key: const ValueKey('dialog.confirm'),
            style: destructive
                ? FilledButton.styleFrom(
                    backgroundColor: scheme.error,
                    foregroundColor: scheme.onError,
                  )
                : null,
            onPressed: () => Navigator.of(context).pop(true),
            child: Text(confirmLabel ?? l10n.commonOk),
          ),
        ],
      );
    },
  );
  return result ?? false;
}

/// Shows a modal bottom sheet with the design system's shape, a drag handle,
/// safe-area padding and keyboard insets.
Future<T?> showCircuifBottomSheet<T>(
  BuildContext context, {
  required WidgetBuilder builder,
  bool isScrollControlled = true,
}) {
  return showModalBottomSheet<T>(
    context: context,
    isScrollControlled: isScrollControlled,
    useSafeArea: true,
    builder: (context) => Padding(
      padding: EdgeInsets.only(
        bottom: MediaQuery.viewInsetsOf(context).bottom,
        left: CircuifSpacing.lg,
        right: CircuifSpacing.lg,
      ),
      child: builder(context),
    ),
  );
}

/// Shows a floating snackbar with [message] (replacing the current one).
///
/// [isError] uses the error container colours.
void showAppSnackBar(
  BuildContext context,
  String message, {
  String? actionLabel,
  VoidCallback? onAction,
  bool isError = false,
}) {
  final messenger = ScaffoldMessenger.maybeOf(context);
  if (messenger == null) {
    return;
  }
  final scheme = Theme.of(context).colorScheme;
  messenger
    ..hideCurrentSnackBar()
    ..showSnackBar(
      SnackBar(
        content: Text(
          message,
          style: isError ? TextStyle(color: scheme.onErrorContainer) : null,
        ),
        backgroundColor: isError ? scheme.errorContainer : null,
        action: actionLabel != null && onAction != null
            ? SnackBarAction(label: actionLabel, onPressed: onAction)
            : null,
      ),
    );
}
