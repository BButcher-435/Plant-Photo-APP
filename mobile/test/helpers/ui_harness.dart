import 'package:circuif/design_system/theme.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:material_ui/material_ui.dart';

/// Wraps [child] in a Turkish-localised `MaterialApp` with the Circuif theme
/// (light by default) and a `ProviderScope` with [overrides].
///
/// For widget tests of single screens and components.
Widget localizedTestApp(
  Widget child, {
  bool dark = false,
  List<Override> overrides = const [],
}) {
  return ProviderScope(
    overrides: overrides,
    child: MaterialApp(
      theme: dark ? CircuifTheme.dark() : CircuifTheme.light(),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: child,
    ),
  );
}
