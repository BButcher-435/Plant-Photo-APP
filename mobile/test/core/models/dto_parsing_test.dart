import 'dart:convert';
import 'dart:io';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/core/models/upload.dart';
import 'package:circuif/core/models/user.dart';
import 'package:flutter_test/flutter_test.dart';

Map<String, Object?> _schemas() {
  final doc = jsonDecode(
    File('test/fixtures/openapi_phase4.json').readAsStringSync(),
  ) as Map<String, Object?>;
  return ((doc['components']! as Map)['schemas']! as Map)
      .cast<String, Object?>();
}

Set<String> _props(Map<String, Object?> schemas, String name) =>
    ((schemas[name]! as Map)['properties']! as Map).keys.cast<String>().toSet();

Set<String> _required(Map<String, Object?> schemas, String name) =>
    ((schemas[name]! as Map)['required'] as List? ?? const [])
        .cast<String>()
        .toSet();

const _observationJson = {
  'id': '0193a1b2-0000-7000-8000-000000000001',
  'user': {
    'id': '0193a1b2-0000-7000-8000-0000000000aa',
    'username': 'elif.yildiz',
    'display_name': 'Elif Yıldız',
    'avatar_url': null,
  },
  'status': 'verified',
  'category_code': 'flower',
  'species': {
    'id': '0193a1b2-0000-7000-8000-0000000000bb',
    'scientific_name': 'Crocus ancyrensis',
    'common_name_tr': 'Ankara çiğdemi',
    'common_name_en': 'Ankara crocus',
    'category_code': 'flower',
    'is_endemic': true,
    'is_protected': true,
    'is_location_sensitive': true,
  },
  'suggested_species': null,
  'confidence_score': 1,
  'rejection_reason': null,
  'verification_method': 'expert',
  'verified_at': '2026-04-12T07:30:08+00:00',
  'observed_at': '2026-04-12T09:10:00+03:00',
  'created_at': '2026-04-12T07:30:00Z',
  'visibility': 'public',
  'note': null,
  'media': {
    'thumb_url': 'http://10.0.2.2:9000/circuif-public/t.webp',
    'display_url': 'http://10.0.2.2:9000/circuif-public/d.webp',
  },
  'location': {
    'visibility': 'generalized',
    'latitude': 39,
    'longitude': 32.7,
    'public_altitude_m': null,
    'cell': {'h3': '862d33a9fffffff', 'resolution': 6},
  },
  'requested_location_visibility': null,
};

