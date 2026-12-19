/// S24 expert review detail and decision (role `expert` only).
library;

import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/l10n/enum_labels.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/observations/presentation/observation_location_view.dart';
import 'package:circuif/features/review/domain/review_models.dart';
import 'package:circuif/features/review/presentation/review_labels.dart';
import 'package:circuif/features/review/presentation/review_queue_screen.dart';
import 'package:circuif/features/review/review_providers.dart';
import 'package:circuif/features/upload/presentation/species_picker_sheet.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// The review detail of an observation.
final reviewDetailProvider = FutureProvider.autoDispose
    .family<ReviewDetailOut, String>((ref, observationId) {
      ref.watch(sessionGenerationProvider);
      return ref.watch(reviewRepositoryProvider).detail(observationId);
    }, retry: (retryCount, error) => null);

/// The rejection reasons an expert may choose (SCREENS.md 0.6 order).
const List<RejectionReason> reviewRejectionReasons = [
  RejectionReason.duplicate,
  RejectionReason.notNature,
  RejectionReason.lowQuality,
  RejectionReason.misidentified,
  RejectionReason.outOfRange,
  RejectionReason.inappropriate,
  RejectionReason.other,
];

/// S24: everything an expert needs, an optional comment and the three
/// decisions (approve in two taps, correct and reject in three).
class ReviewDetailScreen extends ConsumerStatefulWidget {
  /// Creates the screen for [observationId].
  const ReviewDetailScreen({super.key, required this.observationId});

  /// The observation under review.
  final String observationId;

  @override
  ConsumerState<ReviewDetailScreen> createState() => _ReviewDetailScreenState();
}

class _ReviewDetailScreenState extends ConsumerState<ReviewDetailScreen> {
  final TextEditingController _comment = TextEditingController();
  bool _sending = false;
  bool _imageRefetched = false;

  @override
  void dispose() {
    _comment.dispose();
    super.dispose();
  }

