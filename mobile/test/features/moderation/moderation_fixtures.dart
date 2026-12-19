/// JSON documents in the shape the backend returns for `/admin/reports`
/// (field names and types of docs/openapi.json).
library;

Map<String, Object?> adminUserJson(
  String id,
  String? username, {
  String role = 'user',
  String status = 'active',
}) => {'id': id, 'username': username, 'role': role, 'status': status};

Map<String, Object?> adminReportJson({
  String id = 'r1',
  String source = 'user',
  String targetType = 'post',
  String targetId = 'p1',
  String reason = 'sensitive_location',
  String status = 'open',
  String? action,
  Object? reporter = const {},
  String? handledAt,
  String? note,
}) => {
  'id': id,
  'source': source,
  'target_type': targetType,
  'target_id': targetId,
  'reason': reason,
  'priority': 0,
  'details': 'Endemik türün yeri belli oluyor.',
  'rule_name': source == 'system' ? 'link_limit' : null,
  'status': status,
  'action': action,
  'created_at': '2026-12-18T07:30:00.123456Z',
  'handled_at': handledAt,
  'resolution_note': note,
  'reporter': reporter == null ? null : adminUserJson('u1', 'ayse.doga'),
  'target_owner': adminUserJson('u2', 'can.jeoloji'),
  'handled_by': handledAt == null
      ? null
      : adminUserJson('m1', 'deniz.sahin', role: 'moderator'),
  'open_reports_on_target': 2,
};

Map<String, Object?> imageJson() => {
  'thumb_url': 'http://127.0.0.1:19400/circuif-public/derived/a/thumb.webp',
  'display_url': 'http://127.0.0.1:19400/circuif-public/derived/a/display.webp',
  'width': 1280,
  'height': 960,
  'expires_at': '2026-12-18T08:30:00Z',
};

Map<String, Object?> postPreviewJson() => {
  'available': true,
  'post': {
    'id': 'p1',
    'kind': 'photo',
    'body': 'Sabah sisi',
    'status': 'held',
    'visibility': 'public',
    'deleted': false,
    'observation_id': null,
    'created_at': '2026-12-17T07:30:00Z',
    'media': [imageJson()],
  },
  'comment': null,
  'user': null,
  'observation': null,
  'message': null,
};

Map<String, Object?> commentPreviewJson() => {
  'available': true,
  'comment': {
    'id': 'c1',
    'post_id': 'p1',
    'parent_id': 'c0',
    'body': 'Aynı yorum',
    'status': 'removed',
    'deleted': false,
    'created_at': '2026-12-17T07:30:00Z',
  },
};

Map<String, Object?> userPreviewJson() => {
  'available': true,
  'user': {
    'id': 'u2',
    'username': 'can.jeoloji',
    'display_name': 'Can Öztürk',
    'bio': 'Taş toplarım.',
    'avatar_url': null,
    'status': 'banned',
    'created_at': '2026-01-02T10:00:00Z',
  },
};

Map<String, Object?> observationPreviewJson({bool deleted = false}) => {
  'available': true,
  'observation': {
    'id': 'o1',
    'status': 'verified',
    'visibility': 'public',
    'deleted': deleted,
    'species': {
      'id': 's1',
      'scientific_name': 'Tulipa sprengeri',
      'common_name_tr': 'Spil lalesi',
      'common_name_en': null,
      'category_code': 'flower',
      'is_endemic': true,
      'is_protected': true,
      'is_location_sensitive': true,
    },
    'observed_at': '2026-04-12T09:30:00Z',
    'verified_at': '2026-04-12T09:31:00Z',
    'media': {
      'thumb_url': 'http://127.0.0.1:19400/circuif-public/derived/o/thumb.webp',
      'display_url': null,
    },
    'location': {
      'visibility': 'generalized',
      'latitude': 38.5,
      'longitude': 27.4,
      'public_altitude_m': null,
      'cell': {'h3': '862db1d2fffffff', 'resolution': 6},
    },
  },
};

Map<String, Object?> messagePreviewJson({bool deleted = false}) => {
  'available': true,
  'message': {
    'id': 'msg1',
    'kind': 'image',
    'body': 'Bak',
    'deleted': deleted,
    'created_at': '2026-12-17T07:30:00Z',
    'sender': adminUserJson('u3', 'mehmet.kus'),
    'image': imageJson(),
    'observation_id': null,
  },
};

Map<String, Object?> reportDetailJson({Map<String, Object?>? target}) => {
  'report': adminReportJson(),
  'target': target ?? postPreviewJson(),
};
