/// The progress mark of a background upload on the "Ekle" tab.
library;

import 'package:circuif/features/upload/application/upload_activity.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// Wraps the tab icon [child] in a small progress ring while an
/// observation is being sent, or marks it with an error dot when the
/// submission stopped at an error. Keys: `nav.capture.progress`,
/// `nav.capture.failed`.
class UploadTabIcon extends ConsumerWidget {
  /// Creates the icon.
  const UploadTabIcon({super.key, required this.child});

  /// The tab icon.
  final Widget child;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final activity = ref.watch(uploadActivityProvider);
    if (activity == null) {
      return child;
    }
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    if (activity.failed) {
      return Semantics(
        label: l10n.uploadFailedSemantics,
        child: Stack(
          clipBehavior: Clip.none,
          children: [
            child,
            PositionedDirectional(
              top: -2,
              end: -2,
              child: Container(
                key: const ValueKey('nav.capture.failed'),
                width: 10,
                height: 10,
                decoration: BoxDecoration(
                  color: scheme.error,
                  shape: BoxShape.circle,
                  border: Border.all(color: scheme.surface, width: 1.5),
                ),
              ),
            ),
          ],
        ),
      );
    }
    final progress = activity.progress;
    return Semantics(
      label: progress == null
          ? l10n.uploadBusySemantics
          : l10n.uploadInProgressSemantics((progress * 100).round()),
      child: SizedBox(
        width: 30,
        height: 30,
        child: Stack(
          alignment: Alignment.center,
          children: [
            SizedBox.expand(
              child: CircularProgressIndicator(
                key: const ValueKey('nav.capture.progress'),
                value: progress,
                strokeWidth: 2.5,
              ),
            ),
            IconTheme.merge(data: const IconThemeData(size: 18), child: child),
          ],
        ),
      ),
    );
  }
}
