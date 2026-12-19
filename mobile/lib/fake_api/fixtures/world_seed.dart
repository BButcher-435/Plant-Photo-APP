/// Seed data of the fake world (DEMO_MODE.md section 3, reduced Appendix B).
///
/// Fixture data only: the raw points below exist so the fake backend can
/// generalise them like the server; the app never shows them as numbers.
library;

import 'dart:math';

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/fake_api/fixture_images.dart';

/// Asset URL of a fixture image by file stem (see [FixtureImages]).
String fixtureImageUrl(String stem) => FixtureImages.url(stem);

/// The seven API categories in API order.
const List<CategoryOut> seedCategories = [
  CategoryOut(code: 'plant', nameTr: 'Bitki', nameEn: 'Plant', kind: EntityKind.biological, iconUrl: null),
  CategoryOut(code: 'flower', nameTr: 'Çiçek', nameEn: 'Flower', kind: EntityKind.biological, iconUrl: null),
  CategoryOut(code: 'tree', nameTr: 'Ağaç', nameEn: 'Tree', kind: EntityKind.biological, iconUrl: null),
  CategoryOut(code: 'animal', nameTr: 'Hayvan', nameEn: 'Animal', kind: EntityKind.biological, iconUrl: null),
  CategoryOut(code: 'insect', nameTr: 'Böcek', nameEn: 'Insect', kind: EntityKind.biological, iconUrl: null),
  CategoryOut(code: 'rock', nameTr: 'Taş ve Kayaç', nameEn: 'Rock', kind: EntityKind.geological, iconUrl: null),
  CategoryOut(code: 'mountain', nameTr: 'Dağ', nameEn: 'Mountain', kind: EntityKind.landform, iconUrl: null),
];

/// Seed species row.
final class SeedSpecies {
  /// Creates a row.
  const SeedSpecies({
    required this.key,
    required this.scientific,
    required this.turkish,
    required this.english,
    required this.category,
    required this.description,
    this.endemic = false,
    this.protectedSpecies = false,
    this.sensitive = false,
    this.iucn,
    this.family,
    this.genus,
    this.months,
    this.rarity = 0.2,
    this.endemicRegion,
  });

  /// Stable key; also the fixture image stem (`species_<key>`).
  final String key;

  /// Scientific name.
  final String scientific;

  /// Turkish name.
  final String turkish;

  /// English name.
  final String english;

  /// Category code.
  final String category;

  /// Turkish description.
  final String description;

  /// Endemic.
  final bool endemic;

  /// Protected.
  final bool protectedSpecies;

  /// Location-sensitive.
  final bool sensitive;

  /// IUCN status.
  final IucnStatus? iucn;

  /// Family.
  final String? family;

  /// Genus.
  final String? genus;

  /// Active months.
  final List<int>? months;

  /// Rarity score.
  final double rarity;

  /// Endemic region.
  final String? endemicRegion;

  /// The fixture image stem.
  String get imageStem => 'species_$key';
}

