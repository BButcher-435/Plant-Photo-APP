/// Tells screens inside the home shell that the shell already shows the
/// device-offline banner.
library;

import 'package:flutter/widgets.dart';

/// Marks a subtree whose surroundings show the offline banner; lists in it
/// do not add their own "refresh failed" banner while [showing].
class OfflineBannerScope extends InheritedWidget {
  /// Creates the scope.
  const OfflineBannerScope({
    super.key,
    required this.showing,
    required super.child,
  });

  /// Whether the offline banner is visible around [child].
  final bool showing;

  /// Whether an ancestor shows the offline banner.
  static bool showingOf(BuildContext context) =>
      context
          .dependOnInheritedWidgetOfExactType<OfflineBannerScope>()
          ?.showing ??
      false;

  @override
  bool updateShouldNotify(OfflineBannerScope oldWidget) =>
      oldWidget.showing != showing;
}
