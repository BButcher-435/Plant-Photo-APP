/// S11 species detail.
library;

import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/encyclopedia/presentation/encyclopedia_state.dart';
import 'package:circuif/features/encyclopedia/presentation/species_widgets.dart';
import 'package:circuif/features/map/presentation/show_on_map.dart';
import 'package:circuif/features/posts/presentation/widgets/observation_card.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:circuif/features/upload/upload_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:intl/intl.dart';
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

/// Turkish name of the taxon [rank] for the taxonomy table, `null` (row
/// hidden) when the API gave none or an unknown value.
String? taxonRankLabel(AppLocalizations l10n, TaxonRank? rank) =>
    switch (rank) {
      TaxonRank.kingdom => l10n.socialTaxonRankKingdom,
      TaxonRank.phylum => l10n.socialTaxonRankPhylum,
      TaxonRank.className => l10n.socialTaxonRankClass,
      TaxonRank.order => l10n.socialTaxonRankOrder,
      TaxonRank.family => l10n.socialTaxonRankFamily,
      TaxonRank.genus => l10n.socialTaxonRankGenus,
      TaxonRank.species => l10n.socialTaxonRankSpecies,
      TaxonRank.subspecies => l10n.socialTaxonRankSubspecies,
      TaxonRank.variety => l10n.socialTaxonRankVariety,
      TaxonRank.form => l10n.socialTaxonRankForm,
      TaxonRank.unknown || null => null,
    };

/// Encyclopedia page of [speciesId]: reference images with credits, names,
/// chips, sensitive note, endemic region, description, taxonomy, active
/// months, rarity, GBIF link, bookmark and the species' public
/// observations (reusable `ObservationCard`).
///
/// Keys: `speciesDetail.screen`, `speciesDetail.bookmark`,
/// `speciesDetail.image.<id>`, `speciesDetail.months`,
/// `speciesDetail.month.<1-12>.<on|off>`, `speciesDetail.rarity`,
/// `speciesDetail.sensitive`, `speciesDetail.gbif`,
/// `speciesDetail.showOnMap`, `speciesDetail.observe`,
/// `speciesDetail.notFound`, `speciesObservations.observation.<id>`.
class SpeciesDetailScreen extends ConsumerWidget {
  /// Creates the screen.
  const SpeciesDetailScreen({super.key, required this.speciesId});

  /// The species.
  final String speciesId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final detail = ref.watch(speciesDetailProvider(speciesId));
    return Scaffold(
      key: const ValueKey('speciesDetail.screen'),
      appBar: AppBar(
        title: Text(
          detail.value?.summary.commonNameTr ??
              detail.value?.summary.scientificName ??
              l10n.socialSpeciesTitle,
        ),
        actions: [if (detail.hasValue) _BookmarkButton(speciesId: speciesId)],
      ),
      body: switch (detail) {
        AsyncValue(:final value?) => PagedListView<ObservationCardOut>(
          provider: speciesObservationsPagerProvider(speciesId),
          keyPrefix: 'speciesObservations',
          padding: const EdgeInsets.only(bottom: CircuifSpacing.lg),
          errorMessage: (context, error) => problemMessage(l10n, error),
          header: _DetailBody(detail: value),
          empty: Padding(
            padding: const EdgeInsets.all(CircuifSpacing.lg),
            child: Text(
              l10n.socialSpeciesObservationsEmpty,
              key: const ValueKey('speciesObservations.empty'),
            ),
          ),
          itemBuilder: (context, card) => Padding(
            padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.lg),
            child: ObservationCard(
              data: ObservationCardData.fromCard(card),
              keyPrefix: 'speciesObservations',
              showObserver: true,
            ),
          ),
        ),
        AsyncError(:final error) =>
          error is ProblemException && error.status == 404
              ? EmptyView(
                  key: const ValueKey('speciesDetail.notFound'),
                  icon: Icons.search_off_rounded,
                  message: l10n.socialSpeciesNotFound,
                )
              : ErrorView(
                  key: const ValueKey('speciesDetail.error'),
                  retryKey: const ValueKey('speciesDetail.error.retry'),
                  message: problemMessage(l10n, error),
                  onRetry: () =>
                      ref.invalidate(speciesDetailProvider(speciesId)),
                ),
        _ => const LoadingView(key: ValueKey('speciesDetail.loading')),
      },
    );
  }
}

