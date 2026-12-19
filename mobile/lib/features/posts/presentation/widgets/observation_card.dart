/// Reusable observation card (feed observation posts, species and profile
/// lists).
library;

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/presentation/widgets/author_line.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// What an [ObservationCard] shows; build it from any observation shape the
/// API returns.
final class ObservationCardData {
  /// Creates the data.
  const ObservationCardData({
    required this.id,
    required this.species,
    required this.categoryCode,
    required this.observedAt,
    required this.media,
    required this.locationVisibility,
    this.observer,
  });

  /// From the observation of an observation post.
  factory ObservationCardData.fromPost(PostObservationOut o) =>
      ObservationCardData(
        id: o.id,
        species: o.species,
        categoryCode: o.categoryCode,
        observedAt: o.observedAt,
        media: o.media,
        locationVisibility: o.location.visibility,
      );

  /// From an `ObservationCardOut` (species observations).
  factory ObservationCardData.fromCard(ObservationCardOut o) =>
      ObservationCardData(
        id: o.id,
        species: o.species,
        categoryCode: o.species.categoryCode,
        observedAt: o.observedAt,
        media: o.media,
        locationVisibility: o.location?.visibility ?? LocationVisibility.hidden,
        observer: o.observer,
      );

  /// From an `ObservationOut` (own or another user's observation).
  factory ObservationCardData.fromObservation(ObservationOut o) =>
      ObservationCardData(
        id: o.id,
        species: o.shownSpecies,
        categoryCode: o.categoryCode,
        observedAt: o.observedAt,
        media: o.media,
        locationVisibility: o.location.visibility,
        observer: o.user,
      );

  /// Observation id.
  final String id;

  /// Species brief (`null` when unidentified).
  final ObservationSpeciesOut? species;

  /// Category code.
  final String? categoryCode;

  /// `observed_at`.
  final DateTime observedAt;

  /// Photo URLs.
  final ObservationMediaOut media;

  /// The applied location visibility (text only; cards never draw maps).
  final LocationVisibility locationVisibility;

  /// Observer, shown when the card stands alone.
  final PublicUserOut? observer;

  /// Whether the card gets the iridescent border.
  bool get isSpecial =>
      (species?.isEndemic ?? false) || (species?.isProtected ?? false);
}

/// Observation card: 4:5 photo, species names, endemic and protected chips,
/// category, observation date and the location precision as text. No map
/// and no coordinates (SCREENS.md S05 privacy).
///
/// Keys: `'<keyPrefix>.observation.<id>'` on the card and
/// `'<keyPrefix>.iridescent.<id>'` on the border of endemic or protected
/// species. Tapping opens the observation detail unless [onTap] is given.
class ObservationCard extends ConsumerWidget {
  /// Creates the card.
  const ObservationCard({
    super.key,
    required this.data,
    this.keyPrefix = 'observationCard',
    this.onTap,
    this.embedded = false,
    this.showObserver = false,
    this.onImageError,
  });

  /// The observation.
  final ObservationCardData data;

  /// Screen prefix of the widget keys.
  final String keyPrefix;

  /// Tap handler; defaults to the observation detail route.
  final VoidCallback? onTap;

  /// Inside another card (a post): no own card surface.
  final bool embedded;

  /// Shows the observer above the photo.
  final bool showObserver;

  /// Called after the photo failed to load (see `RemoteImage.onError`), so
  /// the owner can fetch fresh image URLs.
  final VoidCallback? onImageError;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final species = data.species;
    final categories = ref.watch(speciesCategoriesProvider).value;
    String? categoryName;
    for (final c in categories ?? const <CategoryOut>[]) {
      if (c.code == data.categoryCode) {
        categoryName = c.nameTr;
      }
    }
    final locationText = switch (data.locationVisibility) {
      LocationVisibility.generalized => l10n.coreLocationGeneralized,
      LocationVisibility.hidden => l10n.coreLocationHidden,
      LocationVisibility.exact || LocationVisibility.unknown => null,
    };
    void open() => onTap != null
        ? onTap!()
        : context.push(AppRoutes.observationDetail(data.id));

    final content = Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (showObserver)
          Padding(
            padding: const EdgeInsets.all(CircuifSpacing.md),
            child: AuthorLine(user: data.observer, keyPrefix: keyPrefix),
          ),
        Semantics(
          button: true,
          label: l10n.feedOpenObservation,
          child: GestureDetector(
            key: ValueKey('$keyPrefix.observationPhoto.${data.id}'),
            onTap: open,
            child: AspectRatio(
              aspectRatio: 4 / 5,
              child: RemoteImage(
                url: data.media.displayUrl ?? data.media.thumbUrl,
                categoryCode: data.categoryCode,
                borderRadius: embedded ? CircuifRadii.mdAll : null,
                onError: onImageError,
              ),
            ),
          ),
        ),
        Padding(
          padding: const EdgeInsets.all(CircuifSpacing.md),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            spacing: CircuifSpacing.xs,
            children: [
              if (species != null) ...[
                Text(
                  species.displayName,
                  style: theme.textTheme.titleMedium,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
                if (species.commonNameTr != null)
                  ScientificName(
                    species.scientificName,
                    style: theme.textTheme.bodySmall,
                  ),
              ],
              Wrap(
                spacing: CircuifSpacing.xs,
                runSpacing: CircuifSpacing.xs,
                children: [
                  if (species?.isEndemic ?? false) const EndemicChip(),
                  if (species?.isProtected ?? false) const ProtectedChip(),
                  if (categoryName != null) InfoChip(label: categoryName),
                ],
              ),
              Text(
                [
                  l10n.feedObservedOn(formatAbsoluteDate(data.observedAt)),
                  ?locationText,
                ].join(' · '),
                style: theme.textTheme.bodySmall,
              ),
            ],
          ),
        ),
      ],
    );

    Widget card = embedded
        ? content
        : CircuifCard(onTap: open, padding: EdgeInsets.zero, child: content);
    if (data.isSpecial) {
      card = IridescentBorder(
        key: ValueKey('$keyPrefix.iridescent.${data.id}'),
        child: card,
      );
    }
    return KeyedSubtree(
      key: ValueKey('$keyPrefix.observation.${data.id}'),
      child: card,
    );
  }
}
