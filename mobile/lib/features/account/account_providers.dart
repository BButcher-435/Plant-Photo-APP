/// Providers of the account feature.
library;

import 'dart:async';
import 'dart:io';

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/fake_api/settings/fake_settings_repository.dart';
import 'package:circuif/features/account/data/http_account_repository.dart';
import 'package:circuif/features/account/domain/account_models.dart';
import 'package:circuif/features/account/domain/account_repository.dart';
import 'package:circuif/features/settings/settings_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The account transport.
final accountRepositoryProvider = Provider<AccountRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeAccountRepository(
      ref.watch(fakeBackendProvider),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpAccountRepository(ref.watch(apiClientProvider));
});

/// The signed-in user's account with its profile (`GET /account`).
final accountControllerProvider =
    AsyncNotifierProvider.autoDispose<AccountController, AccountOut>(
      AccountController.new,
      retry: noAutomaticRetry,
    );

/// Loads and changes the account. Every successful change also updates
/// the session user so headers and avatars elsewhere follow at once.
class AccountController extends AsyncNotifier<AccountOut> {
  @override
  Future<AccountOut> build() {
    ref.watch(sessionGenerationProvider);
    return ref.read(accountRepositoryProvider).getAccount();
  }

  AccountRepository get _repo => ref.read(accountRepositoryProvider);

  SessionController get _session =>
      ref.read(sessionControllerProvider.notifier);

  void _adopt(AccountOut account) {
    if (!ref.mounted) {
      return;
    }
    state = AsyncData(account);
    _session.replaceUser(account.toUserMe());
  }

  /// `PATCH /account/profile`.
  Future<AccountOut> updateProfile(ProfileUpdate update) async {
    final account = await _repo.updateProfile(update);
    _adopt(account);
    return account;
  }

  /// Uploads [photo] with purpose `avatar` and sets it
  /// (`PUT /account/avatar`).
  Future<AccountOut> uploadAvatar(File photo) async {
    final temporaryFiles = ref.read(temporaryFilesProvider);
    final file = await ref.read(imageReencoderProvider).prepare(photo);
    final String mediaId;
    try {
      mediaId = await ref
          .read(mediaUploaderProvider)
          .upload(file, UploadPurpose.avatar);
    } finally {
      if (file.file.path != photo.path) {
        unawaited(temporaryFiles.delete([file.file]));
      }
    }
    final account = await _repo.setAvatar(mediaId);
    _adopt(account);
    return account;
  }

  /// `DELETE /account/avatar`.
  Future<void> removeAvatar() async {
    await _repo.removeAvatar();
    final current = state.value;
    if (current != null) {
      _adopt(
        AccountOut(
          id: current.id,
          email: current.email,
          role: current.role,
          status: current.status,
          username: current.username,
          displayName: current.displayName,
          bio: current.bio,
          locationLabel: current.locationLabel,
          avatarUrl: null,
          specialties: current.specialties,
          createdAt: current.createdAt,
        ),
      );
    }
  }
}

/// Password-confirmed account actions.
final accountActionsProvider = Provider<AccountActions>(AccountActions.new);

/// Password change, freeze and delete. A wrong password arrives as
/// `ProblemException` 403 `invalid_password` and keeps the session.
final class AccountActions {
  /// Creates the actions.
  AccountActions(this._ref);

  final Ref _ref;

  AccountRepository get _repo => _ref.read(accountRepositoryProvider);

  SessionController get _session =>
      _ref.read(sessionControllerProvider.notifier);

  /// `POST /account/password`, then adopts the new token pair.
  Future<void> changePassword({
    required String currentPassword,
    required String newPassword,
  }) async {
    final tokens = await _repo.changePassword(
      currentPassword: currentPassword,
      newPassword: newPassword,
    );
    await _session.adoptTokens(tokens);
  }

  /// `POST /account/freeze`. The caller ends the local session afterwards
  /// with [endClosedSession] (after closing its dialog).
  Future<void> freeze(String password) => _repo.freeze(password);

  /// `POST /account/delete`. The caller ends the local session afterwards
  /// with [endClosedSession].
  Future<void> delete(String password) => _repo.delete(password);

  /// Clears the local session after a freeze or delete; the login screen
  /// then explains that the account was closed on this device.
  Future<void> endClosedSession() => _session.endSessionLocally();
}