/// The fixture species (15).
const List<SeedSpecies> seedSpecies = [
  SeedSpecies(key: 'crocus_ancyrensis', scientific: 'Crocus ancyrensis', turkish: 'Ankara çiğdemi', english: 'Ankara crocus', category: 'flower', endemic: true, protectedSpecies: true, sensitive: true, family: 'Iridaceae', genus: 'Crocus', months: [2, 3, 4], rarity: 0.86, endemicRegion: 'İç Anadolu', description: 'Ankara ve çevresindeki bozkırlarda yetişen, sarı-turuncu çiçekli endemik bir çiğdem türüdür. Kar erir erimez açar. Doğal alanları kentleşme nedeniyle daralmaktadır.'),
  SeedSpecies(key: 'anemone_coronaria', scientific: 'Anemone coronaria', turkish: 'Anemon lalesi', english: 'Poppy anemone', category: 'flower', endemic: true, protectedSpecies: true, sensitive: true, family: 'Ranunculaceae', genus: 'Anemone', months: [2, 3, 4], rarity: 0.62, endemicRegion: 'Ege', description: 'Kırmızı, mor veya beyaz çiçekleriyle ilkbaharda kırları süsler. Yumrularıyla çoğalır ve toplanması yasaktır.'),
  SeedSpecies(key: 'galanthus_elwesii', scientific: 'Galanthus elwesii', turkish: 'Kardelen', english: 'Giant snowdrop', category: 'flower', protectedSpecies: true, sensitive: true, family: 'Amaryllidaceae', genus: 'Galanthus', months: [1, 2, 3], rarity: 0.7, description: 'Kışın sonunda karların arasından çıkan beyaz, sarkık çiçekli bir soğanlı bitkidir. Doğadan sökülmesi yasaktır.'),
  SeedSpecies(key: 'cyclamen_hederifolium', scientific: 'Cyclamen hederifolium', turkish: 'Sıklamen', english: 'Ivy-leaved cyclamen', category: 'flower', protectedSpecies: true, sensitive: true, family: 'Primulaceae', genus: 'Cyclamen', months: [9, 10, 11], rarity: 0.55, description: 'Sonbaharda orman altlarında pembe çiçekler açar. Yaprakları sarmaşık yaprağına benzer.'),
  SeedSpecies(key: 'origanum_onites', scientific: 'Origanum onites', turkish: 'İzmir kekiği', english: 'Turkish oregano', category: 'plant', family: 'Lamiaceae', genus: 'Origanum', months: [5, 6, 7], description: 'Ege kıyılarında kayalık yamaçlarda yetişen güzel kokulu bir bitkidir. Yaprakları baharat olarak kullanılır.'),
  SeedSpecies(key: 'salvia_fruticosa', scientific: 'Salvia fruticosa', turkish: 'Anadolu adaçayı', english: 'Greek sage', category: 'plant', family: 'Lamiaceae', genus: 'Salvia', months: [3, 4, 5, 6], rarity: 0.18, description: 'Maki alanlarında yaygın, gümüşi yapraklı bir çalıdır. Yaprakları çay olarak demlenir.'),
  SeedSpecies(key: 'pinus_brutia', scientific: 'Pinus brutia', turkish: 'Kızılçam', english: 'Turkish pine', category: 'tree', family: 'Pinaceae', genus: 'Pinus', months: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], rarity: 0.08, description: 'Akdeniz ve Ege kıyılarının en yaygın çam türüdür. Kırmızımsı kabuğu ve uzun iğne yapraklarıyla tanınır.'),
  SeedSpecies(key: 'platanus_orientalis', scientific: 'Platanus orientalis', turkish: 'Doğu çınarı', english: 'Oriental plane', category: 'tree', family: 'Platanaceae', genus: 'Platanus', months: [4, 5, 6, 7, 8, 9, 10], rarity: 0.12, description: 'Dere kenarlarında ve köy meydanlarında görülen, çok uzun ömürlü büyük bir ağaçtır. Kabuğu parça parça dökülür.'),
  SeedSpecies(key: 'liquidambar_orientalis', scientific: 'Liquidambar orientalis', turkish: 'Anadolu sığla ağacı', english: 'Oriental sweetgum', category: 'tree', protectedSpecies: true, sensitive: true, iucn: IucnStatus.en, family: 'Altingiaceae', genus: 'Liquidambar', months: [4, 5, 6, 7, 8, 9, 10], rarity: 0.9, description: 'Güneybatı Anadolu’nun sulak ovalarında yetişen nadir bir ağaçtır. Reçinesinden sığla yağı elde edilir. Nesli tehlike altındadır.'),
  SeedSpecies(key: 'ciconia_ciconia', scientific: 'Ciconia ciconia', turkish: 'Ak leylek', english: 'White stork', category: 'animal', iucn: IucnStatus.lc, family: 'Ciconiidae', genus: 'Ciconia', months: [3, 4, 5, 6, 7, 8], rarity: 0.25, description: 'İlkbaharda Afrika’dan dönen, çatılara ve direklere yuva yapan büyük bir göçmen kuştur.'),
  SeedSpecies(key: 'vulpes_vulpes', scientific: 'Vulpes vulpes', turkish: 'Kızıl tilki', english: 'Red fox', category: 'animal', iucn: IucnStatus.lc, family: 'Canidae', genus: 'Vulpes', months: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], rarity: 0.3, description: 'Ormanlardan şehir kenarlarına kadar her yerde yaşayabilen, kızıl kürklü ve gür kuyruklu bir memelidir.'),
  SeedSpecies(key: 'coccinella_septempunctata', scientific: 'Coccinella septempunctata', turkish: 'Yedi noktalı uğur böceği', english: 'Seven-spot ladybird', category: 'insect', family: 'Coccinellidae', genus: 'Coccinella', months: [4, 5, 6, 7, 8, 9], rarity: 0.1, description: 'Kırmızı kanatlarında yedi siyah nokta bulunan, yaprak bitleriyle beslenen faydalı bir böcektir.'),
  SeedSpecies(key: 'papilio_machaon', scientific: 'Papilio machaon', turkish: 'Kırlangıçkuyruk', english: 'Old World swallowtail', category: 'insect', family: 'Papilionidae', genus: 'Papilio', months: [4, 5, 6, 7, 8], rarity: 0.35, description: 'Sarı-siyah desenli büyük kanatları ve kuyruk benzeri uzantılarıyla dikkat çeken bir kelebektir.'),
  SeedSpecies(key: 'travertine', scientific: 'Travertine', turkish: 'Traverten', english: 'Travertine', category: 'rock', rarity: 0.4, description: 'Kalsiyum karbonatça zengin sıcak suların çökelmesiyle oluşan, gözenekli ve katmanlı bir kayaçtır. Pamukkale travertenleri en bilinen örneğidir.'),
  SeedSpecies(key: 'mount_spil', scientific: 'Mount Spil', turkish: 'Spil Dağı', english: 'Mount Spil', category: 'mountain', rarity: 0.3, description: 'Manisa’nın güneyinde yükselen, milli park içinde kalan bir dağdır. Ağlayan Kaya ve lale türleriyle ünlüdür.'),
];

