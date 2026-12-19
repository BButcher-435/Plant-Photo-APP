/// S07 capture and submit an observation (tab "Ekle").
library;

import 'dart:async';

import 'package:circuif/app/home_shell.dart';
import 'package:circuif/app/routes.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/l10n/enum_labels.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/location/raw_gps_fix.dart';
import 'package:circuif/core/media/camera_capture.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/permissions/camera_rationale.dart';
import 'package:circuif/core/permissions/permission_rationale.dart';
import 'package:circuif/core/permissions/system_settings.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:circuif/features/upload/application/capture_controller.dart';
import 'package:circuif/features/upload/domain/capture_draft.dart';
import 'package:circuif/features/upload/presentation/species_picker_sheet.dart';
import 'package:circuif/features/upload/upload_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Tab root "Ekle": step A (camera or gallery), step B (review) and step C
/// (upload progress) of the capture flow.
class CaptureScreen extends ConsumerWidget {
  /// Creates the screen.
  const CaptureScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final step = ref.watch(captureControllerProvider.select((s) => s.step));
    // Keeps the user's default location precision loaded for new drafts.
    ref.watch(newObservationLocationVisibilityProvider);
    return Scaffold(
      key: const ValueKey('capture.screen'),
      appBar: AppBar(
        title: Text(
          step == CaptureStep.capture
              ? l10n.captureTitle
              : l10n.captureReviewTitle,
        ),
        actions: [
          IconButton(
            key: const ValueKey('capture.myObservations'),
            tooltip: l10n.captureMyObservations,
            icon: const Icon(Icons.collections_bookmark_outlined),
            onPressed: () => context.push(AppRoutes.myObservations),
          ),
        ],
      ),
      body: switch (step) {
        CaptureStep.capture => const _CameraStep(),
        CaptureStep.review || CaptureStep.submitting => const _ReviewStep(),
      },
    );
  }
}

// ---------------------------------------------------------------- step A

class _CameraStep extends ConsumerStatefulWidget {
  const _CameraStep();

  @override
  ConsumerState<_CameraStep> createState() => _CameraStepState();
}

