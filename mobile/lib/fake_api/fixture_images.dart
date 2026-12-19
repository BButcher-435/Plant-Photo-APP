/// Names and asset URLs of the generated fixture images (fake mode and
/// tests), produced by `dart run tool/gen_fixture_images.dart`; every name
/// listed here exists under `assets/fixtures/`.
library;

/// Fixture image catalogue.
abstract final class FixtureImages {
  /// Directory of the photo fixtures.
  static const String imagesDir = 'assets/fixtures/images';

  /// Asset URL (`asset://...`) of the image with file stem [stem];
  /// `RemoteImage` loads these from the bundle.
  static String url(String stem) => 'asset://$imagesDir/$stem.jpg';

  /// Species keys with a photo `species_<key>.jpg`, mapped to the category
  /// code that picks the photo's colours.
  static const Map<String, String> speciesCategories = {
    'crocus_ancyrensis': 'flower',
    'anemone_coronaria': 'flower',
    'galanthus_elwesii': 'flower',
    'cyclamen_hederifolium': 'flower',
    'origanum_onites': 'plant',
    'salvia_fruticosa': 'plant',
    'pinus_brutia': 'tree',
    'platanus_orientalis': 'tree',
    'liquidambar_orientalis': 'tree',
    'ciconia_ciconia': 'animal',
    'vulpes_vulpes': 'animal',
    'coccinella_septempunctata': 'insect',
    'papilio_machaon': 'insect',
    'travertine': 'rock',
    'mount_spil': 'mountain',
  };

  /// Asset URL of the photo of species [key] (`species_<key>.jpg`).
  static String species(String key) => url('species_$key');

  /// Post photo stems (`post_1` ... `post_8`).
  static const List<String> posts = [
    'post_1',
    'post_2',
    'post_3',
    'post_4',
    'post_5',
    'post_6',
    'post_7',
    'post_8',
  ];

  /// Avatar stems (`avatar_1` ... `avatar_4`).
  static const List<String> avatars = [
    'avatar_1',
    'avatar_2',
    'avatar_3',
    'avatar_4',
  ];

  /// Event and contest cover stems (`event_1` ... `event_6`).
  static const List<String> events = [
    'event_1',
    'event_2',
    'event_3',
    'event_4',
    'event_5',
    'event_6',
  ];

  /// Every photo stem under [imagesDir].
  static List<String> get allStems => [
    for (final key in speciesCategories.keys) 'species_$key',
    ...posts,
    ...avatars,
    ...events,
  ];

  /// Upload fixture with EXIF GPS and `DateTimeOriginal` (TASK.md 6.6).
  static const String uploadWithGps = 'assets/fixtures/upload/with_gps.jpg';

  /// Upload fixture without EXIF.
  static const String uploadWithoutGps =
      'assets/fixtures/upload/without_gps.jpg';
}
