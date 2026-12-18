/// Settings home: account, preferences and session entries.
library;

import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/settings/presentation/settings_widgets.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Settings home (`AppRoutes.settings`), opened from the own profile menu.
class SettingsScreen extends ConsumerStatefulWidget {
  /// Creates the screen.
  const SettingsScreen({super.key});

  @override
  ConsumerState<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends ConsumerState<SettingsScreen> {
  bool _busy = false;

  Future<void> _signOut() async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await showConfirmDialog(
      context,
      message: l10n.accountSignOutConfirm,
      confirmLabel: l10n.commonSignOut,
    );
    if (!confirmed || !mounted) {
      return;
    }
    setState(() => _busy = true);
    await ref.read(sessionControllerProvider.notifier).signOut();
  }

  Future<void> _signOutEverywhere() async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await showConfirmDialog(
      context,
      message: l10n.accountSignOutEverywhereConfirm,
      confirmLabel: l10n.accountSignOutEverywhere,
      destructive: true,
    );
    if (!confirmed || !mounted) {
      return;
    }
    setState(() => _busy = true);
    try {
      await ref.read(sessionControllerProvider.notifier).signOutEverywhere();
    } on ApiException catch (e) {
      if (mounted) {
        setState(() => _busy = false);
        showSaveFailed(context, e);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final user = ref.watch(currentUserProvider);
    final theme = Theme.of(context);
    return Scaffold(
      key: const ValueKey('settings.screen'),
      appBar: AppBar(title: Text(l10n.accountSettingsTitle)),
      body: ListView(
        children: [
          if (user != null)
            ListTile(
              key: const ValueKey('settings.header'),
              leading: UserAvatar(
                name: user.visibleName,
                imageUrl: user.avatarUrl,
                size: 48,
              ),
              title: Text(user.visibleName, style: theme.textTheme.titleMedium),
              subtitle: Text(l10n.accountSignedInAs('@${user.username}')),
            ),
          SettingsSectionHeader(l10n.accountSettingsSectionAccount),
          _Entry(
            keyName: 'settings.editProfile',
            icon: Icons.person_outline_rounded,
            title: l10n.accountEditProfileTitle,
            route: AppRoutes.accountEdit,
            enabled: !_busy,
          ),
          _Entry(
            keyName: 'settings.password',
            icon: Icons.lock_outline_rounded,
            title: l10n.accountChangePasswordTitle,
            route: AppRoutes.accountPassword,
            enabled: !_busy,
          ),
          _Entry(
            keyName: 'settings.close',
            icon: Icons.no_accounts_outlined,
            title: l10n.accountCloseTitle,
            route: AppRoutes.accountClose,
            enabled: !_busy,
          ),
          SettingsSectionHeader(l10n.accountSettingsSectionPreferences),
          _Entry(
            keyName: 'settings.privacy',
            icon: Icons.shield_outlined,
            title: l10n.accountPrivacyTitle,
            subtitle: l10n.accountPrivacySubtitle,
            route: AppRoutes.settingsPrivacy,
            enabled: !_busy,
          ),
          _Entry(
            keyName: 'settings.notifications',
            icon: Icons.notifications_none_rounded,
            title: l10n.accountNotificationsTitle,
            subtitle: l10n.accountNotificationsSubtitle,
            route: AppRoutes.settingsNotifications,
            enabled: !_busy,
          ),
          _Entry(
            keyName: 'settings.appSettings',
            icon: Icons.tune_rounded,
            title: l10n.accountAppSettingsTitle,
            subtitle: l10n.accountAppSettingsSubtitle,
            route: AppRoutes.appSettings,
            enabled: !_busy,
          ),
          SettingsSectionHeader(l10n.accountSettingsSectionSession),
          ListTile(
            key: const ValueKey('settings.signOut'),
            leading: const Icon(Icons.logout_rounded),
            title: Text(l10n.commonSignOut),
            enabled: !_busy,
            onTap: () => unawaited(_signOut()),
          ),
          ListTile(
            key: const ValueKey('settings.signOutEverywhere'),
            leading: Icon(
              Icons.devices_other_rounded,
              color: theme.colorScheme.error,
            ),
            title: Text(
              l10n.accountSignOutEverywhere,
              style: TextStyle(color: theme.colorScheme.error),
            ),
            enabled: !_busy,
            onTap: () => unawaited(_signOutEverywhere()),
          ),
          const SizedBox(height: CircuifSpacing.xxl),
        ],
      ),
    );
  }
}

class _Entry extends StatelessWidget {
  const _Entry({
    required this.keyName,
    required this.icon,
    required this.title,
    required this.route,
    required this.enabled,
    this.subtitle,
  });

  final String keyName;
  final IconData icon;
  final String title;
  final String? subtitle;
  final String route;
  final bool enabled;

  @override
  Widget build(BuildContext context) => ListTile(
    key: ValueKey(keyName),
    leading: Icon(icon),
    title: Text(title),
    subtitle: subtitle == null ? null : Text(subtitle!),
    trailing: const Icon(Icons.chevron_right_rounded),
    enabled: enabled,
    onTap: () => unawaited(context.push(route)),
  );
}
