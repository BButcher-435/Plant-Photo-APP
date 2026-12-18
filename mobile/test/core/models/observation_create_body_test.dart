import 'dart:convert';
import 'dart:io';

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:flutter_test/flutter_test.dart';

Set<String> _schemaProps() {
  final spec = jsonDecode(
    File('test/fixtures/openapi_phase4.json').readAsStringSync(),
  ) as Map<String, Object?>;
  final schemas =
      (spec['components']! as Map<String, Object?>)['schemas']!
          as Map<String, Object?>;
  final schema = schemas['ObservationCreate']! as Map<String, Object?>;
  return (schema['properties']! as Map<String, Object?>).keys.toSet();
}

void main() {
  test('S07-3: optional fields without a value are not sent', () {
    final body = ObservationCreate(
      mediaId: 'm1',
      latitude: 1,
      longitude: 2,
      locationSource: LocationSource.deviceGps,
      observedAt: DateTime.parse('2026-04-11T10:15:00+03:00'),
      note: '   ',
    ).toJson();
    expect(body.keys.toSet(), {
      'media_id',
      'latitude',
      'longitude',
      'location_source',
      'observed_at',
      'visibility',
      'location_visibility',
    });
    expect(body.containsKey('note'), isFalse);
    expect(body.values.contains(null), isFalse);
    expect(body['observed_at'], '2026-04-11T07:15:00.000Z');
    expect(body['location_source'], 'device_gps');
    expect(body['visibility'], 'public');
    expect(body['location_visibility'], 'generalized');
  });

  test('set optional fields are sent with their schema names', () {
    final body = ObservationCreate(
      mediaId: 'm1',
      latitude: 1,
      longitude: 2,
      locationSource: LocationSource.exif,
      observedAt: DateTime.utc(2026, 4, 11, 7, 15),
      altitudeM: 120,
      coordinateUncertaintyM: 8,
      categoryCode: 'flower',
      suggestedSpeciesId: 's1',
      note: '  Yamaçta  ',
      visibility: ContentVisibility.private,
      locationVisibility: LocationVisibility.hidden,
    ).toJson();
    expect(_schemaProps().containsAll(body.keys), isTrue);
    expect(body['altitude_m'], 120);
    expect(body['coordinate_uncertainty_m'], 8);
    expect(body['category_code'], 'flower');
    expect(body['suggested_species_id'], 's1');
    expect(body['note'], 'Yamaçta');
    expect(body['visibility'], 'private');
    expect(body['location_visibility'], 'hidden');
  });
}