  Future<bool> _confirm(String message) async {
    final l10n = AppLocalizations.of(context);
    final result = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(l10n.panelReviewConfirmTitle),
        content: Text(message),
        actions: [
          TextButton(
            key: const ValueKey('reviewDetail.cancel'),
            onPressed: () => Navigator.of(context).pop(false),
            child: Text(l10n.commonCancel),
          ),
          FilledButton(
            key: const ValueKey('reviewDetail.confirm'),
            onPressed: () => Navigator.of(context).pop(true),
            child: Text(l10n.panelReviewConfirm),
          ),
        ],
      ),
    );
    return result ?? false;
  }

  Future<void> _approve(ReviewDetailOut detail) async {
    final l10n = AppLocalizations.of(context);
    final species =
        detail.item.predictedSpecies ?? detail.item.suggestedSpecies;
    if (species == null) {
      return;
    }
    if (!await _confirm(l10n.panelReviewApproveConfirm(species.displayName))) {
      return;
    }
    await _send(
      ApproveDecision(versionId: detail.versionId, comment: _comment.text),
    );
  }

  Future<void> _correct(ReviewDetailOut detail) async {
    final l10n = AppLocalizations.of(context);
    final specialties = ref.read(currentUserProvider)?.specialties ?? const [];
    final category = detail.item.categoryCode;
    final picked = await showSpeciesPicker(
      context,
      initialCategory: category != null && specialties.contains(category)
          ? category
          : null,
      categoryLock: specialties.isEmpty ? null : specialties,
    );
    if (picked == null || !mounted) {
      return;
    }
    final name = picked.commonNameTr ?? picked.scientificName;
    if (!await _confirm(l10n.panelReviewCorrectConfirm(name))) {
      return;
    }
    await _send(
      CorrectAndApproveDecision(
        speciesId: picked.id,
        versionId: detail.versionId,
        comment: _comment.text,
      ),
    );
  }

  Future<void> _reject(ReviewDetailOut detail) async {
    final l10n = AppLocalizations.of(context);
    final reason = await showCircuifBottomSheet<RejectionReason>(
      context,
      builder: (context) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.all(CircuifSpacing.lg),
              child: Text(
                l10n.panelReviewRejectTitle,
                style: Theme.of(context).textTheme.titleMedium,
              ),
            ),
            for (final r in reviewRejectionReasons)
              ListTile(
                key: ValueKey('reviewDetail.reason.${r.wire}'),
                title: Text(rejectionReasonLabel(l10n, r)),
                onTap: () => Navigator.of(context).pop(r),
              ),
          ],
        ),
      ),
    );
    if (reason == null || !mounted) {
      return;
    }
    if (!await _confirm(
      l10n.panelReviewRejectConfirm(rejectionReasonLabel(l10n, reason)),
    )) {
      return;
    }
    await _send(
      RejectDecision(
        reason: reason,
        versionId: detail.versionId,
        comment: _comment.text,
      ),
    );
  }

  Future<void> _send(ReviewDecision decision) async {
    final l10n = AppLocalizations.of(context);
    setState(() => _sending = true);
    try {
      final result = await ref
          .read(reviewRepositoryProvider)
          .decide(widget.observationId, decision);
      if (!mounted) {
        return;
      }
      final copies = result.duplicateCopies.length;
      showAppSnackBar(
        context,
        copies == 0
            ? l10n.panelReviewDecisionSaved
            : '${l10n.panelReviewDecisionSaved} '
                  '${l10n.panelReviewDuplicateCopies(copies)}',
      );
      context.pop(ReviewDecided(widget.observationId));
    } on ProblemException catch (e) {
      if (mounted) {
        _handleProblem(e);
      }
    } on ApiException catch (e) {
      if (mounted) {
        showAppSnackBar(context, problemMessage(l10n, e), isError: true);
      }
    } finally {
      if (mounted) {
        setState(() => _sending = false);
      }
    }
  }

  void _handleProblem(ProblemException e) {
    final l10n = AppLocalizations.of(context);
    void leave(String message) {
      showAppSnackBar(context, message, isError: true);
      context.pop(ReviewDecided(widget.observationId));
    }

    switch (e.code) {
      case 'observation_not_found':
        leave(l10n.panelReviewGone);
      case 'not_reviewable':
        leave(l10n.panelReviewTaken);
      case 'own_observation':
        showAppSnackBar(context, l10n.panelReviewOwn, isError: true);
        context.pop();
      case 'stale_version':
        showAppSnackBar(context, l10n.panelReviewStale, isError: true);
        ref.invalidate(reviewDetailProvider(widget.observationId));
      case 'species_required':
        showAppSnackBar(
          context,
          l10n.panelReviewSpeciesRequired,
          isError: true,
        );
      case 'species_outside_specialty':
        showAppSnackBar(
          context,
          l10n.panelReviewOutsideSpecialty,
          isError: true,
        );
      case 'unknown_species':
        showAppSnackBar(context, l10n.panelReviewUnknownSpecies, isError: true);
      case 'permission_denied':
        leaveReviewPanel(context, ref);
      default:
        showAppSnackBar(context, problemMessage(l10n, e), isError: true);
    }
  }

  String _loadError(AppLocalizations l10n, Object error) => switch (error) {
    ProblemException(code: 'observation_not_found') => l10n.panelReviewGone,
    ProblemException(code: 'own_observation') => l10n.panelReviewOwn,
    _ => problemMessage(l10n, error),
  };

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final provider = reviewDetailProvider(widget.observationId);
    ref.listen(provider, (previous, next) {
      final error = next.error;
      if (error is ProblemException && error.code == 'permission_denied') {
        leaveReviewPanel(context, ref);
      }
    });
    final detail = ref.watch(provider);
    final loaded = detail.value;
    return Scaffold(
      appBar: AppBar(title: Text(l10n.panelReviewDetailTitle)),
      body: loaded != null
          ? _DetailBody(
              detail: loaded,
              comment: _comment,
              enabled: !_sending,
              onImageError: () {
                if (!_imageRefetched) {
                  _imageRefetched = true;
                  ref.invalidate(provider);
                }
              },
            )
          : detail.hasError
          ? ErrorView(
              key: const ValueKey('reviewDetail.error'),
              retryKey: const ValueKey('reviewDetail.error.retry'),
              message: _loadError(l10n, detail.error!),
              onRetry: () => ref.invalidate(provider),
            )
          : const LoadingView(key: ValueKey('reviewDetail.loading')),
      bottomNavigationBar: loaded == null
          ? null
          : _DecisionBar(
              detail: loaded,
              sending: _sending,
              onApprove: () => _approve(loaded),
              onCorrect: () => _correct(loaded),
              onReject: () => _reject(loaded),
            ),
    );
  }
}

class _DecisionBar extends StatelessWidget {
  const _DecisionBar({
    required this.detail,
    required this.sending,
    required this.onApprove,
    required this.onCorrect,
    required this.onReject,
  });

