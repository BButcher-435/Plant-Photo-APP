/// Species and category DTOs.
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/json_read.dart';

/// `CategoryOut`.
final class CategoryOut {
  /// Creates a category.
  const CategoryOut({
    required this.code,
    required this.nameTr,
    required this.nameEn,
    required this.kind,
    required this.iconUrl,
  });

  /// Parses a `CategoryOut` document.
  factory CategoryOut.fromJson(Map<String, Object?> json) => CategoryOut(
    code: json.str('code'),
    nameTr: json.str('name_tr'),
    nameEn: json.str('name_en'),
    kind: EntityKind.fromWire(json.strOrNull('kind')),
    iconUrl: json.strOrNull('icon_url'),
  );

  /// `code` (e.g. `flower`).
  final String code;

  /// `name_tr`.
  final String nameTr;

  /// `name_en`.
  final String nameEn;

  /// `kind`.
  final EntityKind kind;

  /// `icon_url`.
  final String? iconUrl;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'code': code,
    'name_tr': nameTr,
    'name_en': nameEn,
    'kind': kind.wire,
    'icon_url': iconUrl,
  };
}

/// `SpeciesSummary`: a species in lists and search results.
final class SpeciesSummary {
  /// Creates a summary.
  const SpeciesSummary({
    required this.id,
    required this.scientificName,
    required this.commonNameTr,
    required this.commonNameEn,
    required this.categoryCode,
    required this.isEndemic,
    required this.isProtected,
    required this.iucnStatus,
    required this.isLocationSensitive,
    required this.hasHabitatRange,
    required this.coverImageUrl,
  });

  /// Parses a `SpeciesSummary` document.
  factory SpeciesSummary.fromJson(Map<String, Object?> json) => SpeciesSummary(
    id: json.str('id'),
    scientificName: json.str('scientific_name'),
    commonNameTr: json.strOrNull('common_name_tr'),
    commonNameEn: json.strOrNull('common_name_en'),
    categoryCode: json.str('category_code'),
    isEndemic: json.boolean('is_endemic'),
    isProtected: json.boolean('is_protected'),
    iucnStatus: json['iucn_status'] == null
        ? null
        : IucnStatus.fromWire(json.strOrNull('iucn_status')),
    isLocationSensitive: json.boolean('is_location_sensitive'),
    hasHabitatRange: json.boolean('has_habitat_range'),
    coverImageUrl: json.strOrNull('cover_image_url'),
  );

  /// `id`.
  final String id;

  /// `scientific_name`.
  final String scientificName;

  /// `common_name_tr`.
  final String? commonNameTr;

  /// `common_name_en`.
  final String? commonNameEn;

  /// `category_code`.
  final String categoryCode;

  /// `is_endemic`.
  final bool isEndemic;

  /// `is_protected`.
  final bool isProtected;

  /// `iucn_status`.
  final IucnStatus? iucnStatus;

  /// `is_location_sensitive`.
  final bool isLocationSensitive;

  /// `has_habitat_range`.
  final bool hasHabitatRange;

  /// `cover_image_url`.
  final String? coverImageUrl;

  /// Turkish name, else the scientific name.
  String get displayName => commonNameTr ?? scientificName;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'id': id,
    'scientific_name': scientificName,
    'common_name_tr': commonNameTr,
    'common_name_en': commonNameEn,
    'category_code': categoryCode,
    'is_endemic': isEndemic,
    'is_protected': isProtected,
    'iucn_status': iucnStatus?.wire,
    'is_location_sensitive': isLocationSensitive,
    'has_habitat_range': hasHabitatRange,
    'cover_image_url': coverImageUrl,
  };
}

/// `ReferenceImageOut`.
final class ReferenceImageOut {
  /// Creates an image.
  const ReferenceImageOut({
    required this.id,
    required this.url,
    required this.license,
    required this.attribution,
    required this.sourceUrl,
    required this.isPrimary,
  });

  /// Parses a `ReferenceImageOut` document.
  factory ReferenceImageOut.fromJson(Map<String, Object?> json) =>
      ReferenceImageOut(
        id: json.str('id'),
        url: json.str('url'),
        license: json.strOrNull('license'),
        attribution: json.strOrNull('attribution'),
        sourceUrl: json.strOrNull('source_url'),
        isPrimary: json.boolean('is_primary'),
      );

