/// S25 app settings: local preferences (theme, reduced motion), privacy
/// information, licences, about, and the fake-server panel in fake mode.
library;

import 'dart:async';

import 'package:circuif/app/env.dart';
import 'package:circuif/app/preferences.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/settings/presentation/settings_widgets.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// The app version shown in "Hakkında" (matches `pubspec.yaml`).
const String appVersion = '1.0.0';

/// The latency choices of the fake-server panel in milliseconds.
const List<int> fakeLatencyChoices = [0, 250, 1000, 2000];

/// S25 app settings (`AppRoutes.appSettings`, key prefix `appSettings`).
/// Nothing here talks to the API.
class AppSettingsScreen extends ConsumerWidget {
  /// Creates the screen. [showFakePanel] defaults to fake mode.
  const AppSettingsScreen({super.key, this.showFakePanel = Env.useFakeApi});

  /// Whether the fake-server panel is shown (only in fake mode).
  final bool showFakePanel;

  void _showPrivacyInfo(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    unawaited(
      showCircuifBottomSheet<void>(
        context,
        builder: (context) => SingleChildScrollView(
          key: const ValueKey('appSettings.privacyText'),
          padding: const EdgeInsets.symmetric(vertical: CircuifSpacing.lg),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                l10n.accountAppPrivacyTitle,
                style: Theme.of(context).textTheme.titleLarge,
              ),
              const SizedBox(height: CircuifSpacing.md),
              Text(l10n.accountAppPrivacyText),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final mode = ref.watch(themeModeProvider);
    return Scaffold(
      key: const ValueKey('appSettings.screen'),
      appBar: AppBar(title: Text(l10n.accountAppSettingsTitle)),
      body: ListView(
        children: [
          SettingsSectionHeader(l10n.accountThemeTitle),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.lg),
            child: SegmentedButton<ThemeMode>(
              key: const ValueKey('appSettings.theme'),
              segments: [
                ButtonSegment(
                  value: ThemeMode.system,
                  label: Text(l10n.accountThemeSystem),
                ),
                ButtonSegment(
                  value: ThemeMode.light,
                  label: Text(l10n.accountThemeLight),
                ),
                ButtonSegment(
                  value: ThemeMode.dark,
                  label: Text(l10n.accountThemeDark),
                ),
              ],
              selected: {mode},
              onSelectionChanged: (selection) => unawaited(
                ref
                    .read(themeModeProvider.notifier)
                    .setThemeMode(selection.first),
              ),
            ),
          ),
          const SizedBox(height: CircuifSpacing.md),
          const _MotionSetting(),
          const SizedBox(height: CircuifSpacing.md),
          const Divider(),
          ListTile(
            key: const ValueKey('appSettings.privacy'),
            leading: const Icon(Icons.location_off_outlined),
            title: Text(l10n.accountAppPrivacyTitle),
            trailing: const Icon(Icons.chevron_right_rounded),
            onTap: () => _showPrivacyInfo(context),
          ),
          ListTile(
            key: const ValueKey('appSettings.licenses'),
            leading: const Icon(Icons.description_outlined),
            title: Text(l10n.accountLicenses),
            trailing: const Icon(Icons.chevron_right_rounded),
            onTap: () => showLicensePage(
              context: context,
              applicationName: l10n.commonAppName,
              applicationVersion: appVersion,
            ),
          ),
          ListTile(
            key: const ValueKey('appSettings.about'),
            leading: const Icon(Icons.info_outline_rounded),
            title: Text(l10n.accountAbout),
            subtitle: const Text(appVersion),
            onTap: () => showAboutDialog(
              context: context,
              applicationName: l10n.commonAppName,
              applicationVersion: appVersion,
              children: [Text(l10n.accountAboutText)],
            ),
          ),
          if (showFakePanel) const _FakeServerPanel(),
          const SizedBox(height: CircuifSpacing.xxl),
        ],
      ),
    );
  }
}

/// "Hareketi azalt" (`appSettings.motion`): Sistem / Açık / Kapalı, stored
/// on the device and applied app-wide by `MotionPolicyScope`
/// (DESIGN_SYSTEM.md 9.3).
class _MotionSetting extends ConsumerWidget {
  const _MotionSetting();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final setting = ref.watch(reduceMotionProvider);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SettingsSectionHeader(l10n.accountMotionTitle),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.lg),
          child: SegmentedButton<ReduceMotion>(
            key: const ValueKey('appSettings.motion'),
            segments: [
              ButtonSegment(
                value: ReduceMotion.system,
                label: Text(l10n.accountMotionSystem),
              ),
              ButtonSegment(
                value: ReduceMotion.on,
                label: Text(l10n.accountMotionOn),
              ),
              ButtonSegment(
                value: ReduceMotion.off,
                label: Text(l10n.accountMotionOff),
              ),
            ],
            selected: {setting},
            onSelectionChanged: (selection) => unawaited(
              ref
                  .read(reduceMotionProvider.notifier)
                  .setReduceMotion(selection.first),
            ),
          ),
        ),
        SettingsHelpText(l10n.accountMotionHint),
      ],
    );
  }
}

/// TASK.md 6.6 fake-server panel: offline simulation, latency, re-seed.
class _FakeServerPanel extends ConsumerStatefulWidget {
  const _FakeServerPanel();

  @override
  ConsumerState<_FakeServerPanel> createState() => _FakeServerPanelState();
}

class _FakeServerPanelState extends ConsumerState<_FakeServerPanel> {
  Future<void> _reset() async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await showConfirmDialog(
      context,
      message: l10n.accountFakeResetConfirm,
      confirmLabel: l10n.accountFakeReset,
      destructive: true,
    );
    if (!confirmed || !mounted) {
      return;
    }
    ref.read(fakeBackendProvider).reseed();
    await ref
        .read(sessionControllerProvider.notifier)
        .endSessionLocally(reason: SignOutReason.none);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final backend = ref.watch(fakeBackendProvider);
    final latencyMs = backend.latency.inMilliseconds;
    return Column(
      key: const ValueKey('appSettings.fake'),
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Divider(),
        SettingsSectionHeader(l10n.accountFakePanelTitle),
        SettingsHelpText(l10n.accountFakePanelHint),
        SwitchListTile(
          key: const ValueKey('appSettings.fake.offline'),
          title: Text(l10n.accountFakeOffline),
          value: backend.offline,
          onChanged: (on) => setState(() => backend.offline = on),
        ),
        ListTile(title: Text(l10n.accountFakeLatency)),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.lg),
          child: SegmentedButton<int>(
            key: const ValueKey('appSettings.fake.latency'),
            showSelectedIcon: false,
            segments: [
              for (final ms in fakeLatencyChoices)
                ButtonSegment(
                  value: ms,
                  label: Text(l10n.accountFakeLatencyValue(ms)),
                ),
            ],
            selected: {
              fakeLatencyChoices.contains(latencyMs)
                  ? latencyMs
                  : fakeLatencyChoices[1],
            },
            onSelectionChanged: (selection) => setState(
              () => backend.latency = Duration(milliseconds: selection.first),
            ),
          ),
        ),
        Padding(
          padding: const EdgeInsets.all(CircuifSpacing.lg),
          child: SecondaryButton(
            key: const ValueKey('appSettings.fake.reset'),
            label: l10n.accountFakeReset,
            icon: Icons.restart_alt_rounded,
            onPressed: () => unawaited(_reset()),
          ),
        ),
      ],
    );
  }
}