class _BookmarkButton extends ConsumerStatefulWidget {
  const _BookmarkButton({required this.speciesId});

  final String speciesId;

  @override
  ConsumerState<_BookmarkButton> createState() => _BookmarkButtonState();
}

class _BookmarkButtonState extends ConsumerState<_BookmarkButton> {
  bool? _override;
  bool _busy = false;

  Future<void> _toggle(bool current) async {
    final l10n = AppLocalizations.of(context);
    final repo = ref.read(speciesRepositoryProvider);
    final next = !current;
    setState(() {
      _override = next;
      _busy = true;
    });
    try {
      if (next) {
        await repo.bookmark(widget.speciesId);
      } else {
        await repo.unbookmark(widget.speciesId);
      }
      if (mounted) {
        showAppSnackBar(
          context,
          next ? l10n.socialSpeciesBookmarked : l10n.socialSpeciesUnbookmarked,
        );
      }
    } on Object catch (error) {
      if (mounted) {
        setState(() => _override = current);
        showAppSnackBar(context, problemMessage(l10n, error), isError: true);
      }
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final state = ref.watch(speciesBookmarkProvider(widget.speciesId));
    final bookmarked = _override ?? state.value;
    if (bookmarked == null) {
      return const SizedBox.shrink();
    }
    return IconButton(
      key: const ValueKey('speciesDetail.bookmark'),
      tooltip: bookmarked
          ? l10n.socialSpeciesUnbookmark
          : l10n.socialSpeciesBookmark,
      onPressed: _busy ? null : () => _toggle(bookmarked),
      icon: Icon(
        bookmarked ? Icons.bookmark_rounded : Icons.bookmark_border_rounded,
      ),
    );
  }
}

class _DetailBody extends ConsumerWidget {
  const _DetailBody({required this.detail});

