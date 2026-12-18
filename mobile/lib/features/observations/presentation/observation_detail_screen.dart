/// S09 observation detail.
library;

import 'dart:async';

import 'package:circuif/app/photo_viewer_screen.dart';
import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/l10n/enum_labels.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/observations/observations_providers.dart';
import 'package:circuif/features/observations/presentation/observation_location_view.dart';
import 'package:circuif/features/observations/presentation/observation_sync.dart';
import 'package:circuif/features/observations/presentation/observation_widgets.dart';
import 'package:circuif/features/social_graph/presentation/report_sheet.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// S09: one observation. The owner gets status tracking (polling per
/// API_NOTES.md 9.3), the visibility change and delete; other users get
/// "Şikayet et" (`obsDetail.report`).
class ObservationDetailScreen extends ConsumerStatefulWidget {
  /// Creates the screen for [observationId].
  const ObservationDetailScreen({super.key, required this.observationId});

  /// The observation id.
  final String observationId;

  @override
  ConsumerState<ObservationDetailScreen> createState() =>
      _ObservationDetailScreenState();
}

class _ObservationDetailScreenState
    extends ConsumerState<ObservationDetailScreen> {
  ObservationOut? _observation;
  Object? _error;
  bool _loading = true;
  bool _busy = false;
  Timer? _poll;
  int _pollIndex = 0;
  bool _pollExhausted = false;
  bool _imageRefetched = false;

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  @override
  void dispose() {
    _poll?.cancel();
    super.dispose();
  }

  bool _isOwner(ObservationOut o) {
    final me = ref.read(currentUserProvider);
    if (me == null) {
      return false;
    }
    return o.user?.id == me.id || o.requestedLocationVisibility != null;
  }

  Future<void> _load() async {
    setState(() {
      _loading = _observation == null;
      _error = null;
    });
    try {
      final o = await ref
          .read(observationRepositoryProvider)
          .get(widget.observationId);
      if (!mounted) {
        return;
      }
      setState(() {
        _observation = o;
        _loading = false;
      });
      _schedulePoll();
    } on ApiException catch (e) {
      if (!mounted) {
        return;
      }
      setState(() {
        _error = e;
        _loading = false;
      });
    }
  }

  bool get _visible {
    final route = ModalRoute.of(context);
    final lifecycle = WidgetsBinding.instance.lifecycleState;
    return (route?.isCurrent ?? true) &&
        (lifecycle == null || lifecycle == AppLifecycleState.resumed);
  }

  void _schedulePoll() {
    _poll?.cancel();
    final o = _observation;
    if (o == null || !_isOwner(o) || !isTransientStatus(o.status)) {
      return;
    }
    final delay = observationPollDelay(_pollIndex);
    if (delay == null) {
      setState(() => _pollExhausted = true);
      return;
    }
    _poll = Timer(delay, () async {
      _pollIndex++;
      if (!mounted) {
        return;
      }
      if (!_visible) {
        _schedulePoll();
        return;
      }
      try {
        final fresh = await ref
            .read(observationRepositoryProvider)
            .get(widget.observationId);
        if (!mounted) {
          return;
        }
        setState(() => _observation = fresh);
        ref
            .read(observationChangesProvider.notifier)
            .emit(ObservationUpdated(fresh));
      } on SessionExpiredException {
        return;
      } on ApiException {
        if (!mounted) {
          return;
        }
      }
      _schedulePoll();
    });
  }

  Future<void> _delete() async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await showConfirmDialog(
      context,
      message: l10n.captureDeleteConfirm,
      confirmLabel: l10n.commonDelete,
      destructive: true,
    );
    if (!confirmed || !mounted) {
      return;
    }
    setState(() => _busy = true);
    try {
      await ref
          .read(observationRepositoryProvider)
          .delete(widget.observationId);
    } on ProblemException catch (e) {
      if (e.code != 'observation_not_found') {
        _failed(e);
        return;
      }
    } on ApiException catch (e) {
      _failed(e);
      return;
    }
    if (!mounted) {
      return;
    }
    _poll?.cancel();
    ref
        .read(observationChangesProvider.notifier)
        .emit(ObservationDeleted(widget.observationId));
    showAppSnackBar(context, l10n.captureDeleted);
    if (context.canPop()) {
      context.pop(true);
    } else {
      context.go(AppRoutes.feed);
    }
  }

  void _failed(ApiException e) {
    if (!mounted) {
      return;
    }
    setState(() => _busy = false);
    showAppSnackBar(
      context,
      problemMessage(AppLocalizations.of(context), e),
      isError: true,
    );
  }

  Future<void> _changeVisibility(ObservationOut o) async {
    final l10n = AppLocalizations.of(context);
    final update = await showCircuifBottomSheet<ObservationVisibilityUpdate>(
      context,
      builder: (context) => _VisibilitySheet(observation: o),
    );
    if (update == null || !mounted) {
      return;
    }
    setState(() => _busy = true);
    try {
      final updated = await ref
          .read(observationRepositoryProvider)
          .updateVisibility(o.id, update);
      if (!mounted) {
        return;
      }
      setState(() {
        _observation = updated;
        _busy = false;
      });
      ref
          .read(observationChangesProvider.notifier)
          .emit(ObservationUpdated(updated));
      showAppSnackBar(context, l10n.captureVisibilityUpdated);
    } on ApiException catch (e) {
      _failed(e);
    }
  }

  void _onImageError() {
    if (_imageRefetched) {
      return;
    }
    _imageRefetched = true;
    unawaited(_load());
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final o = _observation;
    final owner = o != null && _isOwner(o);
    return Scaffold(
      key: const ValueKey('obsDetail.screen'),
      appBar: AppBar(
        title: Text(l10n.captureDetailTitle),
        actions: [
          if (owner)
            PopupMenuButton<String>(
              key: const ValueKey('obsDetail.menu'),
              tooltip: l10n.captureMoreActions,
              enabled: !_busy,
              onSelected: (value) {
                if (value == 'visibility') {
                  unawaited(_changeVisibility(o));
                } else if (value == 'delete') {
                  unawaited(_delete());
                }
              },
              itemBuilder: (context) => [
                PopupMenuItem(
                  key: const ValueKey('obsDetail.changeVisibility'),
                  value: 'visibility',
                  child: Text(l10n.captureChangeVisibility),
                ),
                PopupMenuItem(
                  key: const ValueKey('obsDetail.delete'),
                  value: 'delete',
                  child: Text(l10n.commonDelete),
                ),
              ],
            )
          else if (o != null)
            PopupMenuButton<ReportTarget>(
              key: const ValueKey('obsDetail.menu'),
              tooltip: l10n.captureMoreActions,
              onSelected: (target) =>
                  unawaited(showReportSheet(context, target)),
              itemBuilder: (context) => [
                PopupMenuItem(
                  key: const ValueKey('obsDetail.report'),
                  value: ReportTarget.observation(o.id),
                  child: Text(l10n.captureReportObservation),
                ),
              ],
            ),
        ],
      ),
      body: _body(context, l10n, o, owner),
    );
  }

  Widget _body(
    BuildContext context,
    AppLocalizations l10n,
    ObservationOut? o,
    bool owner,
  ) {
    if (_loading) {
      return const LoadingView(key: ValueKey('obsDetail.loading'));
    }
    final error = _error;
    if (o == null) {
      if (error is ProblemException &&
          (error.code == 'observation_not_found' || error.status == 404)) {
        return EmptyView(
          key: const ValueKey('obsDetail.notFound'),
          icon: Icons.visibility_off_outlined,
          message: l10n.captureDetailNotFound,
        );
      }
      return ErrorView(
        key: const ValueKey('obsDetail.error'),
        message: problemMessage(l10n, error ?? const NetworkException()),
        retryKey: const ValueKey('obsDetail.error.retry'),
        onRetry: _load,
      );
    }
    final theme = Theme.of(context);
    final species = o.species;
    final shown = owner ? o.shownSpecies : species;
    final categories = ref.watch(speciesCategoriesProvider).value ?? const [];
    String? categoryName;
    for (final c in categories) {
      if (c.code == o.categoryCode) {
        categoryName = c.nameTr;
      }
    }
    final requested = o.requestedLocationVisibility;
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.only(bottom: CircuifSpacing.x3l),
        children: [
          GestureDetector(
            key: const ValueKey('obsDetail.photo'),
            onTap: o.media.displayUrl == null
                ? null
                : () => context.push(
                    AppRoutes.photo,
                    extra: PhotoViewerArgs(urls: [o.media.displayUrl]),
                  ),
            child: RemoteImage(
              url: o.media.displayUrl ?? o.media.thumbUrl,
              height: 280,
              width: double.infinity,
              categoryCode: o.categoryCode,
              onError: _onImageError,
            ),
          ),
          Padding(
            padding: const EdgeInsets.all(CircuifSpacing.lg),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                InkWell(
                  key: const ValueKey('obsDetail.species'),
                  onTap: shown == null
                      ? null
                      : () => context.push(AppRoutes.speciesDetail(shown.id)),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        observationSpeciesTitle(l10n, o, showSuggestion: owner),
                        style: theme.textTheme.titleLarge,
                      ),
                      if (shown != null && shown.commonNameTr != null)
                        ScientificName(shown.scientificName),
                    ],
                  ),
                ),
                const SizedBox(height: CircuifSpacing.sm),
                Wrap(
                  spacing: CircuifSpacing.sm,
                  runSpacing: CircuifSpacing.xs,
                  children: [
                    if (owner) ObservationStatusChip(status: o.status),
                    if (shown?.isEndemic ?? false) const EndemicChip(),
                    if (shown?.isProtected ?? false) const ProtectedChip(),
                  ],
                ),
                if (owner) ...[
                  const SizedBox(height: CircuifSpacing.md),
                  _StatusCard(observation: o, exhausted: _pollExhausted),
                ],
                if (o.status == ObservationStatus.verified &&
                    o.verificationMethod != null) ...[
                  const SizedBox(height: CircuifSpacing.md),
                  Text(
                    [
                      verificationMethodLabel(l10n, o.verificationMethod!),
                      if (o.verificationMethod ==
                              VerificationMethod.automatic &&
                          o.confidenceScore != null)
                        l10n.captureConfidence(
                          (o.confidenceScore! * 100).round(),
                        ),
                    ].join(' · '),
                    key: const ValueKey('obsDetail.verification'),
                  ),
                ],
                const SizedBox(height: CircuifSpacing.lg),
                _UserRow(observation: o),
                const Divider(height: CircuifSpacing.x3l),
                _Field(
                  label: l10n.captureObservedAtLabel,
                  value: formatAbsoluteDateTime(o.observedAt),
                ),
                _Field(
                  label: l10n.captureCreatedAt,
                  value: formatAbsoluteDateTime(o.createdAt),
                ),
                if (o.verifiedAt != null)
                  _Field(
                    label: l10n.captureVerifiedAt,
                    value: formatAbsoluteDateTime(o.verifiedAt!),
                  ),
                if (categoryName != null)
                  _Field(label: l10n.captureCategoryLabel, value: categoryName),
                if (owner)
                  _Field(
                    key: const ValueKey('obsDetail.visibility'),
                    label: l10n.captureVisibilityTitle,
                    value: contentVisibilityLabel(l10n, o.visibility),
                  ),
                if (o.note != null && o.note!.isNotEmpty) ...[
                  const SizedBox(height: CircuifSpacing.sm),
                  Text(o.note!, key: const ValueKey('obsDetail.note')),
                ],
                const Divider(height: CircuifSpacing.x3l),
                Text(
                  l10n.captureLocationTitle,
                  style: theme.textTheme.titleSmall,
                ),
                const SizedBox(height: CircuifSpacing.sm),
                ObservationLocationView(
                  location: o.location,
                  sensitive: observationIsSensitive(o),
                ),
                if (owner &&
                    requested != null &&
                    requested != o.location.visibility) ...[
                  const SizedBox(height: CircuifSpacing.sm),
                  Text(
                    l10n.captureRequestedLocation(
                      locationVisibilityLabel(l10n, requested),
                      locationVisibilityLabel(l10n, o.location.visibility),
                    ),
                    key: const ValueKey('obsDetail.requestedLocation'),
                    style: theme.textTheme.bodySmall,
                  ),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _Field extends StatelessWidget {
  const _Field({super.key, required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: CircuifSpacing.xs),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 150,
            child: Text(
              label,
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ),
          Expanded(child: Text(value)),
        ],
      ),
    );
  }
}

