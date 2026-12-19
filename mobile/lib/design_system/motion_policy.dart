/// Reduced motion (DESIGN_SYSTEM.md 9.3): the platform flag combined with
/// the in-app "Hareketi azalt" setting.
library;

import 'package:material_ui/material_ui.dart';

/// The in-app "Hareketi azalt" setting.
enum ReduceMotion {
  /// Follow the platform flag only (default).
  system,

  /// Always reduce motion.
  on,

  /// Add no reduction of the app's own; the platform flag still applies
  /// ("Kapalı" never forces motion on).
  off;

  /// The stored value for [name]; unknown or missing values are [system].
  static ReduceMotion fromName(String? name) => ReduceMotion.values.firstWhere(
    (value) => value.name == name,
    orElse: () => ReduceMotion.system,
  );
}

/// Route transition under reduced motion: fade 150 ms (DESIGN_SYSTEM.md
/// 9.3), no slide or zoom.
const Duration reducedMotionRouteDuration = Duration(milliseconds: 150);

/// Whether motion is reduced for the context below a [MotionPolicyScope].
@immutable
final class MotionPolicy {
  /// Creates a policy.
  const MotionPolicy({required this.reduced});

  /// Reduced motion is on: decorative movement stops, route transitions
  /// become a short fade, indicators switch instantly.
  final bool reduced;

  /// The policy of [context]: the platform "remove animations" flag, which
  /// [MotionPolicyScope] also sets when the in-app setting is "Açık".
  static MotionPolicy of(BuildContext context) => MotionPolicy(
    reduced: MediaQuery.maybeDisableAnimationsOf(context) ?? false,
  );

  /// Reduced when the platform asks for it OR the setting is
  /// [ReduceMotion.on]; [ReduceMotion.off] never overrides the platform.
  static bool resolve({
    required bool platformReduced,
    required ReduceMotion setting,
  }) => platformReduced || setting == ReduceMotion.on;

  /// [normal] when motion is allowed, otherwise zero (instant switch).
  Duration duration(Duration normal) => reduced ? Duration.zero : normal;
}

/// Page transition used while motion is reduced: a fade over
/// [reducedMotionRouteDuration].
class ReducedMotionPageTransitionsBuilder extends PageTransitionsBuilder {
  /// Creates the builder.
  const ReducedMotionPageTransitionsBuilder();

  @override
  Duration get transitionDuration => reducedMotionRouteDuration;

  @override
  Widget buildTransitions<T>(
    PageRoute<T> route,
    BuildContext context,
    Animation<double> animation,
    Animation<double> secondaryAnimation,
    Widget child,
  ) => FadeTransition(
    opacity: CurvedAnimation(parent: animation, curve: Curves.easeOut),
    child: child,
  );
}

/// Page transitions of every platform while motion is reduced.
const PageTransitionsTheme reducedMotionPageTransitions = PageTransitionsTheme(
  builders: {
    TargetPlatform.android: ReducedMotionPageTransitionsBuilder(),
    TargetPlatform.iOS: ReducedMotionPageTransitionsBuilder(),
    TargetPlatform.linux: ReducedMotionPageTransitionsBuilder(),
    TargetPlatform.macOS: ReducedMotionPageTransitionsBuilder(),
    TargetPlatform.windows: ReducedMotionPageTransitionsBuilder(),
    TargetPlatform.fuchsia: ReducedMotionPageTransitionsBuilder(),
  },
);

/// Applies the in-app [setting] to everything below it (put it in
/// `MaterialApp.builder`, above the navigator).
///
/// When motion is reduced, by the platform or by [setting], it sets
/// `MediaQuery.disableAnimations` (so [MotionPolicy.of] and widgets that
/// honour the flag see it) and switches route transitions to
/// [reducedMotionPageTransitions].
class MotionPolicyScope extends StatelessWidget {
  /// Creates the scope.
  const MotionPolicyScope({
    super.key,
    required this.setting,
    required this.child,
  });

  /// The in-app "Hareketi azalt" value.
  final ReduceMotion setting;

  /// The app below the scope.
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final media = MediaQuery.of(context);
    final reduced = MotionPolicy.resolve(
      platformReduced: media.disableAnimations,
      setting: setting,
    );
    final theme = Theme.of(context);
    // The widget shape stays the same for both values so switching the
    // setting does not rebuild the navigator below from scratch.
    return MediaQuery(
      data: reduced && !media.disableAnimations
          ? media.copyWith(disableAnimations: true)
          : media,
      child: Theme(
        data: reduced
            ? theme.copyWith(pageTransitionsTheme: reducedMotionPageTransitions)
            : theme,
        child: child,
      ),
    );
  }
}
