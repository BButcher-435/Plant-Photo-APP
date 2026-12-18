import 'package:circuif/app/app.dart';
import 'package:circuif/app/config_error_app.dart';
import 'package:circuif/app/env.dart';
import 'package:circuif/app/preferences.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Starts the app (TASK.md 6.2):
///
/// 1. binding and the Inter font licence (OFL),
/// 2. `Env` validation; a problem shows [ConfigErrorApp] instead,
/// 3. local preferences (theme),
/// 4. `runApp` with the provider scope; the router shows the splash screen
///    while the session is restored.
Future<void> bootstrap() async {
  WidgetsFlutterBinding.ensureInitialized();
  LicenseRegistry.addLicense(_fontLicense);

  final problem = Env.validate();
  if (problem != null) {
    runApp(ConfigErrorApp(problem: problem));
    return;
  }

  final preferences = await SharedPreferences.getInstance();
  runApp(
    ProviderScope(
      overrides: [sharedPreferencesProvider.overrideWithValue(preferences)],
      child: const CircuifApp(),
    ),
  );
}

Stream<LicenseEntry> _fontLicense() async* {
  final text = await rootBundle.loadString('assets/fonts/OFL.txt');
  yield LicenseEntryWithLineBreaks(const ['Inter'], text);
}