/// Builds the species detail of a seed row with id [id].
SpeciesDetail buildSpeciesDetail(SeedSpecies s, String id) => SpeciesDetail(
  summary: SpeciesSummary(
    id: id,
    scientificName: s.scientific,
    commonNameTr: s.turkish,
    commonNameEn: s.english,
    categoryCode: s.category,
    isEndemic: s.endemic,
    isProtected: s.protectedSpecies,
    iucnStatus: s.iucn,
    isLocationSensitive: s.sensitive,
    hasHabitatRange: s.endemic || s.sensitive,
    coverImageUrl: fixtureImageUrl(s.imageStem),
  ),
  taxonRank: s.genus == null ? null : TaxonRank.species,
  kingdom: s.genus == null
      ? null
      : (s.category == 'animal' || s.category == 'insect'
            ? 'Animalia'
            : 'Plantae'),
  phylum: null,
  className: null,
  orderName: null,
  family: s.family,
  genus: s.genus,
  description: s.description,
  endemicRegion: s.endemicRegion,
  activeMonths: s.months,
  rarityScore: s.rarity,
  externalRefs: const {},
  images: [
    ReferenceImageOut(
      id: '$id-img',
      url: fixtureImageUrl(s.imageStem),
      license: 'CC BY 4.0',
      attribution: 'Circuif örnek veri',
      sourceUrl: null,
      isPrimary: true,
    ),
  ],
);

/// Seed user row.
final class SeedUser {
  /// Creates a row.
  const SeedUser({
    required this.key,
    required this.email,
    required this.username,
    required this.displayName,
    this.role = UserRole.user,
    this.specialties = const [],
    this.privateProfile = false,
    this.avatarStem,
    this.bio,
    this.locationLabel,
  });

  /// Stable key.
  final String key;

  /// E-mail.
  final String email;

  /// Username.
  final String username;