  final ReviewDetailOut detail;
  final bool sending;
  final VoidCallback onApprove;
  final VoidCallback onCorrect;
  final VoidCallback onReject;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final canApprove = detail.canApprove;
    return Material(
      elevation: 8,
      color: Theme.of(context).colorScheme.surface,
      child: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.all(CircuifSpacing.md),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (!canApprove)
                Padding(
                  padding: const EdgeInsets.only(bottom: CircuifSpacing.sm),
                  child: Text(
                    l10n.panelReviewApproveDisabled,
                    key: const ValueKey('reviewDetail.approveHint'),
                    style: Theme.of(context).textTheme.bodySmall,
                  ),
                ),
              Row(
                children: [
                  Expanded(
                    child: PrimaryButton(
                      key: const ValueKey('reviewDetail.approve'),
                      label: l10n.panelReviewApprove,
                      isLoading: sending,
                      onPressed: sending || !canApprove ? null : onApprove,
                    ),
                  ),
                  const SizedBox(width: CircuifSpacing.sm),
                  Expanded(
                    child: SecondaryButton(
                      key: const ValueKey('reviewDetail.correct'),
                      label: l10n.panelReviewCorrect,
                      onPressed: sending ? null : onCorrect,
                    ),
                  ),
                  const SizedBox(width: CircuifSpacing.sm),
                  Expanded(
                    child: PrimaryButton(
                      key: const ValueKey('reviewDetail.reject'),
                      label: l10n.panelReviewReject,
                      destructive: true,
                      onPressed: sending ? null : onReject,
                    ),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Section extends StatelessWidget {
  const _Section({super.key, required this.title, required this.children});

  final String title;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: CircuifSpacing.lg),
    child: CircuifCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(title, style: Theme.of(context).textTheme.titleSmall),
          const SizedBox(height: CircuifSpacing.sm),
          ...children,
        ],
      ),
    ),
  );
}

class _DetailBody extends StatelessWidget {
  const _DetailBody({
    required this.detail,
    required this.comment,
    required this.enabled,
    required this.onImageError,
  });

  final ReviewDetailOut detail;
  final TextEditingController comment;
  final bool enabled;
  final VoidCallback onImageError;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final text = Theme.of(context).textTheme;
    final item = detail.item;
    final predicted = item.predictedSpecies;
    final suggested = item.suggestedSpecies;
    final habitat = detail.habitat;
    final external = detail.externalReference;
    final region = detail.location.region;
    final public = detail.location.public;
    final area = region == null ? null : regionAreaText(region.resolution);

