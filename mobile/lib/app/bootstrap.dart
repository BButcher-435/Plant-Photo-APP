import 'package:circuif/app/app.dart';
import 'package:circuif/app/config_error_app.dart';
import 'package:circuif/app/env.dart';
import 'package:circuif/app/preferences.dart';
import 'package:circuif/design_system/components/caustic_shader.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Starts the app (TASK.md 6.2):
///
/// 1. binding and the Inter font licence (OFL),
/// 2. `Env` validation; a problem shows [ConfigErrorApp] instead,
/// 3. local preferences (theme) and, at the same time, the caustic shader
///    (at most 2 s; the painter fallback is used when it fails),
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

  final (preferences, causticProgram) = await (
    SharedPreferences.getInstance(),
    loadCausticProgram(),
  ).wait;
  runApp(
    ProviderScope(
      overrides: [
        sharedPreferencesProvider.overrideWithValue(preferences),
        causticRuntimeProvider.overrideWithValue(
          CausticRuntime(program: causticProgram, animationAllowed: true),
        ),
      ],
      child: const CircuifApp(),
    ),
  );
}

Stream<LicenseEntry> _fontLicense() async* {
  final text = await rootBundle.loadString('assets/fonts/OFL.txt');
  yield LicenseEntryWithLineBreaks(const ['Inter'], text);
}
