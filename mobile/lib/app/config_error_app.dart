import 'package:circuif/app/env.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Full-screen configuration error shown instead of the app when
/// `Env.validate()` reports a problem (TASK.md 5). No crash, no requests.
class ConfigErrorApp extends StatelessWidget {
  /// Creates the error app for [problem].
  const ConfigErrorApp({super.key, required this.problem});

  /// The detected configuration problem.
  final EnvProblem problem;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      theme: CircuifTheme.light(),
      darkTheme: CircuifTheme.dark(),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: const _ConfigErrorScreen(),
    );
  }
}

class _ConfigErrorScreen extends StatelessWidget {
  const _ConfigErrorScreen();

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Scaffold(
      key: const ValueKey('configError'),
      body: SafeArea(
        child: ErrorView(
          title: l10n.commonConfigErrorTitle,
          message: l10n.commonConfigErrorMessage,
        ),
      ),
    );
  }
}
