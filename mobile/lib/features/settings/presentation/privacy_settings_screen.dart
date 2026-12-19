/// Privacy settings: profile visibility, who may message, default location
/// precision (and applying it to existing observations), leaderboards and
/// the public journal.
library;

import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/l10n/enum_labels.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/settings/domain/settings_models.dart';
import 'package:circuif/features/settings/presentation/settings_widgets.dart';
import 'package:circuif/features/settings/settings_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// Turkish label of a [ProfileVisibility].
String profileVisibilityLabel(AppLocalizations l10n, ProfileVisibility v) =>
    switch (v) {
      ProfileVisibility.public => l10n.accountProfileVisibilityPublic,
      ProfileVisibility.followers => l10n.accountProfileVisibilityFollowers,
      ProfileVisibility.private => l10n.accountProfileVisibilityPrivate,
      ProfileVisibility.unknown => l10n.coreUnknownValue,
    };

/// Turkish label of a [MessagePermission].
String messagePermissionLabel(AppLocalizations l10n, MessagePermission v) =>
    switch (v) {
      MessagePermission.everyone => l10n.accountMessagesFromEveryone,
      MessagePermission.followers => l10n.accountMessagesFromFollowers,
      MessagePermission.nobody => l10n.accountMessagesFromNobody,
      MessagePermission.unknown => l10n.coreUnknownValue,
    };

/// Privacy settings (`AppRoutes.settingsPrivacy`, key prefix `privacy`).
/// Every change is sent at once (`PATCH /settings`) and rolled back with a
/// message when it fails.
class PrivacySettingsScreen extends ConsumerStatefulWidget {
  /// Creates the screen.
  const PrivacySettingsScreen({super.key});

  @override
  ConsumerState<PrivacySettingsScreen> createState() =>
      _PrivacySettingsScreenState();
}

class _PrivacySettingsScreenState extends ConsumerState<PrivacySettingsScreen> {
  bool _saving = false;

  Future<void> _change(SettingsUpdate update) async {
    setState(() => _saving = true);
    try {
      await ref.read(settingsControllerProvider.notifier).change(update);
    } on ApiException catch (e) {
      if (mounted) {
        showSaveFailed(context, e);
      }
    } finally {
      if (mounted) {
        setState(() => _saving = false);
      }
    }
  }

  Future<void> _applyToExisting(LocationVisibility precision) async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await showConfirmDialog(
      context,
      message: l10n.accountLocationApplyConfirm(
        locationVisibilityLabel(l10n, precision),
      ),
      confirmLabel: l10n.accountLocationApply,
    );
    if (!confirmed || !mounted) {
      return;
    }
    setState(() => _saving = true);
    try {
      await ref
          .read(settingsControllerProvider.notifier)
          .applyLocationPrecisionToExisting();
      if (mounted) {
        showAppSnackBar(context, l10n.accountLocationApplyScheduled);
      }
    } on ApiException catch (e) {
      if (mounted) {
        showSaveFailed(context, e);
      }
    } finally {
      if (mounted) {
        setState(() => _saving = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final settings = ref.watch(settingsControllerProvider);
    final value = settings.value;
    return Scaffold(
      key: const ValueKey('privacy.screen'),
      appBar: AppBar(title: Text(l10n.accountPrivacyTitle)),
      body: value == null
          ? settingsLoadState(
              context: context,
              keyPrefix: 'privacy',
              error: settings.error,
              onRetry: () => ref.invalidate(settingsControllerProvider),
            )
          : _content(l10n, value),
    );
  }

  Widget _content(AppLocalizations l10n, SettingsOut s) {
    final enabled = !_saving;
    void change(SettingsUpdate update) => unawaited(_change(update));
    return ListView(
      key: const ValueKey('privacy.list'),
      children: [
        SettingsSectionHeader(l10n.accountProfileVisibilityTitle),
        for (final v in ProfileVisibility.choices)
          SettingsChoiceTile(
            key: ValueKey('privacy.profile.${v.wire}'),
            label: profileVisibilityLabel(l10n, v),
            subtitle: v == ProfileVisibility.private
                ? l10n.accountProfileVisibilityPrivateHelp
                : null,
            selected: s.profileVisibility == v,
            onTap: enabled
                ? () => change(SettingsUpdate(profileVisibility: v))
                : null,
          ),
        SettingsSectionHeader(l10n.accountMessagesFromTitle),
        for (final v in MessagePermission.choices)
          SettingsChoiceTile(
            key: ValueKey('privacy.messages.${v.wire}'),
            label: messagePermissionLabel(l10n, v),
            selected: s.messagesFrom == v,
            onTap: enabled
                ? () => change(SettingsUpdate(messagesFrom: v))
                : null,
          ),
        SettingsSectionHeader(l10n.accountLocationPrecisionTitle),
        SettingsHelpText(l10n.accountLocationPrecisionHelp),
        for (final v in locationPrecisionChoices)
          SettingsChoiceTile(
            key: ValueKey('privacy.location.${v.wire}'),
            label: locationVisibilityLabel(l10n, v),
            selected: s.locationPrecision == v,
            onTap: enabled
                ? () => change(SettingsUpdate(locationPrecision: v))
                : null,
          ),
        Padding(
          padding: const EdgeInsets.symmetric(
            horizontal: CircuifSpacing.lg,
            vertical: CircuifSpacing.sm,
          ),
          child: SecondaryButton(
            key: const ValueKey('privacy.applyLocation'),
            label: l10n.accountLocationApply,
            icon: Icons.history_rounded,
            onPressed: enabled
                ? () => unawaited(_applyToExisting(s.locationPrecision))
                : null,
          ),
        ),
        const Divider(),
        SwitchListTile(
          key: const ValueKey('privacy.leaderboards'),
          title: Text(l10n.accountLeaderboardsTitle),
          subtitle: Text(l10n.accountLeaderboardsHelp),
          value: s.showInLeaderboards,
          onChanged: enabled
              ? (on) => change(SettingsUpdate(showInLeaderboards: on))
              : null,
        ),
        SwitchListTile(
          key: const ValueKey('privacy.journal'),
          title: Text(l10n.accountJournalTitle),
          subtitle: Text(l10n.accountJournalHelp),
          value: s.showJournalPublicly,
          onChanged: enabled
              ? (on) => change(SettingsUpdate(showJournalPublicly: on))
              : null,
        ),
        const SizedBox(height: CircuifSpacing.xxl),
      ],
    );
  }
}