class _UserRow extends StatelessWidget {
  const _UserRow({required this.observation});

  final ObservationOut observation;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final user = observation.user;
    final name = user?.visibleName;
    return InkWell(
      key: const ValueKey('obsDetail.user'),
      onTap: user == null
          ? null
          : () => context.push(AppRoutes.userProfile(user.id)),
      child: Row(
        children: [
          UserAvatar(name: name, imageUrl: user?.avatarUrl, size: 36),
          const SizedBox(width: CircuifSpacing.sm),
          Text(name ?? l10n.commonAnonymousUser),
        ],
      ),
    );
  }
}

class _StatusCard extends StatelessWidget {
  const _StatusCard({required this.observation, required this.exhausted});

  final ObservationOut observation;
  final bool exhausted;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final o = observation;
    final reason = o.rejectionReason;
    final text = switch (o.status) {
      ObservationStatus.pending => l10n.captureStatusPendingText,
      ObservationStatus.processing => l10n.captureStatusProcessingText,
      ObservationStatus.expertReview => l10n.captureStatusExpertReviewText,
      ObservationStatus.verified => l10n.captureStatusVerifiedText,
      ObservationStatus.rejected => l10n.captureStatusRejectedText(
        reason == null
            ? l10n.coreUnknownValue
            : rejectionReasonLabel(l10n, reason),
      ),
      ObservationStatus.unknown => l10n.coreUnknownValue,
    };
    return CircuifCard(
      key: const ValueKey('obsDetail.status'),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (isTransientStatus(o.status)) ...[
            _Timeline(status: o.status),
            const SizedBox(height: CircuifSpacing.md),
          ],
          Text(text, key: const ValueKey('obsDetail.statusText')),
          if (exhausted && isTransientStatus(o.status)) ...[
            const SizedBox(height: CircuifSpacing.sm),
            Text(
              l10n.captureStatusSlow,
              key: const ValueKey('obsDetail.slow'),
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ],
        ],
      ),
    );
  }
}