void main() {
  final schemas = _schemas();

  test('ObservationOut parses numbers, times, nested objects', () {
    final o = ObservationOut.fromJson(_observationJson);
    expect(o.status, ObservationStatus.verified);
    expect(o.confidenceScore, 1.0);
    expect(o.location.latitude, 39.0);
    expect(o.location.visibility, LocationVisibility.generalized);
    expect(o.location.hasExactPoint, isFalse);
    expect(o.location.cell!.resolution, 6);
    expect(o.observedAt, DateTime.utc(2026, 4, 12, 6, 10));
    expect(o.observedAt.isUtc, isTrue);
    expect(o.species!.cellsOnly, isTrue);
    expect(o.verificationMethod, VerificationMethod.expert);
    expect(o.user!.visibleName, 'Elif Yıldız');
  });

  test('unknown enum values do not crash parsing', () {
    final json = Map<String, Object?>.of(_observationJson)
      ..['status'] = 'quarantined'
      ..['visibility'] = 'friends';
    final o = ObservationOut.fromJson(json);
    expect(o.status, ObservationStatus.unknown);
    expect(o.visibility, ContentVisibility.unknown);
    expect(UserRole.fromWire('admin'), UserRole.unknown);
  });

  test('a missing required field is a FormatException', () {
    final json = Map<String, Object?>.of(_observationJson)..remove('id');
    expect(() => ObservationOut.fromJson(json), throwsFormatException);
  });

  test('response DTO toJson keys equal the schema properties', () {
    final o = ObservationOut.fromJson(_observationJson);
    expect(o.toJson().keys.toSet(), _props(schemas, 'ObservationOut'));
    expect(
      o.location.toJson().keys.toSet(),
      _props(schemas, 'ObservationLocationOut'),
    );
    expect(
      o.species!.toJson().keys.toSet(),
      _props(schemas, 'ObservationSpeciesOut'),
    );
    expect(
      o.media.toJson().keys.toSet(),
      _props(schemas, 'ObservationMediaOut'),
    );
    expect(o.user!.toJson().keys.toSet(), _props(schemas, 'PublicUserOut'));
    const me = UserMe(
      id: 'u',
      email: 'e@example.com',
      role: UserRole.user,
      status: UserStatus.active,
      username: 'u.name',
      displayName: null,
      avatarUrl: null,
      specialties: [],
    );
    expect(me.toJson().keys.toSet(), _props(schemas, 'UserMe'));
    const pair = TokenPair(
      accessToken: 'a',
      expiresIn: 900,
      refreshToken: 'r',
      refreshExpiresIn: 100,
    );
    expect(pair.toJson().keys.toSet(), _props(schemas, 'TokenPair'));
  });

  test('species DTOs round-trip with the schema keys', () {
    final detail = SpeciesDetail.fromJson({
      'id': 's1',
      'scientific_name': 'Pinus brutia',
      'common_name_tr': 'Kızılçam',
      'common_name_en': 'Turkish pine',
      'category_code': 'tree',
      'is_endemic': false,
      'is_protected': false,
      'iucn_status': 'LC',
      'is_location_sensitive': false,
      'has_habitat_range': false,
      'cover_image_url': null,
      'taxon_rank': 'species',
      'kingdom': 'Plantae',
      'phylum': null,
      'class_name': null,
      'order_name': null,
      'family': 'Pinaceae',
      'genus': 'Pinus',
      'description': 'Akdeniz çamı.',
      'endemic_region': null,
      'active_months': [1, 2.0],
      'rarity_score': 0,
      'external_refs': {'gbif': 5285750},
      'images': [
        {
          'id': 'i1',
          'url': 'asset://assets/fixtures/images/species_pinus_brutia.jpg',
          'license': 'CC BY 4.0',
          'attribution': 'Circuif örnek veri',
          'source_url': null,
          'is_primary': true,
        },
      ],
    });
    expect(detail.summary.iucnStatus, IucnStatus.lc);
    expect(detail.activeMonths, [1, 2]);
    expect(detail.rarityScore, 0.0);
    expect(detail.taxonRank, TaxonRank.species);
    expect(detail.toJson().keys.toSet(), _props(schemas, 'SpeciesDetail'));
    expect(
      detail.summary.toJson().keys.toSet(),
      _props(schemas, 'SpeciesSummary'),
    );
    expect(
      detail.images.single.toJson().keys.toSet(),
      _props(schemas, 'ReferenceImageOut'),
    );
    const category = CategoryOut(
      code: 'tree',
      nameTr: 'Ağaç',
      nameEn: 'Tree',
      kind: EntityKind.biological,
      iconUrl: null,
    );
    expect(category.toJson().keys.toSet(), _props(schemas, 'CategoryOut'));
  });

  test('request bodies only use schema keys and send UTC times', () {
    final create = ObservationCreate(
      mediaId: 'm1',
      latitude: 1,
      longitude: 2,
      locationSource: LocationSource.exif,
      observedAt: DateTime.parse('2026-04-11T10:15:00+03:00'),
      note: '  ',
    ).toJson();
    expect(
      _props(schemas, 'ObservationCreate').containsAll(create.keys),
      isTrue,
    );
    expect(
      create.keys.toSet().containsAll(_required(schemas, 'ObservationCreate')),
      isTrue,
    );
    expect(create['observed_at'], '2026-04-11T07:15:00.000Z');
    expect(create['note'], isNull);
    expect(create['location_visibility'], 'generalized');

    const patch = ObservationVisibilityUpdate(
      locationVisibility: LocationVisibility.hidden,
    );
    expect(patch.toJson(), {'location_visibility': 'hidden'});

    final register = const RegisterRequest(
      email: ' a@b.co ',
      password: 'p',
      username: ' abc ',
      displayName: ' ',
    ).toJson();
    expect(register, {'email': 'a@b.co', 'password': 'p', 'username': 'abc'});
    expect(register.containsKey('display_name'), isFalse);
    expect(
      _props(schemas, 'RegisterRequest').containsAll(register.keys),
      isTrue,
    );
    expect(
      const RegisterRequest(
        email: 'a@b.co',
        password: 'p',
        username: 'abc',
      ).toJson().containsKey('display_name'),
      isFalse,
    );
    expect(
      const RegisterRequest(
        email: 'a@b.co',
        password: 'p',
        username: 'abc',
        displayName: ' Ayşe ',
      ).toJson()['display_name'],
      'Ayşe',
    );
    const upload = UploadRequest(
      purpose: UploadPurpose.post,
      contentType: 'image/jpeg',
      byteSize: 10,
    );
    expect(upload.toJson().keys.toSet(), _props(schemas, 'UploadRequest'));
  });

  test('AuthResponse, UploadResponse and CursorPage parse', () {
    final auth = AuthResponse.fromJson({
      'user': {
        'id': 'u1',
        'email': 'uzman@example.com',
        'role': 'expert',
        'status': 'active',
        'username': 'uzman.ayse',
        'display_name': 'Ayşe Uzman',
        'avatar_url': null,
        'specialties': ['flower'],
      },
      'tokens': {
        'access_token': 'a',
        'token_type': 'bearer',
        'expires_in': 900,
        'refresh_token': 'r',
        'refresh_expires_in': 2592000,
      },
    });
    expect(auth.user.isExpert, isTrue);
    expect(auth.tokens.expiresIn, 900);

    final upload = UploadResponse.fromJson({
      'media_id': 'm1',
      'upload': {
        'url': 'http://10.0.2.2:9000/circuif-originals',
        'fields': {'key': 'uploads/x', 'Content-Type': 'image/jpeg'},
        'expires_at': '2026-12-16T10:05:00Z',
      },
      'max_bytes': 482113,
    });
    expect(upload.upload.fields['key'], 'uploads/x');

    final page = CursorPage<ObservationOut>.fromJson({
      'items': [_observationJson],
    }, ObservationOut.fromJson);
    expect(page.items, hasLength(1));
    expect(page.nextCursor, isNull);
    expect(page.hasMore, isFalse);
  });

  test('problem documents parse every extension', () {
    final p = ProblemException.fromJson(429, {
      'code': 'rate_limited',
      'status': 429,
      'retry_after': 12,
    }, retryAfterHeader: '7');
    expect(p.retryAfter, const Duration(seconds: 7));
    final q = ProblemException.fromJson(422, {
      'code': 'upload_too_large',
      'max_bytes': 100,
    });
    expect(q.maxBytes, 100);
    expect(ProblemException.fromJson(500, const {}).code, 'internal_error');
  });
}
