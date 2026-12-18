import 'package:circuif/app/preferences.dart';
import 'package:circuif/app/router.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// The root widget: router, Turkish localisation, light and dark themes.
class CircuifApp extends ConsumerWidget {
  /// Creates the app.
  const CircuifApp({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return MaterialApp.router(
      debugShowCheckedModeBanner: false,
      onGenerateTitle: (context) => AppLocalizations.of(context).commonAppName,
      routerConfig: ref.watch(routerProvider),
      theme: CircuifTheme.light(),
      darkTheme: CircuifTheme.dark(),
      themeMode: ref.watch(themeModeProvider),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
    );
  }
}