/// Gönderildi -> Sırada -> İnceleniyor -> (result).
class _Timeline extends StatelessWidget {
  const _Timeline({required this.status});

  final ObservationStatus status;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final reached = switch (status) {
      ObservationStatus.pending => 1,
      ObservationStatus.processing => 2,
      _ => 3,
    };
    final steps = [
      l10n.captureTimelineSubmitted,
      l10n.coreStatusPending,
      l10n.coreStatusProcessing,
      l10n.coreStatusVerified,
    ];
    return Column(
      key: const ValueKey('obsDetail.timeline'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (var i = 0; i < steps.length; i++)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: CircuifSpacing.xxs),
            child: Row(
              children: [
                Icon(
                  i < reached
                      ? Icons.check_circle_rounded
                      : (i == reached
                            ? Icons.radio_button_checked_rounded
                            : Icons.radio_button_unchecked_rounded),
                  size: 20,
                  color: i <= reached ? scheme.primary : scheme.outline,
                ),
                const SizedBox(width: CircuifSpacing.sm),
                Text(steps[i]),
              ],
            ),
          ),
      ],
    );
  }
}

/// Bottom sheet that edits `visibility` and `location_visibility`; pops
/// with the changed fields only, or `null`.
class _VisibilitySheet extends StatefulWidget {
  const _VisibilitySheet({required this.observation});

