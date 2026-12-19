/// Edit profile: display name, username, bio, location label and avatar.
library;

import 'dart:async';
import 'dart:io';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/account/account_providers.dart';
import 'package:circuif/features/account/domain/account_models.dart';
import 'package:circuif/features/settings/presentation/settings_widgets.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// Edit profile (`AppRoutes.accountEdit`, key prefix `editProfile`).
///
/// Only changed fields are sent (`PATCH /account/profile`); blank optional
/// fields clear the value. The location label is a place name the user
/// types; it is never derived from GPS.
class EditProfileScreen extends ConsumerWidget {
  /// Creates the screen.
  const EditProfileScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final account = ref.watch(accountControllerProvider);
    final value = account.value;
    return Scaffold(
      key: const ValueKey('editProfile.screen'),
      appBar: AppBar(title: Text(l10n.accountEditProfileTitle)),
      body: value == null
          ? settingsLoadState(
              context: context,
              keyPrefix: 'editProfile',
              error: account.error,
              onRetry: () => ref.invalidate(accountControllerProvider),
            )
          : _EditProfileForm(initial: value),
    );
  }
}

enum _Field { displayName, username, bio, locationLabel }

class _EditProfileForm extends ConsumerStatefulWidget {
  const _EditProfileForm({required this.initial});

  final AccountOut initial;

  @override
  ConsumerState<_EditProfileForm> createState() => _EditProfileFormState();
}

class _EditProfileFormState extends ConsumerState<_EditProfileForm> {
  late AccountOut _saved = widget.initial;
  late final _displayName = TextEditingController(
    text: widget.initial.displayName ?? '',
  );
  late final _username = TextEditingController(text: widget.initial.username);
  late final _bio = TextEditingController(text: widget.initial.bio ?? '');
  late final _locationLabel = TextEditingController(
    text: widget.initial.locationLabel ?? '',
  );
  final Map<_Field, String> _serverErrors = {};
  Object? _error;
  bool _saving = false;
  bool _avatarBusy = false;

  @override
  void initState() {
    super.initState();
    for (final (field, controller) in _controllers) {
      controller.addListener(() {
        _serverErrors.remove(field);
        if (mounted) {
          setState(() {});
        }
      });
    }
  }

  List<(_Field, TextEditingController)> get _controllers => [
    (_Field.displayName, _displayName),
    (_Field.username, _username),
    (_Field.bio, _bio),
    (_Field.locationLabel, _locationLabel),
  ];

  @override
  void dispose() {
    for (final (_, controller) in _controllers) {
      controller.dispose();
    }
    super.dispose();
  }

  static String? _changed(String text, String? saved) =>
      text.trim() == (saved ?? '').trim() ? null : text;

  ProfileUpdate get _update => ProfileUpdate(
    displayName: _changed(_displayName.text, _saved.displayName),
    username: _changed(_username.text, _saved.username),
    bio: _changed(_bio.text, _saved.bio),
    locationLabel: _changed(_locationLabel.text, _saved.locationLabel),
  );

  bool get _usernameValid {
    final username = _username.text.trim();
    return username.length >= AuthLimits.usernameMin &&
        username.length <= AuthLimits.usernameMax &&
        AuthLimits.usernamePattern.hasMatch(username);
  }

  bool get _canSave =>
      !_saving &&
      !_avatarBusy &&
      _usernameValid &&
      _displayName.text.trim().length <= ProfileLimits.displayNameMax &&
      _bio.text.trim().length <= ProfileLimits.bioMax &&
      _locationLabel.text.trim().length <= ProfileLimits.locationLabelMax &&
      !_update.isEmpty;

  Future<void> _save() async {
    if (!_canSave) {
      return;
    }
    final l10n = AppLocalizations.of(context);
    setState(() {
      _saving = true;
      _error = null;
      _serverErrors.clear();
    });
    try {
      final account = await ref
          .read(accountControllerProvider.notifier)
          .updateProfile(_update);
      if (!mounted) {
        return;
      }
      setState(() => _saved = account);
      showAppSnackBar(context, l10n.accountProfileSaved);
    } on ApiException catch (e) {
      if (mounted) {
        setState(() => _applyError(l10n, e));
      }
    } finally {
      if (mounted) {
        setState(() => _saving = false);
      }
    }
  }

  void _applyError(AppLocalizations l10n, ApiException e) {
    if (e is ProblemException) {
      if (e.code == 'username_taken') {
        _serverErrors[_Field.username] = problemMessage(l10n, e);
        return;
      }
      if (e.code == 'request_validation_failed') {
        for (final error in e.errors) {
          final field = switch (error.bodyField) {
            'display_name' => _Field.displayName,
            'username' => _Field.username,
            'bio' => _Field.bio,
            'location_label' => _Field.locationLabel,
            _ => null,
          };
          if (field != null) {
            _serverErrors[field] = l10n.coreErrorInvalidInput;
          }
        }
        if (_serverErrors.isNotEmpty) {
          return;
        }
      }
    }
    _error = e;
  }

