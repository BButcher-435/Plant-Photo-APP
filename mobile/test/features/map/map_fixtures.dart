/// Map answers shaped like the real backend (Phase 4 seed world).
library;

const String heatmapJson = '''
{
  "resolution": 4,
  "cells": [
    {"h3": "841ec91ffffffff", "count": 2, "center": {"latitude": 40.93656223396365, "longitude": 28.99571611032604}},
    {"h3": "841eca7ffffffff", "count": 1, "center": {"latitude": 39.69746468324238, "longitude": 26.705501229838582}},
    {"h3": "842c001ffffffff", "count": 5, "center": {"latitude": 39.6421440381801, "longitude": 44.21375098521472}}
  ],
  "max_count": 5
}
''';

const String pointsJson = '''
{
  "mode": "points",
  "points": [
    {
      "observation_id": "01a287f7-2c8d-7d89-ab6e-2b8d48855fcb",
      "species": {
        "id": "01a287f6-ebb7-733a-92bd-0b6284dde24e",
        "scientific_name": "Mount Ararat",
        "common_name_tr": "Ağrı Dağı",
        "common_name_en": "Mount Ararat",
        "category_code": "mountain",
        "is_endemic": false,
        "is_protected": false,
        "is_location_sensitive": false
      },
      "latitude": 39.70433821000779,
      "longitude": 44.28880073973244,
      "location_visibility": "generalized",
      "cell": "872c00072ffffff",
      "observed_at": "2026-12-17T10:03:00Z",
      "media": {
        "thumb_url": "http://127.0.0.1:19400/circuif-public/derived/observation/2026/12/a/thumb_256.webp",
        "display_url": "http://127.0.0.1:19400/circuif-public/derived/observation/2026/12/a/display_1280.webp"
      }
    },
    {
      "observation_id": "01a287f7-38e3-7f62-8fb2-8580ee12d1b7",
      "species": {
        "id": "01a287f6-ebb0-71a8-846f-c24ba37ed434",
        "scientific_name": "Travertine",
        "common_name_tr": "Traverten",
        "common_name_en": "Travertine",
        "category_code": "rock",
        "is_endemic": false,
        "is_protected": false,
        "is_location_sensitive": false
      },
      "latitude": 37.93263135940452,
      "longitude": 29.124098387940656,
      "location_visibility": "exact",
      "cell": null,
      "observed_at": "2026-12-17T09:03:00Z",
      "media": {"thumb_url": null, "display_url": null}
    }
  ]
}
''';

const String clustersJson = '''
{
  "mode": "clusters",
  "clusters": [
    {"h3": "852d3333fffffff", "count": 14, "center": {"latitude": 39.93, "longitude": 32.85}},
    {"h3": "853f6463fffffff", "count": 3, "center": {"latitude": 38.61, "longitude": 27.42}}
  ]
}
''';
