/// S23 expert review queue (role `expert` only).
library;

import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/review/domain/review_models.dart';
import 'package:circuif/features/review/presentation/review_labels.dart';
import 'package:circuif/features/review/review_providers.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// What S24 reports back to the queue when it closes after a decision.
final class ReviewDecided {
  /// The observation [observationId] left the queue.
  const ReviewDecided(this.observationId);

  /// The decided (or vanished) observation.
  final String observationId;
}

/// The queue for a category (`null`: every category in scope).
final reviewQueueProvider = NotifierProvider.autoDispose
    .family<CursorPager<ReviewQueueItem>, PagedState<ReviewQueueItem>, String?>(
      (category) => CursorPager<ReviewQueueItem>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(reviewRepositoryProvider);
          return (cursor) => repo.queue(category: category, cursor: cursor);
        },
        idOf: (item) => item.observationId,
      ),
    );

/// Leaves the expert panel after 403 `permission_denied` (the role
/// changed): back to the profile and a fresh `GET /auth/me`.
void leaveReviewPanel(BuildContext context, WidgetRef ref) {
  // Best effort: when the refresh fails the session keeps the current user
  // and the next sign-in or app start loads the role again; the panel is
  // left either way, so nothing waits for the result.
  ref.read(sessionControllerProvider.notifier).refreshUser().ignore();
  context.go(AppRoutes.profile);
}

/// S23: category chips of the expert's specialties and the queue, oldest
/// first.
class ReviewQueueScreen extends ConsumerStatefulWidget {
  /// Creates the screen.
  const ReviewQueueScreen({super.key});

  @override
  ConsumerState<ReviewQueueScreen> createState() => _ReviewQueueScreenState();
}

class _ReviewQueueScreenState extends ConsumerState<ReviewQueueScreen> {
  String? _category;

  Future<void> _open(ReviewQueueItem item) async {
    final provider = reviewQueueProvider(_category);
    var current = item;
    while (mounted) {
      final result = await context.push<ReviewDecided>(
        AppRoutes.reviewDetail(current.observationId),
      );
      if (result == null || !mounted) {
        return;
      }
      ref
          .read(provider.notifier)
          .removeWhere((it) => it.observationId == result.observationId);
      final remaining = ref.read(provider).items;
      if (remaining.isEmpty) {
        return;
      }
      current = remaining.first;
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final user = ref.watch(currentUserProvider);
    final specialties = user?.specialties ?? const <String>[];
    final categories = ref.watch(speciesCategoriesProvider).value ?? const [];
    String categoryName(String code) {
      for (final c in categories) {
        if (c.code == code) {
          return c.nameTr;
        }
      }
      return code;
    }

    final provider = reviewQueueProvider(_category);
    ref.listen(provider, (previous, next) {
      final error = next.firstError ?? next.moreError;
      if (error is ProblemException && error.code == 'permission_denied') {
        leaveReviewPanel(context, ref);
      }
    });
    final now = ref.watch(clockProvider).now();

    final header = Padding(
      padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.lg),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: CircuifSpacing.sm,
            children: [
              SelectChip(
                key: const ValueKey('review.category.all'),
                label: l10n.panelReviewAll,
                selected: _category == null,
                onSelected: (_) => setState(() => _category = null),
              ),
              for (final code in specialties)
                SelectChip(
                  key: ValueKey('review.category.$code'),
                  label: categoryName(code),
                  selected: _category == code,
                  onSelected: (_) => setState(() => _category = code),
                ),
            ],
          ),
          if (specialties.isEmpty)
            Padding(
              padding: const EdgeInsets.only(top: CircuifSpacing.sm),
              child: Text(
                l10n.panelReviewNoSpecialties,
                key: const ValueKey('review.noSpecialties'),
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ),
        ],
      ),
    );

    return Scaffold(
      appBar: AppBar(title: Text(l10n.panelReviewTitle)),
      body: PagedListView<ReviewQueueItem>(
        key: ValueKey('review.list.$_category'),
        provider: provider,
        keyPrefix: 'review',
        header: header,
        empty: EmptyView(
          key: const ValueKey('review.empty'),
          icon: Icons.task_alt_rounded,
          title: l10n.panelReviewEmpty,
        ),
        errorMessage: (context, error) => problemMessage(l10n, error),
        itemBuilder: (context, item) => Padding(
          padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.lg),
          child: _QueueRow(item: item, now: now, onTap: () => _open(item)),
        ),
      ),
    );
  }
}

class _QueueRow extends StatelessWidget {
  const _QueueRow({required this.item, required this.now, required this.onTap});

  final ReviewQueueItem item;
  final DateTime now;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final text = Theme.of(context).textTheme;
    final scheme = Theme.of(context).colorScheme;
    final predicted = item.predictedSpecies;
    final suggested = item.suggestedSpecies;
    final confidence = item.predictedConfidence;
    return CircuifCard(
      key: ValueKey('review.item.${item.observationId}'),
      onTap: onTap,
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          RemoteImage(
            url: item.thumbUrl,
            width: 72,
            height: 72,
            borderRadius: CircuifRadii.smAll,
            categoryCode: item.categoryCode,
          ),
          const SizedBox(width: CircuifSpacing.md),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  predicted == null
                      ? l10n.panelReviewNoPrediction
                      : confidence == null
                      ? speciesLabel(predicted)
                      : '${speciesLabel(predicted)} · ${percentText(confidence)}',
                  style: text.titleSmall,
                ),
                if (suggested != null)
                  Text(
                    l10n.panelReviewSuggestion(speciesLabel(suggested)),
                    style: text.bodySmall,
                  ),
                const SizedBox(height: CircuifSpacing.xs),
                Wrap(
                  spacing: CircuifSpacing.xs,
                  runSpacing: CircuifSpacing.xs,
                  children: [
                    for (final reason in item.reasons)
                      InfoChip(label: reviewReasonLabel(l10n, reason)),
                    if (item.isLocationSensitive)
                      InfoChip(
                        label: l10n.panelReviewSensitive,
                        foreground: scheme.tertiary,
                      ),
                  ],
                ),
                const SizedBox(height: CircuifSpacing.xs),
                Text(
                  waitingText(l10n, item.createdAt, now),
                  style: text.bodySmall,
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