  Future<void> _changeAvatar() async {
    final l10n = AppLocalizations.of(context);
    final temporaryFiles = ref.read(temporaryFilesProvider);
    final File? photo;
    try {
      photo = await ref.read(galleryPickerProvider).pick();
    } on Exception catch (e) {
      if (mounted) {
        showAppSnackBar(context, problemMessage(l10n, e), isError: true);
      }
      return;
    }
    if (photo == null) {
      return;
    }
    if (!mounted) {
      unawaited(temporaryFiles.delete([photo]));
      return;
    }
    setState(() => _avatarBusy = true);
    try {
      final account = await ref
          .read(accountControllerProvider.notifier)
          .uploadAvatar(photo);
      if (mounted) {
        setState(() => _saved = account);
        showAppSnackBar(context, l10n.accountAvatarUpdated);
      }
    } on Exception catch (e) {
      if (mounted) {
        showSaveFailed(context, e);
      }
    } finally {
      // The picked photo is a temporary copy (EXIF included).
      unawaited(temporaryFiles.delete([photo]));
      if (mounted) {
        setState(() => _avatarBusy = false);
      }
    }
  }

  Future<void> _removeAvatar() async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await showConfirmDialog(
      context,
      message: l10n.accountAvatarRemoveConfirm,
      confirmLabel: l10n.accountAvatarRemove,
      destructive: true,
    );
    if (!confirmed || !mounted) {
      return;
    }
    setState(() => _avatarBusy = true);
    try {
      await ref.read(accountControllerProvider.notifier).removeAvatar();
      if (mounted) {
        showAppSnackBar(context, l10n.accountAvatarRemoved);
      }
    } on ApiException catch (e) {
      if (mounted) {
        showSaveFailed(context, e);
      }
    } finally {
      if (mounted) {
        setState(() => _avatarBusy = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final account = ref.watch(accountControllerProvider).value ?? _saved;
    final error = _error;
    return ListView(
      key: const ValueKey('editProfile.form'),
      padding: const EdgeInsets.all(CircuifSpacing.lg),
      children: [
        Center(
          child: UserAvatar(
            key: const ValueKey('editProfile.avatar'),
            name: account.displayName ?? account.username,
            imageUrl: account.avatarUrl,
            size: 96,
          ),
        ),
        const SizedBox(height: CircuifSpacing.sm),
        Wrap(
          alignment: WrapAlignment.center,
          spacing: CircuifSpacing.sm,
          children: [
            TertiaryButton(
              key: const ValueKey('editProfile.avatar.change'),
              label: l10n.accountAvatarChange,
              icon: Icons.photo_library_outlined,
              onPressed: _avatarBusy || _saving
                  ? null
                  : () => unawaited(_changeAvatar()),
            ),
            if (account.avatarUrl != null)
              TertiaryButton(
                key: const ValueKey('editProfile.avatar.remove'),
                label: l10n.accountAvatarRemove,
                icon: Icons.delete_outline_rounded,
                onPressed: _avatarBusy || _saving
                    ? null
                    : () => unawaited(_removeAvatar()),
              ),
          ],
        ),
        if (_avatarBusy) const LinearProgressIndicator(),
        const SizedBox(height: CircuifSpacing.lg),
        CircuifTextField(
          key: const ValueKey('editProfile.displayName'),
          controller: _displayName,
          label: l10n.accountDisplayNameLabel,
          maxLength: ProfileLimits.displayNameMax,
          errorText: _serverErrors[_Field.displayName],
        ),
        const SizedBox(height: CircuifSpacing.sm),
        CircuifTextField(
          key: const ValueKey('editProfile.username'),
          controller: _username,
          label: l10n.accountUsernameLabel,
          helperText: l10n.accountUsernameHelp,
          maxLength: AuthLimits.usernameMax,
          errorText:
              _serverErrors[_Field.username] ??
              (_usernameValid ? null : l10n.accountUsernameInvalid),
        ),
        const SizedBox(height: CircuifSpacing.sm),
        CircuifTextField(
          key: const ValueKey('editProfile.bio'),
          controller: _bio,
          label: l10n.accountBioLabel,
          maxLength: ProfileLimits.bioMax,
          minLines: 3,
          maxLines: 6,
          keyboardType: TextInputType.multiline,
          errorText: _serverErrors[_Field.bio],
        ),
        const SizedBox(height: CircuifSpacing.sm),
        CircuifTextField(
          key: const ValueKey('editProfile.locationLabel'),
          controller: _locationLabel,
          label: l10n.accountLocationLabelLabel,
          helperText: l10n.accountLocationLabelHelp,
          maxLength: ProfileLimits.locationLabelMax,
          prefixIcon: Icons.place_outlined,
          inputFormatters: [
            FilteringTextInputFormatter.deny(RegExp(r'[\n\r]')),
          ],
          errorText: _serverErrors[_Field.locationLabel],
        ),
        if (error != null) ...[
          const SizedBox(height: CircuifSpacing.md),
          Text(
            problemMessage(l10n, error),
            key: const ValueKey('editProfile.error'),
            style: TextStyle(color: Theme.of(context).colorScheme.error),
          ),
        ],
        const SizedBox(height: CircuifSpacing.lg),
        PrimaryButton(
          key: const ValueKey('editProfile.save'),
          label: l10n.commonSave,
          isLoading: _saving,
          expand: true,
          onPressed: _canSave ? () => unawaited(_save()) : null,
        ),
      ],
    );
  }
}
