/// Realistic hub JSON documents (shapes copied from the running backend).
library;

Map<String, Object?> contestJson({
  String slug = 'kayac-ve-mineral-avi',
  String status = 'active',
  Object? prize,
}) => {
  'id': '01a287f6-f53a-7c4a-82ee-80356e82fec7',
  'slug': slug,
  'title': 'Kayaç & Mineral Avı',
  'status': status,
  'starts_at': '2026-12-15T07:03:00Z',
  'ends_at': '2026-12-29T07:03:00Z',
  'scoring_rule': 'unique_species',
  'categories': ['mountain', 'rock'],
  'region_name': null,
  'endemic_only': false,
  'cover_url': null,
  'prize_badge': prize,
  'participant_count': 3,
};

const Map<String, Object?> prizeJson = {
  'id': '01a287f6-f341-71b8-8344-62079a556bd2',
  'code': 'manisa_endemik_flora_2026',
  'name_tr': 'Manisa Flora Ödülü 2026',
  'name_en': 'Manisa Flora Prize 2026',
  'tier': 'special',
  'icon_url': null,
  'is_active': false,
};

Map<String, Object?> contestDetailJson({
  String status = 'active',
  int? secondsRemaining = 947722,
  Object? me = const {
    'joined': true,
    'score': 1.0,
    'entry_count': 1,
    'rank': 2,
    'is_winner': false,
  },
}) => {
  ...contestJson(status: status, prize: prizeJson),
  'description': 'Kayaçları, mineralleri ve dağları fotoğraflayın.',
  'rules_text': 'Kayaç ve dağ kategorilerindeki her farklı tür bir puandır.',
  'max_entries_per_user': null,
  'server_time': '2026-12-18T07:47:37.599171Z',
  'seconds_remaining': secondsRemaining,
  'finalized_at': null,
  'me': me,
};

const Map<String, Object?> leaderboardJson = {
  'items': [
    {
      'rank': 1,
      'user': {
        'id': '01a287f6-ed84-7259-9065-ec9752a7d8ce',
        'username': 'can.jeoloji',
        'display_name': 'Can Öztürk',
        'avatar_url': null,
      },
      'score': 3.0,
      'entry_count': 3,
      'is_winner': false,
    },
    {
      'rank': 2,
      'user': null,
      'score': 1.0,
      'entry_count': 1,
      'is_winner': false,
    },
  ],
  'me': {
    'joined': true,
    'score': 1.0,
    'entry_count': 1,
    'rank': 3,
    'is_winner': false,
  },
  'finalized': false,
};

const Map<String, Object?> entriesJson = {
  'items': [
    {
      'observation_id': '01a287f6-f6bf-7ef8-a79f-de62d4b65a0e',
      'status': 'counted',
      'points': 1.0,
      'created_at': '2026-12-18T07:04:02.143998Z',
      'observation': {
        'id': '01a287f6-f6bf-7ef8-a79f-de62d4b65a0e',
        'species': {
          'id': '01a287f6-eb5d-7ed8-9cd1-befa1d2ee938',
          'scientific_name': 'Anemone coronaria',
          'common_name_tr': 'Anemon lalesi',
          'common_name_en': 'Poppy anemone',
          'category_code': 'flower',
          'is_endemic': true,
          'is_protected': false,
          'is_location_sensitive': true,
        },
        'category_code': 'flower',
        'observed_at': '2026-04-08T06:40:00Z',
        'verified_at': '2026-12-18T07:04:01.974392Z',
        'media': {
          'thumb_url': 'http://127.0.0.1:19400/circuif-public/t.webp',
          'display_url': 'http://127.0.0.1:19400/circuif-public/d.webp',
        },
        'location': {
          'visibility': 'hidden',
          'latitude': null,
          'longitude': null,
          'public_altitude_m': null,
          'cell': null,
        },
      },
    },
    {
      'observation_id': '01a287f7-07e1-7dde-96ab-280518c4abe2',
      'status': 'disqualified',
      'points': 0,
      'created_at': '2026-12-18T07:04:03Z',
      'observation': null,
    },
  ],
  'next_cursor': null,
};

const Map<String, Object?> announcementJson = {
  'id': '01a287f7-49c5-72b3-8781-3fb61e340fd8',
  'title': 'Kayaç & Mineral Avı başladı',
  'body': 'Kayaçları fotoğraflayın.\nAyrıntı: https://example.org/yarisma',
  'kind': 'contest',
  'is_pinned': false,
  'published_at': '2026-12-18T07:04:20.174522Z',
  'expires_at': null,
  'contest': {
    'id': '01a287f6-f53a-7c4a-82ee-80356e82fec7',
    'slug': 'kayac-ve-mineral-avi',
    'title': 'Kayaç & Mineral Avı',
    'status': 'active',
  },
  'event': null,
};

Map<String, Object?> eventDetailJson({bool winners = true}) => {
  'id': '01a287f6-f5bd-7da6-942a-4d3750ab6566',
  'slug': 'manisa-endemik-flora-odul-toreni-2026',
  'title': 'Manisa Endemik Flora Haftası Ödül Töreni',
  'kind': 'ceremony',
  'status': 'completed',
  'starts_at': '2026-04-18T11:00:00Z',
  'ends_at': '2026-04-18T13:00:00Z',
  'location_name': 'Manisa Kültür ve Sanat Merkezi',
  'meeting_point': {'latitude': 38.5, 'longitude': 27.4},
  'cover_url': null,
  'contest': {
    'id': '01a287f6-f4b8-7824-b3b2-c7dc9a23799d',
    'slug': 'manisa-endemik-flora-haftasi-2026',
    'title': 'Manisa Endemik Flora Haftası 2026',
    'status': 'finished',
  },
  'description': 'Kazananlar ödüllerini aldı.',
  'gallery': [
    {
      'media': {'thumb_url': 'asset://b-thumb', 'display_url': 'asset://b'},
      'caption': null,
      'position': 1,
      'observation_id': null,
      'observer': null,
    },
    {
      'media': {'thumb_url': 'asset://a-thumb', 'display_url': 'asset://a'},
      'caption': 'İlk',
      'position': 0,
      'observation_id': '01a287f6-f6bf-7ef8-a79f-de62d4b65a0e',
      'observer': {
        'id': '01a287f6-ec8d-75ca-8a25-4276011c4392',
        'username': 'ayse.doga',
        'display_name': 'Ayşe Yılmaz',
        'avatar_url': null,
      },
    },
  ],
  'winners_summary': winners
      ? {
          'contest_id': '01a287f6-f4b8-7824-b3b2-c7dc9a23799d',
          'finalized_at': '2026-12-18T07:03:55.963976Z',
          'winners': [
            {'rank': 1, 'score': 1.0, 'user': null},
          ],
        }
      : null,
};