    return ListView(
      key: const ValueKey('reviewDetail.body'),
      padding: const EdgeInsets.all(CircuifSpacing.lg),
      children: [
        ClipRRect(
          borderRadius: CircuifRadii.mdAll,
          child: AspectRatio(
            aspectRatio: 4 / 3,
            child: InteractiveViewer(
              key: const ValueKey('reviewDetail.image'),
              child: RemoteImage(
                url: detail.displayUrl ?? item.thumbUrl,
                categoryCode: item.categoryCode,
                onError: onImageError,
              ),
            ),
          ),
        ),
        _Section(
          key: const ValueKey('reviewDetail.predictions'),
          title: l10n.panelReviewPrediction,
          children: [
            Text(
              predicted == null
                  ? l10n.panelReviewNoPrediction
                  : item.predictedConfidence == null
                  ? speciesLabel(predicted)
                  : '${speciesLabel(predicted)} · '
                        '${percentText(item.predictedConfidence!)}',
              style: text.titleMedium,
            ),
            if (predicted != null) ScientificName(predicted.scientificName),
            if (suggested != null)
              Text(l10n.panelReviewSuggestion(speciesLabel(suggested))),
            if (item.confidenceScore != null)
              Text(
                l10n.panelReviewTotalScore(percentText(item.confidenceScore!)),
              ),
            for (final p in detail.predictions)
              Text(
                '${p.species?.displayName ?? p.scientificName ?? ''} · '
                '${percentText(p.confidence)}',
                style: text.bodySmall,
              ),
            if (item.reasons.isNotEmpty) ...[
              const SizedBox(height: CircuifSpacing.xs),
              Wrap(
                spacing: CircuifSpacing.xs,
                runSpacing: CircuifSpacing.xs,
                children: [
                  for (final reason in item.reasons)
                    InfoChip(label: reviewReasonLabel(l10n, reason)),
                ],
              ),
            ],
          ],
        ),
        if (external != null)
          _Section(
            key: const ValueKey('reviewDetail.external'),
            title: l10n.panelReviewExternal,
            children: [
              Text(
                [
                  if (external.source != null) external.source!,
                  switch (external.matched) {
                    true => l10n.panelReviewMatched,
                    false => l10n.panelReviewNotMatched,
                    null => l10n.panelReviewUndecided,
                  },
                ].join(' · '),
              ),
              if (external.explanation != null)
                Text(external.explanation!, style: text.bodySmall),
            ],
          ),
        if (habitat != null)
          _Section(
            key: const ValueKey('reviewDetail.habitat'),
            title: l10n.panelReviewHabitat,
            children: [
              if (habitat.inside == true)
                Text(l10n.panelReviewInsideRange)
              else if (habitat.distanceKm != null)
                Text(l10n.panelReviewRangeDistance(habitat.distanceKm!))
              else
                Text(stepOutcomeLabel(l10n, habitat.outcome)),
              if (habitat.inSeason != null)
                Text(
                  habitat.inSeason!
                      ? l10n.panelReviewInSeason
                      : l10n.panelReviewOutOfSeason,
                ),
              if (habitat.explanation != null)
                Text(habitat.explanation!, style: text.bodySmall),
            ],
          ),
        _Section(
          key: const ValueKey('reviewDetail.location'),
          title: l10n.panelReviewLocation,
          children: [
            if (region != null) ...[
              ObservationLocationView(
                location: region.asLocation(),
                sensitive: true,
                keepCellResolution: true,
                height: 160,
              ),
              const SizedBox(height: CircuifSpacing.xs),
              Text(
                area == null
                    ? l10n.panelReviewRegion
                    : l10n.panelReviewRegionArea(area),
                style: text.bodySmall,
              ),
            ] else if (public != null)
              ObservationLocationView(
                location: public,
                sensitive: true,
                height: 160,
              ),
            if (item.exifDistanceKm != null)
              Text(
                l10n.panelReviewExifDistance(item.exifDistanceKm!),
                style: text.bodySmall,
              ),
          ],
        ),
        _Section(
          title: l10n.panelReviewMeta,
          children: [
            Text(
              l10n.panelReviewObservedAt(
                formatAbsoluteDateTime(detail.observedAt),
              ),
            ),
            Text(
              l10n.panelReviewCreatedAt(formatAbsoluteDateTime(item.createdAt)),
            ),
            Text(observationStatusLabel(l10n, detail.status)),
            if (item.isLocationSensitive) Text(l10n.panelReviewSensitive),
          ],
        ),
        if (detail.similar.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: CircuifSpacing.lg),
            child: Card(
              child: ExpansionTile(
                key: const ValueKey('reviewDetail.similar'),
                title: Text(l10n.panelReviewSimilar(detail.similar.length)),
                children: [
                  for (final s in detail.similar)
                    ListTile(
                      dense: true,
                      title: Text(
                        s.similarity == null
                            ? l10n.panelReviewSimilarUnknown
                            : l10n.panelReviewSimilarity(
                                percentText(s.similarity!),
                              ),
                      ),
                      subtitle: Text(
                        s.purpose == 'species_reference'
                            ? l10n.panelReviewReferenceImage
                            : [
                                if (s.observationStatus != null)
                                  observationStatusLabel(
                                    l10n,
                                    s.observationStatus!,
                                  ),
                                if (s.observationDeleted == true)
                                  l10n.panelReviewDeleted,
                              ].join(' · '),
                      ),
                    ),
                ],
              ),
            ),
          ),
        if (detail.trail.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: CircuifSpacing.lg),
            child: Card(
              child: ExpansionTile(
                key: const ValueKey('reviewDetail.trail'),
                title: Text(l10n.panelReviewTrail),
                expandedCrossAxisAlignment: CrossAxisAlignment.start,
                childrenPadding: const EdgeInsets.all(CircuifSpacing.md),
                children: [for (final t in detail.trail) _TrailEntry(entry: t)],
              ),
            ),
          ),
        const SizedBox(height: CircuifSpacing.lg),
        CircuifTextField(
          key: const ValueKey('reviewDetail.comment'),
          controller: comment,
          label: l10n.panelReviewComment,
          maxLength: ReviewDecision.commentMax,
          minLines: 2,
          maxLines: 4,
          enabled: enabled,
        ),
      ],
    );
  }
}

class _TrailEntry extends StatelessWidget {
  const _TrailEntry({required this.entry});

  final ReviewTrailEntryOut entry;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final text = Theme.of(context).textTheme;
    final parts = [
      stepOutcomeLabel(l10n, entry.outcome),
      if (entry.score != null) percentText(entry.score!),
      if (entry.durationMs != null) l10n.panelReviewDuration(entry.durationMs!),
    ];
    return Padding(
      padding: const EdgeInsets.only(bottom: CircuifSpacing.md),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            '${verificationStepLabel(l10n, entry.step)} · ${entry.ruleName}',
            style: text.titleSmall,
          ),
          Text(parts.join(' · '), style: text.bodySmall),
          if (entry.explanation != null)
            Text(entry.explanation!, style: text.bodySmall),
          for (final e in entry.details.entries)
            Padding(
              padding: const EdgeInsets.only(left: CircuifSpacing.lg),
              child: Text('${e.key}: ${e.value}', style: text.bodySmall),
            ),
        ],
      ),
    );
  }
}