class _CameraStepState extends ConsumerState<_CameraStep>
    with WidgetsBindingObserver {
  CameraCapture? _camera;
  bool _opening = false;
  Object? _cameraError;
  bool _active = false;
  bool _explainCamera = false;

  /// "Ayarları aç" was tapped after a camera refusal: the camera is opened
  /// again when the app comes back from the settings.
  bool _awaitingCameraSettings = false;

  bool get _cameraDenied {
    final error = _cameraError;
    return error is CameraUnavailableException && error.permissionDenied;
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final active = TickerMode.valuesOf(context).enabled;
    if (active == _active) {
      return;
    }
    _active = active;
    if (active) {
      unawaited(_open());
    } else {
      ref.read(captureControllerProvider.notifier).dropLocationPrefetch();
      unawaited(_close());
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      // The system permission dialog itself pauses the app: after a
      // refusal the camera is asked again only from the settings
      // ("Ayarları aç") or "Tekrar dene", never on its own.
      final fromSettings = _awaitingCameraSettings;
      _awaitingCameraSettings = false;
      if (_active && (!_cameraDenied || fromSettings)) {
        unawaited(_open());
      }
    } else if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.inactive) {
      if (state == AppLifecycleState.paused) {
        // The device may move while the app is in the background.
        ref.read(captureControllerProvider.notifier).dropLocationPrefetch();
      }
      unawaited(_close());
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    final camera = _camera;
    _camera = null;
    unawaited(camera?.dispose());
    super.dispose();
  }

  Future<void> _open() async {
    if (_camera != null || _opening) {
      return;
    }
    // Before the first camera prompt the user sees why ("Neden kamera?").
    if (ref.read(cameraRationaleProvider).needed) {
      if (!_explainCamera) {
        setState(() => _explainCamera = true);
      }
      return;
    }
    unawaited(_prefetchLocation());
    final camera = ref.read(cameraCaptureProvider);
    setState(() {
      _opening = true;
      _cameraError = null;
    });
    try {
      await camera.initialize();
      if (!mounted || !_active) {
        await camera.dispose();
        return;
      }
      setState(() => _camera = camera);
    } on CameraUnavailableException catch (e) {
      await camera.dispose();
      if (mounted) {
        setState(() => _cameraError = e);
      }
    } finally {
      if (mounted) {
        setState(() => _opening = false);
      }
    }
  }

  /// "Kamerayı aç" on the camera explanation: the system prompt follows.
  Future<void> _continueToCamera() async {
    await ref.read(cameraRationaleProvider).markShown();
    if (!mounted) {
      return;
    }
    setState(() => _explainCamera = false);
    if (_active) {
      await _open();
    }
  }

  /// The camera permission was refused: the app's system settings page
  /// (the camera opens again when the app resumes).
  Future<void> _openAppSettings() async {
    final l10n = AppLocalizations.of(context);
    _awaitingCameraSettings = true;
    final opened = await ref
        .read(systemSettingsOpenerProvider)
        .openAppSettings();
    if (!opened) {
      _awaitingCameraSettings = false;
      if (mounted) {
        showAppSnackBar(context, l10n.permissionSettingsUnavailable);
      }
    }
  }

  /// Starts the device location request early, unless the permission has
  /// not been asked yet: then the "Neden konum?" explanation comes first,
  /// after the shutter (TASK.md P11).
  Future<void> _prefetchLocation() async {
    final controller = ref.read(captureControllerProvider.notifier);
    final service = ref.read(deviceLocationServiceProvider);
    if (await service.needsPermissionPrompt()) {
      return;
    }
    if (mounted && _active) {
      controller.prefetchLocation();
    }
  }

  /// Whether the device location may be asked for the photo just taken:
  /// before the first system prompt the user sees why ("Neden konum?") and
  /// may choose "Şimdi değil".
  Future<bool> _locationAllowed() async {
    final service = ref.read(deviceLocationServiceProvider);
    if (!await service.needsPermissionPrompt()) {
      return true;
    }
    if (!mounted) {
      return false;
    }
    return showLocationRationale(context);
  }

  Future<void> _close() async {
    final camera = _camera;
    if (camera == null) {
      return;
    }
    if (mounted) {
      setState(() => _camera = null);
    }
    await camera.dispose();
  }

  Future<void> _shutter() async {
    final camera = _camera;
    final controller = ref.read(captureControllerProvider.notifier);
    if (camera == null || !camera.isReady) {
      return;
    }
    controller.setPicking(true);
    final takenAt = ref.read(clockProvider).now();
    try {
      final file = await camera.takePicture();
      final requestLocation = await _locationAllowed();
      controller.useCameraPhoto(
        file,
        takenAt,
        requestLocation: requestLocation,
      );
    } on CameraUnavailableException catch (e) {
      controller.reportPickError(e);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final picking = ref.watch(
      captureControllerProvider.select((s) => s.picking),
    );
    final pickError = ref.watch(
      captureControllerProvider.select((s) => s.pickError),
    );
    final preselected = ref.watch(
      captureControllerProvider.select((s) => s.preselectedSpecies),
    );
    final camera = _camera;
    final cameraError = _cameraError;
    final ready = camera != null && camera.isReady;
    Widget preview;
    if (ready) {
      preview = camera.preview();
    } else if (_explainCamera) {
      preview = _CameraRationale(onContinue: _continueToCamera);
    } else if (cameraError is CameraUnavailableException &&
        cameraError.permissionDenied) {
      preview = _CameraMessage(
        key: const ValueKey('capture.cameraDenied'),
        message: l10n.permissionCameraDenied,
        actions: [
          SecondaryButton(
            key: const ValueKey('capture.cameraSettings'),
            label: l10n.permissionOpenAppSettings,
            icon: Icons.settings_outlined,
            onPressed: _openAppSettings,
          ),
          TertiaryButton(
            key: const ValueKey('capture.cameraRetry'),
            label: l10n.commonRetry,
            onPressed: () => unawaited(_open()),
          ),
        ],
      );
    } else if (cameraError != null) {
      preview = _CameraMessage(
        message:
            '${problemMessage(l10n, cameraError)}\n${l10n.captureCameraFallback}',
      );
    } else {
      preview = _CameraMessage(message: l10n.captureCameraOpening);
    }
    final scheme = Theme.of(context).colorScheme;
    return Column(
      key: const ValueKey('capture.camera'),
      children: [
        Expanded(
          child: ClipRect(
            child: Stack(
              fit: StackFit.expand,
              children: [
                ColoredBox(color: Colors.black, child: preview),
                if (pickError != null)
                  Align(
                    alignment: Alignment.topCenter,
                    child: Padding(
                      padding: const EdgeInsets.all(CircuifSpacing.md),
                      child: Material(
                        color: scheme.errorContainer,
                        borderRadius: CircuifRadii.smAll,
                        child: Padding(
                          padding: const EdgeInsets.all(CircuifSpacing.md),
                          child: Text(
                            problemMessage(l10n, pickError),
                            key: const ValueKey('capture.pickError'),
                            style: TextStyle(color: scheme.onErrorContainer),
                          ),
                        ),
                      ),
                    ),
                  ),
              ],
            ),
          ),
        ),
        SafeArea(
          top: false,
          child: Padding(
            padding: const EdgeInsets.symmetric(
              horizontal: CircuifSpacing.xxl,
              vertical: CircuifSpacing.lg,
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                if (preselected != null) ...[
                  InputChip(
                    key: const ValueKey('capture.preselectedSpecies'),
                    avatar: const Icon(Icons.travel_explore_rounded, size: 18),
                    label: Text(
                      l10n.capturePreselectedSpecies(preselected.displayName),
                    ),
                    deleteButtonTooltipMessage: l10n.captureSpeciesClear,
                    onDeleted: ref
                        .read(captureControllerProvider.notifier)
                        .clearPreselectedSpecies,
                  ),
                  const SizedBox(height: CircuifSpacing.sm),
                ],
                Text(
                  l10n.captureIntro,
                  textAlign: TextAlign.center,
                  style: Theme.of(context).textTheme.bodySmall,
                ),
                const SizedBox(height: CircuifSpacing.md),
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    IconButton.filledTonal(
                      key: const ValueKey('capture.gallery'),
                      tooltip: l10n.captureGallery,
                      iconSize: 28,
                      onPressed: picking
                          ? null
                          : () => ref
                                .read(captureControllerProvider.notifier)
                                .pickFromGallery(),
                      icon: const Icon(Icons.photo_library_outlined),
                    ),
                    SizedBox(
                      width: 76,
                      height: 76,
                      child: FilledButton(
                        key: const ValueKey('capture.shutter'),
                        style: FilledButton.styleFrom(
                          shape: const CircleBorder(),
                          padding: EdgeInsets.zero,
                        ),
                        onPressed: ready && !picking ? _shutter : null,
                        child: picking
                            ? const SizedBox(
                                width: 28,
                                height: 28,
                                child: CircularProgressIndicator(
                                  strokeWidth: 3,
                                ),
                              )
                            : Icon(
                                Icons.camera_alt_rounded,
                                size: 34,
                                semanticLabel: l10n.captureShutter,
                              ),
                      ),
                    ),
                    const SizedBox(width: 56),
                  ],
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

class _CameraMessage extends StatelessWidget {
  const _CameraMessage({
    super.key,
    required this.message,
    this.actions = const [],
  });

  final String message;
  final List<Widget> actions;

  @override
  Widget build(BuildContext context) => Center(
    child: SingleChildScrollView(
      padding: const EdgeInsets.all(CircuifSpacing.xxl),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(
            message,
            textAlign: TextAlign.center,
            style: const TextStyle(color: Colors.white),
          ),
          for (final action in actions) ...[
            const SizedBox(height: CircuifSpacing.md),
            Theme(data: CircuifTheme.dark(), child: action),
          ],
        ],
      ),
    ),
  );
}

/// "Neden kamera?": shown in place of the preview before the first camera
/// permission prompt; the gallery stays available below.
class _CameraRationale extends StatelessWidget {
  const _CameraRationale({required this.onContinue});

  final Future<void> Function() onContinue;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final text = Theme.of(context).textTheme;
    return Center(
      child: SingleChildScrollView(
        key: const ValueKey('capture.cameraRationale'),
        padding: const EdgeInsets.all(CircuifSpacing.xxl),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(
              Icons.photo_camera_outlined,
              color: Colors.white,
              size: 40,
            ),
            const SizedBox(height: CircuifSpacing.md),
            Text(
              l10n.permissionCameraRationaleTitle,
              textAlign: TextAlign.center,
              style: text.titleMedium?.copyWith(color: Colors.white),
            ),
            const SizedBox(height: CircuifSpacing.sm),
            Text(
              l10n.permissionCameraRationaleBody,
              textAlign: TextAlign.center,
              style: text.bodyMedium?.copyWith(color: Colors.white),
            ),
            const SizedBox(height: CircuifSpacing.lg),
            PrimaryButton(
              key: const ValueKey('capture.cameraRationale.continue'),
              label: l10n.permissionCameraRationaleContinue,
              icon: Icons.photo_camera_rounded,
              onPressed: onContinue,
            ),
          ],
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------- step B

class _ReviewStep extends ConsumerStatefulWidget {
  const _ReviewStep();

  @override
  ConsumerState<_ReviewStep> createState() => _ReviewStepState();
}

class _ReviewStepState extends ConsumerState<_ReviewStep>
    with WidgetsBindingObserver {
  late final TextEditingController _note = TextEditingController(
    text: ref.read(captureControllerProvider).draft?.note ?? '',
  );

  /// Whether the system settings were opened for the location; the device
  /// is asked again when the app resumes.
  bool _awaitingLocationSettings = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && _awaitingLocationSettings) {
      _awaitingLocationSettings = false;
      unawaited(_retryLocation());
    }
  }

  /// Back from the settings: asks the device again. When the permission
  /// was never asked (the service was off before), "Neden konum?" comes
  /// first.
  Future<void> _retryLocation() async {
    final service = ref.read(deviceLocationServiceProvider);
    if (await service.needsPermissionPrompt()) {
      if (!mounted || !await showLocationRationale(context)) {
        return;
      }
    }
    if (mounted) {
      _controller.retryDeviceLocation();
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _note.dispose();
    super.dispose();
  }

  /// The location permission was refused for good, or the location
  /// service is off: the matching system settings page.
  Future<void> _openLocationSettings({required bool service}) async {
    final l10n = AppLocalizations.of(context);
    final opener = ref.read(systemSettingsOpenerProvider);
    _awaitingLocationSettings = true;
    final opened = service
        ? await opener.openLocationSettings()
        : await opener.openAppSettings();
    if (!opened) {
      _awaitingLocationSettings = false;
      if (mounted) {
        showAppSnackBar(context, l10n.permissionSettingsUnavailable);
      }
    }
  }

  CaptureController get _controller =>
      ref.read(captureControllerProvider.notifier);

  Future<void> _pickLocation() async {
    final fix = await context.push<RawGpsFix>(AppRoutes.captureLocation);
    if (fix != null) {
      _controller.setManualLocation(fix);
    }
  }

  Future<void> _editTime(CaptureDraft draft) async {
    final l10n = AppLocalizations.of(context);
    final now = ref.read(clockProvider).now().toLocal();
    final current = draft.observedAt.toLocal();
    final date = await showDatePicker(
      context: context,
      initialDate: current.isAfter(now) ? now : current,
      firstDate: DateTime(1900),
      lastDate: now,
    );
    if (date == null || !mounted) {
      return;
    }
    final time = await showTimePicker(
      context: context,
      initialTime: TimeOfDay.fromDateTime(current),
    );
    if (time == null || !mounted) {
      return;
    }
    final chosen = DateTime(
      date.year,
      date.month,
      date.day,
      time.hour,
      time.minute,
    );
    if (!_controller.setObservedAt(chosen)) {
      showAppSnackBar(context, l10n.captureObservedAtFuture, isError: true);
    }
  }

  Future<void> _pickSpecies(CaptureDraft draft) async {
    final chosen = await showSpeciesPicker(
      context,
      initialCategory: draft.categoryCode,
    );
    if (chosen != null) {
      _controller.setSpecies(chosen);
    }
  }

  Future<void> _discard() async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await showConfirmDialog(
      context,
      message: l10n.captureDiscardConfirm,
      confirmLabel: l10n.captureDiscard,
      destructive: true,
    );
    if (confirmed) {
      _controller.discard();
    }
  }

  Future<void> _submit() async {
    final l10n = AppLocalizations.of(context);
    final router = GoRouter.of(context);
    final shell = StatefulNavigationShell.maybeOf(context);
    final created = await _controller.submit();
    if (!mounted) {
      return;
    }
    final messenger = ScaffoldMessenger.maybeOf(context);
    // The user may have minimised the progress panel and moved to another
    // tab (or a screen over the shell): no navigation, a snackbar instead.
    if (!TickerMode.valuesOf(context).enabled) {
      if (created != null) {
        messenger
          ?..hideCurrentSnackBar()
          ..showSnackBar(
            SnackBar(
              content: Text(
                l10n.uploadDoneInBackground,
                key: const ValueKey('upload.doneSnack'),
              ),
              action: SnackBarAction(
                key: const ValueKey('upload.showObservation'),
                label: l10n.uploadShowObservation,
                onPressed: () => unawaited(
                  router.push(AppRoutes.observationDetail(created.id)),
                ),
              ),
            ),
          );
      } else if (ref.read(captureControllerProvider).hasError) {
        messenger
          ?..hideCurrentSnackBar()
          ..showSnackBar(
            SnackBar(
              content: Text(
                l10n.uploadFailedInBackground,
                key: const ValueKey('upload.failedSnack'),
              ),
              action: shell == null
                  ? null
                  : SnackBarAction(
                      key: const ValueKey('upload.showCapture'),
                      label: l10n.uploadShowCapture,
                      onPressed: () => shell.goBranch(ShellTab.capture),
                    ),
            ),
          );
      }
      return;
    }
    if (created == null) {
      return;
    }
    unawaited(context.push(AppRoutes.observationDetail(created.id)));
    messenger
      ?..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          content: Text(l10n.captureDone, key: const ValueKey('capture.done')),
        ),
      );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final state = ref.watch(captureControllerProvider);
    final draft = state.draft;
    if (draft == null) {
      return const SizedBox.shrink();
    }
    final submitting = state.step == CaptureStep.submitting;
    final theme = Theme.of(context);
    final issue = state.reviewIssue;
    return Stack(
      children: [
        AbsorbPointer(
          absorbing: submitting,
          child: Column(
            key: const ValueKey('capture.review'),
            children: [
              Expanded(
                child: ListView(
                  padding: const EdgeInsets.all(CircuifSpacing.lg),
                  children: [
                    ClipRRect(
                      borderRadius: CircuifRadii.lgAll,
                      child: SizedBox(
                        height: 220,
                        child: Image.file(
                          draft.photo,
                          key: const ValueKey('capture.photo'),
                          fit: BoxFit.cover,
                          errorBuilder: (context, error, stack) =>
                              const ColoredBox(color: Colors.black12),
                        ),
                      ),
                    ),
                    const SizedBox(height: CircuifSpacing.lg),
                    if (issue == ReviewIssue.invalidSpecies ||
                        issue == ReviewIssue.invalidInput)
                      Padding(
                        padding: const EdgeInsets.only(
                          bottom: CircuifSpacing.md,
                        ),
                        child: Text(
                          issue == ReviewIssue.invalidSpecies
                              ? l10n.captureInvalidSpecies
                              : l10n.coreErrorInvalidInput,
                          key: const ValueKey('capture.reviewIssue'),
                          style: TextStyle(color: theme.colorScheme.error),
                        ),
                      ),
                    _LocationRow(
                      draft: draft,
                      onPick: _pickLocation,
                      onOpenSettings: _openLocationSettings,
                    ),
                    const Divider(),
                    ListTile(
                      key: const ValueKey('capture.observedAt'),
                      contentPadding: EdgeInsets.zero,
                      leading: const Icon(Icons.schedule_rounded),
                      title: Text(l10n.captureObservedAtLabel),
                      subtitle: Text(
                        issue == ReviewIssue.observedAtFuture
                            ? '${formatAbsoluteDateTime(draft.observedAt)}\n'
                                  '${l10n.captureObservedAtFuture}'
                            : draft.observedAtNeedsCheck
                            ? '${formatAbsoluteDateTime(draft.observedAt)}\n'
                                  '${l10n.captureObservedAtCheck}'
                            : formatAbsoluteDateTime(draft.observedAt),
                        style: issue == ReviewIssue.observedAtFuture
                            ? TextStyle(color: theme.colorScheme.error)
                            : null,
                      ),
                      trailing: const Icon(Icons.edit_outlined),
                      onTap: () => _editTime(draft),
                    ),
                    const Divider(),
                    _Extras(
                      draft: draft,
                      note: _note,
                      onPickSpecies: () => _pickSpecies(draft),
                    ),
                  ],
                ),
              ),
              SafeArea(
                top: false,
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(
                    CircuifSpacing.lg,
                    CircuifSpacing.sm,
                    CircuifSpacing.lg,
                    CircuifSpacing.lg,
                  ),
                  child: Row(
                    children: [
                      Expanded(
                        child: SecondaryButton(
                          key: const ValueKey('capture.discard'),
                          label: l10n.captureDiscard,
                          onPressed: _discard,
                        ),
                      ),
                      const SizedBox(width: CircuifSpacing.md),
                      Expanded(
                        flex: 2,
                        child: PrimaryButton(
                          key: const ValueKey('capture.submit'),
                          label: l10n.captureSubmit,
                          icon: Icons.send_rounded,
                          onPressed: draft.hasLocation ? _submit : null,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
        if (submitting) ...[
          const ModalBarrier(dismissible: false, color: Colors.black26),
          Align(
            alignment: Alignment.bottomCenter,
            child: _ProgressPanel(state: state, onRetry: _submit),
          ),
        ],
      ],
    );
  }
}

class _LocationRow extends StatelessWidget {
  const _LocationRow({
    required this.draft,
    required this.onPick,
    required this.onOpenSettings,
  });

  final CaptureDraft draft;
  final VoidCallback onPick;

  /// Opens the location settings (`service: true`) or the app's settings.
  final Future<void> Function({required bool service}) onOpenSettings;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final String status;
    if (draft.locating) {
      status = l10n.captureLocating;
    } else if (draft.hasLocation) {
      final accuracy = draft.fix?.accuracyM;
      status = switch (draft.source) {
        LocationSource.deviceGps =>
          accuracy == null
              ? l10n.captureLocationDeviceNoAccuracy
              : l10n.captureLocationDevice(accuracy.round()),
        LocationSource.exif => l10n.captureLocationExif,
        LocationSource.manual || null => l10n.captureLocationManual,
      };
    } else {
      status = switch (draft.locationFailure) {
        LocationFailure.denied => l10n.captureLocationDenied,
        LocationFailure.deniedForever => l10n.permissionLocationDeniedForever,
        LocationFailure.serviceDisabled => l10n.captureLocationServiceOff,
        LocationFailure.unavailable => l10n.captureLocationUnavailable,
        null => l10n.captureLocationMissing,
      };
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ListTile(
          key: const ValueKey('capture.location'),
          contentPadding: EdgeInsets.zero,
          leading: Icon(
            draft.hasLocation
                ? Icons.location_on_rounded
                : Icons.location_off_outlined,
            color: draft.hasLocation ? scheme.primary : scheme.error,
          ),
          title: Text(status, key: const ValueKey('capture.locationStatus')),
          trailing: draft.locating
              ? const SizedBox(
                  width: 20,
                  height: 20,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : null,
        ),
        if (!draft.locating && !draft.hasLocation)
          if (draft.locationFailure
              case LocationFailure.deniedForever ||
                  LocationFailure.serviceDisabled)
            Align(
              alignment: Alignment.centerLeft,
              child: TertiaryButton(
                key: const ValueKey('capture.locationSettings'),
                label: draft.locationFailure == LocationFailure.serviceDisabled
                    ? l10n.permissionOpenLocationSettings
                    : l10n.permissionOpenAppSettings,
                icon: Icons.settings_outlined,
                onPressed: () => unawaited(
                  onOpenSettings(
                    service:
                        draft.locationFailure ==
                        LocationFailure.serviceDisabled,
                  ),
                ),
              ),
            ),
        if (!draft.locating)
          Align(
            alignment: Alignment.centerLeft,
            child: draft.hasLocation
                ? TertiaryButton(
                    key: const ValueKey('capture.pickLocation'),
                    label: l10n.captureChangeLocation,
                    icon: Icons.map_outlined,
                    onPressed: onPick,
                  )
                : SecondaryButton(
                    key: const ValueKey('capture.pickLocation'),
                    label: l10n.capturePickLocation,
                    icon: Icons.add_location_alt_outlined,
                    onPressed: onPick,
                  ),
          ),
      ],
    );
  }
}

class _Extras extends ConsumerWidget {
  const _Extras({
    required this.draft,
    required this.note,
    required this.onPickSpecies,
  });

  final CaptureDraft draft;
  final TextEditingController note;
  final VoidCallback onPickSpecies;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final controller = ref.read(captureControllerProvider.notifier);
    final categories = ref.watch(speciesCategoriesProvider).value ?? const [];
    final species = draft.species;
    final textTheme = Theme.of(context).textTheme;
    return ExpansionTile(
      key: const ValueKey('capture.extras'),
      tilePadding: EdgeInsets.zero,
      childrenPadding: const EdgeInsets.only(bottom: CircuifSpacing.lg),
      expandedCrossAxisAlignment: CrossAxisAlignment.stretch,
      initiallyExpanded: draft.categoryCode != null || species != null,
      title: Text(l10n.captureExtrasTitle),
      children: [
        Text(l10n.captureCategoryLabel, style: textTheme.labelLarge),
        const SizedBox(height: CircuifSpacing.xs),
        Wrap(
          spacing: CircuifSpacing.sm,
          children: [
            for (final c in categories)
              SelectChip(
                key: ValueKey('capture.category.${c.code}'),
                label: c.nameTr,
                selected: draft.categoryCode == c.code,
                onSelected: (selected) =>
                    controller.setCategory(selected ? c.code : null),
              ),
          ],
        ),
        const SizedBox(height: CircuifSpacing.md),
        ListTile(
          key: const ValueKey('capture.species'),
          contentPadding: EdgeInsets.zero,
          leading: const Icon(Icons.travel_explore_rounded),
          title: Text(
            species == null ? l10n.captureSpeciesQuestion : species.displayName,
          ),
          subtitle: species == null || species.commonNameTr == null
              ? null
              : ScientificName(species.scientificName),
          trailing: species == null
              ? const Icon(Icons.chevron_right_rounded)
              : IconButton(
                  key: const ValueKey('capture.species.clear'),
                  tooltip: l10n.captureSpeciesClear,
                  icon: const Icon(Icons.close_rounded),
                  onPressed: () => controller.setSpecies(null),
                ),
          onTap: onPickSpecies,
        ),
        const SizedBox(height: CircuifSpacing.md),
        TextField(
          key: const ValueKey('capture.note'),
          controller: note,
          minLines: 2,
          maxLines: 5,
          maxLength: maxObservationNoteLength,
          onChanged: controller.setNote,
          buildCounter: (
            context, {
            required currentLength,
            required isFocused,
            maxLength,
          }) => Text(l10n.captureNoteCounter(currentLength)),
          decoration: InputDecoration(labelText: l10n.captureNoteLabel),
        ),
        const SizedBox(height: CircuifSpacing.md),
        Text(l10n.captureVisibilityLabel, style: textTheme.labelLarge),
        const SizedBox(height: CircuifSpacing.xs),
        SegmentedButton<ContentVisibility>(
          key: const ValueKey('capture.visibility'),
          showSelectedIcon: false,
          segments: [
            for (final v in const [
              ContentVisibility.public,
              ContentVisibility.followers,
              ContentVisibility.private,
            ])
              ButtonSegment(
                value: v,
                label: Text(
                  contentVisibilityLabel(l10n, v),
                  key: ValueKey('capture.visibility.${v.wire}'),
                ),
              ),
          ],
          selected: {draft.visibility},
          onSelectionChanged: (values) =>
              controller.setVisibility(values.first),
        ),
        const SizedBox(height: CircuifSpacing.md),
        Text(l10n.captureLocationVisibilityLabel, style: textTheme.labelLarge),
        const SizedBox(height: CircuifSpacing.xs),
        SegmentedButton<LocationVisibility>(
          key: const ValueKey('capture.locationVisibility'),
          showSelectedIcon: false,
          segments: [
            for (final v in const [
              LocationVisibility.exact,
              LocationVisibility.generalized,
              LocationVisibility.hidden,
            ])
              ButtonSegment(
                value: v,
                label: Text(
                  locationVisibilityLabel(l10n, v),
                  key: ValueKey('capture.locationVisibility.${v.wire}'),
                ),
              ),
          ],
          selected: {draft.locationVisibility},
          onSelectionChanged: (values) =>
              controller.setLocationVisibility(values.first),
        ),
        const SizedBox(height: CircuifSpacing.xs),
        Text(l10n.captureLocationVisibilityHelper, style: textTheme.bodySmall),
      ],
    );
  }
}

// ---------------------------------------------------------------- step C

class _ProgressPanel extends ConsumerWidget {
  const _ProgressPanel({required this.state, required this.onRetry});

  final CaptureState state;
  final Future<void> Function() onRetry;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final controller = ref.read(captureControllerProvider.notifier);
    final error = state.error;
    final progress = state.progress;
    final stageText = switch (state.stage) {
      SubmitStage.preparing => l10n.captureStagePreparing,
      SubmitStage.requesting => l10n.captureStageRequesting,
      SubmitStage.uploading => l10n.captureStageUploading(
        ((progress ?? 0) * 100).round(),
      ),
      SubmitStage.saving => l10n.captureStageSaving,
    };
    return Material(
      key: const ValueKey('capture.progress'),
      elevation: 8,
      borderRadius: const BorderRadius.vertical(
        top: Radius.circular(CircuifRadii.xl),
      ),
      child: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.all(CircuifSpacing.xxl),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                stageText,
                key: const ValueKey('capture.stage'),
                style: Theme.of(context).textTheme.titleMedium,
              ),
              const SizedBox(height: CircuifSpacing.md),
              if (error == null) ...[
                LinearProgressIndicator(
                  value: state.stage == SubmitStage.uploading ? progress : null,
                ),
                // Minimise: the upload goes on while the user uses the
                // other tabs; the "Ekle" tab shows its progress.
                if (StatefulNavigationShell.maybeOf(context) case final shell?)
                  Padding(
                    padding: const EdgeInsets.only(top: CircuifSpacing.md),
                    child: TertiaryButton(
                      key: const ValueKey('capture.minimize'),
                      label: l10n.uploadMinimize,
                      icon: Icons.expand_more_rounded,
                      onPressed: () => shell.goBranch(ShellTab.feed),
                    ),
                  ),
              ] else ...[
                _ErrorText(state: state),
                const SizedBox(height: CircuifSpacing.lg),
                Row(
                  children: [
                    Expanded(
                      child: SecondaryButton(
                        key: const ValueKey('capture.cancel'),
                        label: state.fatal
                            ? l10n.captureDiscard
                            : l10n.commonEdit,
                        onPressed: state.fatal
                            ? controller.discard
                            : controller.backToReview,
                      ),
                    ),
                    if (!state.fatal) ...[
                      const SizedBox(width: CircuifSpacing.md),
                      Expanded(
                        child: _RetryButton(state: state, onRetry: onRetry),
                      ),
                    ],
                  ],
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

/// The error message of step C ("Bu fotoğraf yüklenemiyor..." for photos
/// the API does not accept).
class _ErrorText extends ConsumerWidget {
  const _ErrorText({required this.state});

  final CaptureState state;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final error = state.error!;
    final retryAt = state.retryAt;
    return _Countdown(
      until: retryAt,
      builder: (context, secondsLeft) => Text(
        state.fatal
            ? l10n.captureUnsupportedPhoto
            : problemMessage(
                l10n,
                error,
                rateLimitSecondsLeft: retryAt == null ? null : secondsLeft,
              ),
        key: const ValueKey('capture.error'),
        style: TextStyle(color: Theme.of(context).colorScheme.error),
      ),
    );
  }
}

class _RetryButton extends StatelessWidget {
  const _RetryButton({required this.state, required this.onRetry});

  final CaptureState state;
  final Future<void> Function() onRetry;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return _Countdown(
      until: state.retryAt,
      builder: (context, secondsLeft) => PrimaryButton(
        key: const ValueKey('capture.retry'),
        label: l10n.commonRetry,
        onPressed: secondsLeft > 0 ? null : onRetry,
      ),
    );
  }
}

/// Rebuilds every second with the whole seconds left until [until]
/// (0 when [until] is `null` or reached).
class _Countdown extends ConsumerStatefulWidget {
  const _Countdown({required this.until, required this.builder});

  final DateTime? until;
  final Widget Function(BuildContext context, int secondsLeft) builder;

  @override
  ConsumerState<_Countdown> createState() => _CountdownState();
}

class _CountdownState extends ConsumerState<_Countdown> {
  Timer? _timer;

  int _secondsLeft() {
    final until = widget.until;
    if (until == null) {
      return 0;
    }
    final left = until.difference(ref.read(clockProvider).now());
    return left.isNegative ? 0 : (left.inMilliseconds / 1000).ceil();
  }

  void _sync() {
    _timer?.cancel();
    _timer = null;
    if (_secondsLeft() > 0) {
      _timer = Timer.periodic(const Duration(seconds: 1), (timer) {
        if (!mounted) {
          return;
        }
        setState(() {});
        if (_secondsLeft() <= 0) {
          timer.cancel();
        }
      });
    }
  }

  @override
  void initState() {
    super.initState();
    _sync();
  }

  @override
  void didUpdateWidget(covariant _Countdown oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.until != widget.until) {
      _sync();
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.builder(context, _secondsLeft());
}