  /// Display name.
  final String? displayName;

  /// Role.
  final UserRole role;

  /// Expert specialties.
  final List<String> specialties;

  /// Private profile.
  final bool privateProfile;

  /// Avatar fixture image stem.
  final String? avatarStem;

  /// Bio.
  final String? bio;

  /// Location label.
  final String? locationLabel;
}

/// The four fixture users.
const List<SeedUser> seedUsers = [
  SeedUser(key: 'demo', email: 'demo@example.com', username: 'demo', displayName: 'Deniz Demo', avatarStem: 'avatar_1', bio: 'Hafta sonları Spil Dağı’nda yürüyorum.', locationLabel: 'Manisa'),
  SeedUser(key: 'expert', email: 'uzman@example.com', username: 'uzman.ayse', displayName: 'Ayşe Uzman', role: UserRole.expert, specialties: ['flower', 'plant', 'tree'], avatarStem: 'avatar_2', bio: 'Botanikçi, Ege florası.', locationLabel: 'İzmir'),
  SeedUser(key: 'elif', email: 'elif.yildiz@example.com', username: 'elif.yildiz', displayName: 'Elif Yıldız', locationLabel: 'Ankara'),
  SeedUser(key: 'can', email: 'can.demir@example.com', username: 'can.demir', displayName: null, privateProfile: true),
];

/// A fixture location (Appendix A rows).
final class SeedPlace {
  /// Creates a place.
  const SeedPlace(this.key, this.latitude, this.longitude, this.altitude);

  /// Key.
  final String key;

  /// Latitude.
  final double latitude;

  /// Longitude.
  final double longitude;

  /// Altitude in metres.
  final double altitude;
}

/// Places the fixture observations are spread around.
const List<SeedPlace> seedPlaces = [
  SeedPlace('manisa_spil', 38.5536, 27.4180, 1020),
  SeedPlace('ankara_beytepe', 39.8687, 32.7346, 960),
  SeedPlace('izmir_bornova', 38.4621, 27.2160, 120),
  SeedPlace('bolu_yedigoller', 40.9431, 31.7383, 820),
  SeedPlace('antalya_olimpos', 36.3990, 30.4730, 40),
  SeedPlace('nevsehir_goreme', 38.6431, 34.8289, 1100),
];

/// One seed observation row.
final class SeedObservation {
  /// Creates a row.
  const SeedObservation(
    this.owner,
    this.species,
    this.place,
    this.status,
    this.locationVisibility, {
    this.visibility = ContentVisibility.public,
    this.daysAgo = 1,
    this.note,
    this.rejection,
    this.suggestedOnly = false,
  });

  /// Owner seed user key.
  final String owner;

  /// Species key (`null`: unknown species).
  final String? species;

  /// Place index in [seedPlaces].
  final int place;

  /// Status.
  final ObservationStatus status;

  /// Requested location visibility.
  final LocationVisibility locationVisibility;

  /// Content visibility.
  final ContentVisibility visibility;

  /// Age in days.
  final int daysAgo;

  /// Note.
  final String? note;

  /// Rejection reason.
  final RejectionReason? rejection;

  /// The species is only a suggestion (not confirmed yet).
  final bool suggestedOnly;
}

const LocationVisibility _ex = LocationVisibility.exact;
const LocationVisibility _gen = LocationVisibility.generalized;
const LocationVisibility _hid = LocationVisibility.hidden;
const ObservationStatus _ver = ObservationStatus.verified;