  /// `id`.
  final String id;

  /// `url`.
  final String url;

  /// `license`.
  final String? license;

  /// `attribution`.
  final String? attribution;

  /// `source_url`.
  final String? sourceUrl;

  /// `is_primary`.
  final bool isPrimary;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    'id': id,
    'url': url,
    'license': license,
    'attribution': attribution,
    'source_url': sourceUrl,
    'is_primary': isPrimary,
  };
}

/// `SpeciesDetail`: the encyclopedia page of a species.
final class SpeciesDetail {
  /// Creates a detail.
  const SpeciesDetail({
    required this.summary,
    required this.taxonRank,
    required this.kingdom,
    required this.phylum,
    required this.className,
    required this.orderName,
    required this.family,
    required this.genus,
    required this.description,
    required this.endemicRegion,
    required this.activeMonths,
    required this.rarityScore,
    required this.externalRefs,
    required this.images,
  });

  /// Parses a `SpeciesDetail` document.
  factory SpeciesDetail.fromJson(Map<String, Object?> json) => SpeciesDetail(
    summary: SpeciesSummary.fromJson(json),
    taxonRank: json['taxon_rank'] == null
        ? null
        : TaxonRank.fromWire(json.strOrNull('taxon_rank')),
    kingdom: json.strOrNull('kingdom'),
    phylum: json.strOrNull('phylum'),
    className: json.strOrNull('class_name'),
    orderName: json.strOrNull('order_name'),
    family: json.strOrNull('family'),
    genus: json.strOrNull('genus'),
    description: json.strOrNull('description'),
    endemicRegion: json.strOrNull('endemic_region'),
    activeMonths: json.integersOrNull('active_months'),
    rarityScore: json.dblOrNull('rarity_score') ?? 0,
    externalRefs: json.objOrNull('external_refs') ?? const {},
    images: json['images'] == null
        ? const []
        : json.list('images', ReferenceImageOut.fromJson),
  );

  /// The summary fields (`id`, names, flags, `cover_image_url`, ...).
  final SpeciesSummary summary;

  /// `taxon_rank`.
  final TaxonRank? taxonRank;

  /// `kingdom`.
  final String? kingdom;

  /// `phylum`.
  final String? phylum;

  /// `class_name`.
  final String? className;

  /// `order_name`.
  final String? orderName;

  /// `family`.
  final String? family;

  /// `genus`.
  final String? genus;

  /// `description`.
  final String? description;

  /// `endemic_region`.
  final String? endemicRegion;

  /// `active_months` (1-12).
  final List<int>? activeMonths;

  /// `rarity_score`.
  final double rarityScore;

  /// `external_refs`.
  final Map<String, Object?> externalRefs;

  /// `images`.
  final List<ReferenceImageOut> images;

  /// `id`.
  String get id => summary.id;

  /// The JSON document.
  Map<String, Object?> toJson() => {
    ...summary.toJson(),
    'taxon_rank': taxonRank?.wire,
    'kingdom': kingdom,
    'phylum': phylum,
    'class_name': className,
    'order_name': orderName,
    'family': family,
    'genus': genus,
    'description': description,
    'endemic_region': endemicRegion,
    'active_months': activeMonths,
    'rarity_score': rarityScore,
    'external_refs': externalRefs,
    'images': images.map((i) => i.toJson()).toList(),
  };
}

/// Filters of `GET /species`.
final class SpeciesQuery {
  /// Creates a query. With [q] the API returns one relevance-ordered page.
  const SpeciesQuery({
    this.q,
    this.category,
    this.endemic,
    this.protected,
    this.sensitive,
  });

  /// Search text (1-100 characters; scientific, Turkish or English name).
  final String? q;

  /// Category code.
  final String? category;

  /// Only endemic species.
  final bool? endemic;

  /// Only protected species.
  final bool? protected;

  /// Only location-sensitive species.
  final bool? sensitive;

  /// The query parameters (without paging).
  Map<String, Object?> toQuery() => {
    'q': (q == null || q!.trim().isEmpty) ? null : q!.trim(),
    'category': category,
    'endemic': endemic,
    'protected': protected,
    'sensitive': sensitive,
  };
}