  final SpeciesDetail detail;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final colors = CircuifColors.of(context);
    final s = detail.summary;
    final categories =
        ref.watch(speciesCategoriesProvider).value ?? const <CategoryOut>[];
    String? categoryName;
    for (final c in categories) {
      if (c.code == s.categoryCode) {
        categoryName = c.nameTr;
      }
    }
    final images = [...detail.images]
      ..sort((a, b) => (b.isPrimary ? 1 : 0) - (a.isPrimary ? 1 : 0));
    final gbif = detail.externalRefs['gbif_key'];
    final taxonomy = <(String, String?)>[
      (l10n.socialTaxonRank, taxonRankLabel(l10n, detail.taxonRank)),
      (l10n.socialTaxonKingdom, detail.kingdom),
      (l10n.socialTaxonPhylum, detail.phylum),
      (l10n.socialTaxonClass, detail.className),
      (l10n.socialTaxonOrder, detail.orderName),
      (l10n.socialTaxonFamily, detail.family),
      (l10n.socialTaxonGenus, detail.genus),
    ].where((row) => row.$2 != null && row.$2!.trim().isNotEmpty).toList();
    final months = detail.activeMonths ?? const <int>[];
    final rarity = (detail.rarityScore * 5).ceil().clamp(0, 5);
    final header = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (images.isEmpty)
          RemoteImage(
            url: s.coverImageUrl,
            height: 240,
            width: double.infinity,
            categoryCode: s.categoryCode,
          )
        else
          _ImageCarousel(images: images, categoryCode: s.categoryCode),
        Padding(
          padding: const EdgeInsets.all(CircuifSpacing.lg),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                s.commonNameTr ?? s.scientificName,
                style: theme.textTheme.headlineSmall,
              ),
              ScientificName(
                s.scientificName,
                style: theme.textTheme.titleMedium,
              ),
              if (s.commonNameEn != null)
                Text(s.commonNameEn!, style: theme.textTheme.bodySmall),
              const SizedBox(height: CircuifSpacing.sm),
              Wrap(
                spacing: CircuifSpacing.xs,
                runSpacing: CircuifSpacing.xs,
                children: [
                  if (categoryName != null)
                    InfoChip(
                      label: categoryName,
                      icon: CircuifColors.categoryIcon(s.categoryCode),
                    ),
                  ...speciesChips(
                    l10n,
                    endemic: s.isEndemic,
                    protected: s.isProtected,
                    iucn: s.iucnStatus,
                  ),
                ],
              ),
            ],
          ),
        ),
      ],
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (s.isEndemic || s.isProtected)
          IridescentBorder(radius: 0, child: header)
        else
          header,
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.lg),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Wrap(
                spacing: CircuifSpacing.sm,
                runSpacing: CircuifSpacing.sm,
                children: [
                  SecondaryButton(
                    key: const ValueKey('speciesDetail.showOnMap'),
                    label: l10n.socialSpeciesShowOnMap,
                    icon: Icons.map_outlined,
                    onPressed: () => showSpeciesOnMap(context, ref, s),
                  ),
                  PrimaryButton(
                    key: const ValueKey('speciesDetail.observe'),
                    label: l10n.socialSpeciesObserve,
                    icon: Icons.add_a_photo_outlined,
                    onPressed: () {
                      ref
                          .read(captureControllerProvider.notifier)
                          .preselectSpecies(s);
                      context.go(AppRoutes.capture);
                    },
                  ),
                ],
              ),
              const SizedBox(height: CircuifSpacing.md),
              if (s.isLocationSensitive)
                Padding(
                  padding: const EdgeInsets.only(bottom: CircuifSpacing.sm),
                  child: Row(
                    key: const ValueKey('speciesDetail.sensitive'),
                    children: [
                      Icon(Icons.shield_outlined, color: colors.accentAmber),
                      const SizedBox(width: CircuifSpacing.sm),
                      Expanded(child: Text(l10n.socialSpeciesSensitive)),
                    ],
                  ),
                ),
              if (detail.endemicRegion != null)
                Padding(
                  padding: const EdgeInsets.only(bottom: CircuifSpacing.sm),
                  child: Text(
                    l10n.socialSpeciesEndemicRegion(detail.endemicRegion!),
                    style: theme.textTheme.titleSmall,
                  ),
                ),
              if (detail.description != null)
                Text(detail.description!, style: theme.textTheme.bodyMedium),
              if (taxonomy.isNotEmpty) ...[
                const SizedBox(height: CircuifSpacing.lg),
                Text(
                  l10n.socialSpeciesTaxonomy,
                  style: theme.textTheme.titleMedium,
                ),
                const SizedBox(height: CircuifSpacing.xs),
                for (final (label, value) in taxonomy)
                  Padding(
                    padding: const EdgeInsets.symmetric(
                      vertical: CircuifSpacing.xxs,
                    ),
                    child: Row(
                      children: [
                        SizedBox(
                          width: 110,
                          child: Text(label, style: theme.textTheme.bodySmall),
                        ),
                        Expanded(child: Text(value!)),
                      ],
                    ),
                  ),
              ],
              if (months.isNotEmpty) ...[
                const SizedBox(height: CircuifSpacing.lg),
                Text(
                  l10n.socialSpeciesActiveMonths,
                  style: theme.textTheme.titleMedium,
                ),
                const SizedBox(height: CircuifSpacing.sm),
                Row(
                  key: const ValueKey('speciesDetail.months'),
                  children: [
                    for (var m = 1; m <= 12; m++)
                      Expanded(
                        child: Container(
                          key: ValueKey(
                            'speciesDetail.month.$m.${months.contains(m) ? 'on' : 'off'}',
                          ),
                          margin: const EdgeInsets.symmetric(horizontal: 1),
                          padding: const EdgeInsets.symmetric(
                            vertical: CircuifSpacing.xs,
                          ),
                          decoration: BoxDecoration(
                            color: months.contains(m)
                                ? colors.emerald
                                : colors.textTertiary.withValues(alpha: 0.15),
                            borderRadius: BorderRadius.circular(
                              CircuifRadii.xs,
                            ),
                          ),
                          child: Text(
                            DateFormat.MMM('tr')
                                .format(DateTime(2026, m))
                                .characters
                                .first,
                            textAlign: TextAlign.center,
                            style: theme.textTheme.labelSmall?.copyWith(
                              color: months.contains(m)
                                  ? Colors.white
                                  : colors.textSecondary,
                            ),
                          ),
                        ),
                      ),
                  ],
                ),
              ],
              const SizedBox(height: CircuifSpacing.lg),
              Row(
                key: const ValueKey('speciesDetail.rarity'),
                children: [
                  Text(
                    l10n.socialSpeciesRarity,
                    style: theme.textTheme.titleMedium,
                  ),
                  const SizedBox(width: CircuifSpacing.md),
                  for (var i = 1; i <= 5; i++)
                    Icon(
                      i <= rarity ? Icons.circle : Icons.circle_outlined,
                      size: 14,
                      color: colors.emerald,
                    ),
                ],
              ),
              if (gbif != null) ...[
                const SizedBox(height: CircuifSpacing.sm),
                TertiaryButton(
                  key: const ValueKey('speciesDetail.gbif'),
                  label: l10n.socialSpeciesGbif,
                  icon: Icons.open_in_new_rounded,
                  onPressed: () => unawaited(
                    launchUrl(
                      Uri.https('www.gbif.org', '/species/$gbif'),
                      mode: LaunchMode.externalApplication,
                    ),
                  ),
                ),
              ],
              const SizedBox(height: CircuifSpacing.lg),
              Text(
                l10n.socialSpeciesObservations,
                style: theme.textTheme.titleMedium,
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class _ImageCarousel extends StatefulWidget {
  const _ImageCarousel({required this.images, required this.categoryCode});

  final List<ReferenceImageOut> images;
  final String categoryCode;

  @override
  State<_ImageCarousel> createState() => _ImageCarouselState();
}

class _ImageCarouselState extends State<_ImageCarousel> {
  int _index = 0;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final image = widget.images[_index.clamp(0, widget.images.length - 1)];
    final attribution = image.attribution;
    final license = image.license;
    final source = image.sourceUrl;
    final sourceUri = source == null ? null : Uri.tryParse(source);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SizedBox(
          height: 260,
          child: PageView.builder(
            itemCount: widget.images.length,
            onPageChanged: (i) => setState(() => _index = i),
            itemBuilder: (context, i) => RemoteImage(
              key: ValueKey('speciesDetail.image.${widget.images[i].id}'),
              url: widget.images[i].url,
              width: double.infinity,
              height: 260,
              categoryCode: widget.categoryCode,
            ),
          ),
        ),
        if (attribution != null || sourceUri != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(
              CircuifSpacing.lg,
              CircuifSpacing.xs,
              CircuifSpacing.lg,
              0,
            ),
            child: Row(
              children: [
                if (attribution != null)
                  Expanded(
                    child: Text(
                      license == null
                          ? l10n.socialSpeciesPhotoCreditShort(attribution)
                          : l10n.socialSpeciesPhotoCredit(attribution, license),
                      style: theme.textTheme.bodySmall,
                    ),
                  )
                else
                  const Spacer(),
                if (sourceUri != null &&
                    (sourceUri.scheme == 'https' || sourceUri.scheme == 'http'))
                  TertiaryButton(
                    label: l10n.socialSpeciesPhotoSource,
                    icon: Icons.open_in_new_rounded,
                    onPressed: () => unawaited(
                      launchUrl(
                        sourceUri,
                        mode: LaunchMode.externalApplication,
                      ),
                    ),
                  ),
              ],
            ),
          ),
      ],
    );
  }
}