/// About 30 observations across users, visibilities and statuses.
const List<SeedObservation> seedObservations = [
  SeedObservation('demo', 'crocus_ancyrensis', 1, _ver, _ex, daysAgo: 3, note: 'Beytepe’de karların arasından çıkmışlar.'),
  SeedObservation('demo', 'pinus_brutia', 0, _ver, _ex, daysAgo: 5),
  SeedObservation('demo', 'origanum_onites', 0, _ver, _gen, daysAgo: 6, note: 'Yamaç boyunca her yer kekik kokuyordu.'),
  SeedObservation('demo', 'ciconia_ciconia', 2, _ver, _ex, daysAgo: 8),
  SeedObservation('demo', 'travertine', 5, _ver, _hid, daysAgo: 12),
  SeedObservation('demo', 'platanus_orientalis', 2, _ver, _ex, visibility: ContentVisibility.private, daysAgo: 14),
  SeedObservation('demo', 'salvia_fruticosa', 0, ObservationStatus.pending, _gen, daysAgo: 0, suggestedOnly: true),
  SeedObservation('demo', 'coccinella_septempunctata', 0, ObservationStatus.processing, _ex, daysAgo: 0, suggestedOnly: true),
  SeedObservation('demo', 'galanthus_elwesii', 3, ObservationStatus.expertReview, _gen, suggestedOnly: true),
  SeedObservation('demo', null, 0, ObservationStatus.expertReview, _gen, daysAgo: 2),
  SeedObservation('demo', 'vulpes_vulpes', 3, ObservationStatus.rejected, _ex, daysAgo: 9, rejection: RejectionReason.lowQuality, suggestedOnly: true),
  SeedObservation('expert', 'anemone_coronaria', 0, _ver, _ex, daysAgo: 2, note: 'Spil eteklerinde anemon tarlası.'),
  SeedObservation('expert', 'cyclamen_hederifolium', 2, _ver, _gen, daysAgo: 4),
  SeedObservation('expert', 'liquidambar_orientalis', 4, _ver, _ex, daysAgo: 7, note: 'Sığla ormanının son kalıntılarından.'),
  SeedObservation('expert', 'salvia_fruticosa', 4, _ver, _ex, daysAgo: 10),
  SeedObservation('expert', 'pinus_brutia', 4, _ver, _gen, daysAgo: 11),
  SeedObservation('expert', 'mount_spil', 0, _ver, _ex, daysAgo: 15, note: 'Zirveden Manisa ovası.'),
  SeedObservation('elif', 'crocus_ancyrensis', 1, _ver, _gen),
  SeedObservation('elif', 'papilio_machaon', 3, _ver, _ex, daysAgo: 2, note: 'Göl kıyısında uzun süre poz verdi.'),
  SeedObservation('elif', 'coccinella_septempunctata', 1, _ver, _ex, daysAgo: 4),
  SeedObservation('elif', 'vulpes_vulpes', 3, _ver, _hid, daysAgo: 6),
  SeedObservation('elif', 'platanus_orientalis', 3, _ver, _ex, daysAgo: 9),
  SeedObservation('elif', 'ciconia_ciconia', 1, _ver, _gen, daysAgo: 13),
  SeedObservation('elif', 'origanum_onites', 2, ObservationStatus.expertReview, _gen, suggestedOnly: true),
  SeedObservation('elif', 'anemone_coronaria', 2, ObservationStatus.expertReview, _gen, daysAgo: 2, suggestedOnly: true),
  SeedObservation('can', 'travertine', 5, _ver, _ex, daysAgo: 3),
  SeedObservation('can', 'pinus_brutia', 4, _ver, _ex, daysAgo: 5, note: 'Olimpos yolunda çam ormanı.'),
  SeedObservation('can', 'galanthus_elwesii', 3, _ver, _gen, daysAgo: 8),
  SeedObservation('can', 'papilio_machaon', 5, _ver, _ex, visibility: ContentVisibility.followers, daysAgo: 10),
  SeedObservation('can', 'cyclamen_hederifolium', 2, ObservationStatus.expertReview, _gen, daysAgo: 3, suggestedOnly: true),
  SeedObservation('can', null, 4, ObservationStatus.expertReview, _gen, daysAgo: 4),
];

/// Seeded offset (within about 15 km) around a place.
(double, double) jitterAround(SeedPlace place, Random random) {
  final dLat = (random.nextDouble() - 0.5) * 0.2;
  final dLng = (random.nextDouble() - 0.5) * 0.25;
  return (place.latitude + dLat, place.longitude + dLng);
}