  final ObservationOut observation;

  @override
  State<_VisibilitySheet> createState() => _VisibilitySheetState();
}

class _VisibilitySheetState extends State<_VisibilitySheet> {
  late ContentVisibility _visibility = switch (widget.observation.visibility) {
    ContentVisibility.unknown => ContentVisibility.public,
    final v => v,
  };
  late LocationVisibility _location =
      switch (widget.observation.requestedLocationVisibility) {
        null || LocationVisibility.unknown =>
          widget.observation.location.visibility == LocationVisibility.unknown
              ? LocationVisibility.generalized
              : widget.observation.location.visibility,
        final v => v,
      };

  void _save() {
    final o = widget.observation;
    final requested = o.requestedLocationVisibility ?? o.location.visibility;
    final visibilityChanged = _visibility != o.visibility;
    final locationChanged = _location != requested;
    if (!visibilityChanged && !locationChanged) {
      Navigator.of(context).pop();
      return;
    }
    Navigator.of(context).pop(
      ObservationVisibilityUpdate(
        visibility: visibilityChanged ? _visibility : null,
        locationVisibility: locationChanged ? _location : null,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final textTheme = Theme.of(context).textTheme;
    return Column(
      key: const ValueKey('obsDetail.visibilitySheet'),
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const SizedBox(height: CircuifSpacing.md),
        Text(l10n.captureChangeVisibility, style: textTheme.titleMedium),
        const SizedBox(height: CircuifSpacing.lg),
        Text(l10n.captureVisibilityLabel, style: textTheme.labelLarge),
        const SizedBox(height: CircuifSpacing.xs),
        SegmentedButton<ContentVisibility>(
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
                  key: ValueKey('obsDetail.visibility.${v.wire}'),
                ),
              ),
          ],
          selected: {_visibility},
          onSelectionChanged: (values) =>
              setState(() => _visibility = values.first),
        ),
        const SizedBox(height: CircuifSpacing.lg),
        Text(l10n.captureLocationVisibilityLabel, style: textTheme.labelLarge),
        const SizedBox(height: CircuifSpacing.xs),
        SegmentedButton<LocationVisibility>(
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
                  key: ValueKey('obsDetail.locationVisibility.${v.wire}'),
                ),
              ),
          ],
          selected: {_location},
          onSelectionChanged: (values) =>
              setState(() => _location = values.first),
        ),
        const SizedBox(height: CircuifSpacing.xs),
        Text(l10n.captureLocationVisibilityHelper, style: textTheme.bodySmall),
        const SizedBox(height: CircuifSpacing.lg),
        PrimaryButton(
          key: const ValueKey('obsDetail.visibility.save'),
          label: l10n.commonSave,
          onPressed: _save,
        ),
        const SizedBox(height: CircuifSpacing.lg),
      ],
    );
  }
}
