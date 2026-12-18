/// A feed page in the shape the Phase 4 backend returns (trimmed copy).
const String feedPageJson = r'''
{
  "items": [
    {
      "post": {
        "id": "01a287f7-0345-76fd-8cd7-f0ca793357e4",
        "kind": "observation",
        "created_at": "2026-12-18T07:04:02.114989Z",
        "edited_at": "2026-12-18T07:04:17.292339Z",
        "visibility": "public",
        "body": "Spil Dağı'nın simgesi anemon lalesi yine açtı. Lütfen çiçekleri koparmayın, yalnızca fotoğraflayın.",
        "like_count": 6,
        "comment_count": 4,
        "bookmark_count": 1,
        "liked_by_me": false,
        "bookmarked_by_me": false,
        "status": "published",
        "moderation_reason": null
      },
      "author": {
        "id": "01a287f6-ec8d-75ca-8a25-4276011c4392",
        "username": "ayse.doga",
        "display_name": "Ayşe Yılmaz",
        "avatar_url": null
      },
      "observation": {
        "id": "01a287f6-f6bf-7ef8-a79f-de62d4b65a0e",
        "species": {
          "id": "01a287f6-eb5d-7ed8-9cd1-befa1d2ee938",
          "scientific_name": "Anemone coronaria",
          "common_name_tr": "Anemon lalesi",
          "common_name_en": "Poppy anemone",
          "category_code": "flower",
          "is_endemic": true,
          "is_protected": false,
          "is_location_sensitive": true
        },
        "category_code": "flower",
        "observed_at": "2026-04-08T06:40:00Z",
        "verified_at": "2026-12-18T07:04:01.974392Z",
        "media": {
          "thumb_url": "http://127.0.0.1:19400/circuif-public/derived/observation/x/thumb_256.webp",
          "display_url": "http://127.0.0.1:19400/circuif-public/derived/observation/x/display_1280.webp"
        },
        "location": {
          "visibility": "generalized",
          "latitude": 0.5,
          "longitude": 0.5,
          "public_altitude_m": null,
          "cell": {
            "h3": "863f646f7ffffff",
            "resolution": 6
          }
        }
      },
      "media": []
    },
    {
      "post": {
        "id": "01a287f7-3be6-7b84-933d-310df956a3da",
        "kind": "photo",
        "created_at": "2026-12-18T07:04:16.616914Z",
        "edited_at": null,
        "visibility": "public",
        "body": "Spil Dağı'nda sabah sisi. Zirveye çıkarken bulutların arasından Manisa ovası göründü.",
        "like_count": 4,
        "comment_count": 2,
        "bookmark_count": 2,
        "liked_by_me": false,
        "bookmarked_by_me": false,
        "status": "published",
        "moderation_reason": null
      },
      "author": {
        "id": "01a287f6-ec8d-75ca-8a25-4276011c4392",
        "username": "ayse.doga",
        "display_name": "Ayşe Yılmaz",
        "avatar_url": null
      },
      "observation": null,
      "media": [
        {
          "position": 0,
          "thumb_url": "http://127.0.0.1:19400/circuif-originals/derived/post/a/thumb_256.webp?X-Amz-Expires=300&X-Amz-Signature=abc",
          "display_url": "http://127.0.0.1:19400/circuif-originals/derived/post/a/display_1280.webp?X-Amz-Expires=300&X-Amz-Signature=def",
          "width": 1280,
          "height": 960,
          "expires_at": "2026-12-18T07:29:05.803430Z"
        }
      ]
    },
    {
      "post": {
        "id": "01a287f7-3e03-74bf-9827-c005e419bc15",
        "kind": "note",
        "created_at": "2026-12-18T07:04:17.156298Z",
        "edited_at": null,
        "visibility": "public",
        "body": "Gediz Deltası'nda flamingo sayımı: bu sabah gözlem kulesinden dört yüzden fazla büyük flamingo saydık. Dürbününüzü alıp gelin!",
        "like_count": 2,
        "comment_count": 2,
        "bookmark_count": 0,
        "liked_by_me": true,
        "bookmarked_by_me": false,
        "status": null,
        "moderation_reason": null
      },
      "author": {
        "id": "01a287f6-ece8-7ac7-9071-fc7c400d02d0",
        "username": "mehmet.kus",
        "display_name": "Mehmet Demir",
        "avatar_url": null
      },
      "observation": null,
      "media": []
    }
  ],
  "next_cursor": "eyJzIjoiZmVlZC5ob21lIn0"
}
''';

