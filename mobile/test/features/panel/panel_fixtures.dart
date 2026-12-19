/// Realistic JSON documents of the panel endpoints, in the shapes the
/// Phase 4 backend returns (ids shortened, image URLs and region centre
/// replaced by fixture values).
library;

Map<String, Object?> species({
  String id = 's-anemone',
  String category = 'flower',
}) => {
  'id': id,
  'scientific_name': 'Anemone coronaria',
  'common_name_tr': 'Anemon lalesi',
  'common_name_en': 'Poppy anemone',
  'category_code': category,
  'is_endemic': true,
  'is_protected': false,
  'is_location_sensitive': true,
};

Map<String, Object?> notificationJson({
  String id = 'n1',
  String kind = 'observation_verified',
  Map<String, Object?> payload = const {
    'species_id': 's-anemone',
    'observation_id': 'o1',
  },
  Map<String, Object?>? actor,
  Map<String, Object?>? refs,
  String? readAt,
}) => {
  'id': id,
  'kind': kind,
  'payload': payload,
  'actor': actor,
  'refs':
      refs ??
      {
        'species': species(),
        'badge': null,
        'contest': null,
        'announcement': null,
      },
  'created_at': '2026-12-18T07:04:02.172409+00:00',
  'read_at': readAt,
};

const Map<String, Object?> badgeRefs = {
  'species': null,
  'badge': {
    'id': 'b1',
    'code': 'contest_podium',
    'name_tr': 'Yarışma Kürsüsü',
    'name_en': 'Contest Podium',
    'tier': 'gold',
    'icon_url': null,
    'is_active': true,
  },
  'contest': {
    'slug': 'manisa-endemik-flora-haftasi-2026',
    'title': 'Manisa Endemik Flora Haftası 2026',
  },
  'announcement': null,
};

const Map<String, Object?> actorJson = {
  'id': 'u-mehmet',
  'username': 'mehmet.kus',
  'display_name': 'Mehmet Demir',
  'avatar_url': null,
};

Map<String, Object?> ticketJson({
  String id = 't1',
  String status = 'resolved',
  String? response = 'Takipçilere açık gözlemler haritada görünmez.',
}) => {
  'id': id,
  'category': 'account',
  'subject': 'Gizli profilde gözlemlerim haritada görünür mü?',
  'body': 'Profilimi gizli yaptım; gözlemlerim haritada görünür mü?',
  'status': status,
  'response': response,
  'responded_at': response == null ? null : '2026-12-18T07:04:19.894627Z',
  'resolved_at': response == null ? null : '2026-12-18T07:04:19.894627Z',
  'created_at': '2026-12-18T07:04:19.879344Z',
  'updated_at': '2026-12-18T07:04:19.894627Z',
};

Map<String, Object?> queueItemJson({String id = 'o-review'}) => {
  'observation_id': id,
  'created_at': '2026-12-18T07:04:14.401104Z',
  'category_code': 'flower',
  'thumb_url': 'asset://assets/fixtures/images/post_1.jpg',
  'predicted_species': species(),
  'predicted_confidence': 0.9,
  'suggested_species': species(),
  'confidence_score': 0.65,
  'reasons': ['low_confidence'],
  'exif_distance_km': 0,
  'is_location_sensitive': true,
};

Map<String, Object?> reviewDetailJson({
  String id = 'o-review',
  int version = 3,
  bool withSpecies = true,
}) => {
  ...queueItemJson(id: id),
  if (!withSpecies) 'predicted_species': null,
  if (!withSpecies) 'suggested_species': null,
  if (!withSpecies) 'predicted_confidence': null,
  'status': 'expert_review',
  'observed_at': '2026-04-15T10:00:00Z',
  'version_id': version,
  'display_url': 'asset://assets/fixtures/images/post_1.jpg',
  'predictions': [
    {
      'species': species(),
      'scientific_name': 'Anemone coronaria',
      'confidence': 0.9,
    },
    {'species': null, 'scientific_name': 'Scilla bifolia', 'confidence': 0.2},
  ],
  'habitat': {
    'outcome': 'failed',
    'score': 0.0,
    'explanation': 'the location is far outside the range',
    'species_id': 's-anemone',
    'inside': false,
    'distance_km': 455,
    'in_season': true,
  },
  'external_reference': {
    'outcome': 'passed',
    'score': 1.0,
    'explanation': 'mock confirms the species here',
    'source': 'mock',
    'matched': true,
  },
  'location': {
    'region': {
      'h3': '862d33377ffffff',
      'resolution': 6,
      'center': {'latitude': 1, 'longitude': 2},
    },
    'public': null,
  },
  'trail': [
    {
      'attempt': 1,
      'seq': 0,
      'step': 'content_moderation',
      'rule_name': 'content_moderation',
      'rule_version': '1',
      'outcome': 'passed',
      'score': null,
      'weight': null,
      'explanation': '2 moderation stage(s) passed',
      'details': {'passed': true, 'failed_stage': null},
      'duration_ms': 2,
      'created_at': '2026-12-18T07:04:14.553304Z',
    },
  ],
  'similar': [
    {
      'purpose': 'observation',
      'similarity': 0.6578,
      'phash_distance': 28,
      'dhash_distance': 33,
      'observation_id': 'o-other',
      'observation_status': 'verified',
      'observation_deleted': false,
    },
  ],
};

Map<String, Object?> decisionJson({String status = 'verified'}) => {
  'observation_id': 'o-review',
  'status': status,
  'species': status == 'verified' ? species() : null,
  'rejection_reason': status == 'rejected' ? 'low_quality' : null,
  'verification_method': status == 'verified' ? 'expert' : null,
  'verified_at': status == 'verified' ? '2026-12-18T08:00:00Z' : null,
  'is_location_sensitive': true,
  'version_id': 4,
  'duplicate_copies': [
    {'observation_id': 'o-copy', 'action': 'rejected'},
  ],
};