/// Top-level comments and a reply as the backend returns them.
const String commentsJson = r'''
{
  "items": [
    {
      "id": "01a287f7-3ef6-7d16-9991-e2c320fdb961",
      "post_id": "01a287f7-0345-76fd-8cd7-f0ca793357e4",
      "parent_id": null,
      "author": {
        "id": "01a287f6-ed38-7908-b1f7-d430833b8774",
        "username": "elif.botanik",
        "display_name": "Elif Kaya",
        "avatar_url": null
      },
      "body": "Anemon lalesinin bu yıl erken açtığını ben de fark ettim.",
      "created_at": "2026-12-18T07:04:17.399983Z",
      "reply_count": 1,
      "status": null,
      "can_delete": true
    },
    {
      "id": "01a287f7-3f28-7f6e-8025-da90507a4734",
      "post_id": "01a287f7-0345-76fd-8cd7-f0ca793357e4",
      "parent_id": "01a287f7-3ef6-7d16-9991-e2c320fdb961",
      "author": null,
      "body": "Evet, şubatın ılık geçmesi etkili olmuş olabilir.",
      "created_at": "2026-12-18T07:04:17.448126Z",
      "reply_count": null,
      "status": "published",
      "can_delete": true
    }
  ],
  "next_cursor": null
}
''';

/// `GET /me/saved` with a species card, a post and an unavailable item.
const String savedJson = r'''
{
  "items": [
    {
      "id": "01a287f7-44dd-73aa-86de-f9e8abff06ae",
      "kind": "species",
      "saved_at": "2026-12-18T07:04:18.908366Z",
      "available": true,
      "post": null,
      "species": {
        "id": "01a287f6-eb8d-7337-b5cc-b9c7d7d73e92",
        "scientific_name": "Geronticus eremita",
        "common_name_tr": "Kelaynak",
        "common_name_en": "Northern bald ibis",
        "category_code": "animal",
        "is_endemic": false,
        "is_protected": true,
        "cover_url": null
      }
    },
    {
      "id": "01a287f7-445c-70aa-a09a-89472f945914",
      "kind": "post",
      "saved_at": "2026-12-18T07:04:18.777700Z",
      "available": true,
      "post": {
        "post": {
          "id": "01a287f7-3e24-7b60-b682-8c9a76ee35a4",
          "kind": "note",
          "created_at": "2026-12-18T07:04:17.189815Z",
          "edited_at": null,
          "visibility": "public",
          "body": "Oltu taşı atölyelerini gezmek isteyen var mı?",
          "like_count": 1,
          "comment_count": 1,
          "bookmark_count": 1,
          "liked_by_me": false,
          "bookmarked_by_me": true,
          "status": null,
          "moderation_reason": null
        },
        "author": {
          "id": "01a287f6-ed84-7259-9065-ec9752a7d8ce",
          "username": "can.jeoloji",
          "display_name": "Can Öztürk",
          "avatar_url": null
        },
        "observation": null,
        "media": []
      },
      "species": null
    },
    {
      "id": "01a287f7-4400-7000-8000-000000000001",
      "kind": "post",
      "saved_at": "2026-12-17T07:04:18.777700Z",
      "available": false,
      "post": null,
      "species": null
    }
  ],
  "next_cursor": null
}
''';
