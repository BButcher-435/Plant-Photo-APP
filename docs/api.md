# Circuif API Referansı

Bu doküman Faz 2, Faz 3 ve Faz 4'te yazılan HTTP uç noktalarını, doğrudan
mesaj WebSocket protokolünü, Celery görevlerini, alan olayları kataloğunu ve
operasyon komutlarını anlatır. Kaynak her zaman koddur: uç noktalar
`backend/app/modules/<modül>/router.py` ve modülün diğer router dosyalarında
(inceleme için `review_router.py`, yönetim uç noktaları için
`admin_router.py`, sosyal API için `api_posts.py`, `api_comments.py`,
`api_graph.py` ve `report_router.py`, yardım için `help_router.py`), istek ve
yanıt şemaları `schemas.py` dosyalarındadır. Aynı sözleşme koddan üretilen
OpenAPI belgesi olarak `docs/openapi.json` dosyasındadır (`make openapi`);
çalışan bir API'de `/docs`, `/redoc` ve `/openapi.json` adreslerinden okunur
(`production` ortamında kapalıdır). İstemci geliştiricileri için özet kurallar
[bölüm 21](#21-mobil-istemci-rehberi)'de, Faz 3'ten bu yana değişenler
[bölüm 26](#26-faz-3---faz-4-istemci-değişiklikleri)'dadır.

Mimari bağlam (akışlar, konum gizliliği, olay teslim semantiği, kararlar)
için [architecture.md](architecture.md), tablolar için
[er-diagram.md](er-diagram.md) dokümanına bakın.

## İçindekiler

1. [Genel kurallar](#1-genel-kurallar)
2. [Kimlik: `/auth`](#2-kimlik-auth)
3. [Tür ansiklopedisi: `/species`](#3-tür-ansiklopedisi-species)
4. [Medya: `/media`](#4-medya-media)
5. [Gözlemler: `/observations`](#5-gözlemler-observations)
6. [Uzman incelemesi: `/review`](#6-uzman-incelemesi-review)
7. [Keşif ajandası: `/journal`](#7-keşif-ajandası-journal)
8. [Bildirimler: `/notifications`](#8-bildirimler-notifications)
9. [Harita: `/map`](#9-harita-map)
10. [Akış: `/feed`](#10-akış-feed)
11. [Rozetler: `/badges`](#11-rozetler-badges)
12. [Yarışmalar, duyurular ve etkinlikler](#12-yarışmalar-duyurular-ve-etkinlikler)
13. [Moderatör uç noktaları: `/admin`](#13-moderatör-uç-noktaları-admin)
14. [Gönderiler, yorumlar ve kaydedilenler](#14-gönderiler-yorumlar-ve-kaydedilenler)
15. [Profil, takip ve engelleme](#15-profil-takip-ve-engelleme)
16. [Şikâyetler ve moderasyon](#16-şikâyetler-ve-moderasyon)
17. [Doğrudan mesajlar: `/messages`](#17-doğrudan-mesajlar-messages)
18. [Mesaj WebSocket'i: `/messages/ws`](#18-mesaj-websocketi-messagesws)
19. [Ayarlar ve hesap](#19-ayarlar-ve-hesap)
20. [Yardım ve destek](#20-yardım-ve-destek)
21. [Mobil istemci rehberi](#21-mobil-istemci-rehberi)
22. [Celery görevleri](#22-celery-görevleri)
23. [Alan olayları kataloğu](#23-alan-olayları-kataloğu)
24. [Operasyon komutları](#24-operasyon-komutları)
25. [Hata kodları dizini](#25-hata-kodları-dizini)
26. [Faz 3 -> Faz 4 istemci değişiklikleri](#26-faz-3---faz-4-istemci-değişiklikleri)

## 1. Genel kurallar

### 1.1 Adres, biçim ve sürüm

- Bütün uç noktalar `settings.api_prefix` (varsayılan `/api/v1`) altındadır;
  sağlık yoklamaları (`/health/live`, `/health/ready`) sürümsüzdür
  ([architecture.md, bölüm 4.2](architecture.md#42-sağlık-yoklamaları)).
- İstek ve yanıt gövdeleri JSON'dur (UTF-8). Zaman damgaları saat dilimi
  ofsetli ISO 8601 metinleridir (ör. `2026-04-12T09:30:00+03:00`); yanıtlar
  UTC döner. Kimlikler UUID (UUIDv7) metnidir.
- İstek gövdeleri bilinmeyen alanları reddeder (`RequestSchema`, 422
  `request_validation_failed`).
- Her yanıt `X-Request-ID` başlığını taşır. İstemcinin gönderdiği değer
  `[A-Za-z0-9._:-]` karakterlerinden en fazla 128 karakterse korunur, aksi
  halde sunucu yeni bir kimlik üretir. İstek kimliği, isteğin ürettiği alan
  olaylarına `correlation_id` olarak geçer.
- 1 KiB üstü yanıtlar istemci desteklerse GZip ile sıkıştırılır (seviye 3).
- Her HTTP yanıtı (hata belgeleri, 413, 503, CORS ön kontrolü ve beklenmeyen
  500 dahil) şu güvenlik başlıklarını taşır: `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY` ve
  `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`.
  Yalnızca production dışında açık olan belge sayfaları (`/docs`, `/redoc`,
  `/docs/oauth2-redirect`) CDN'den betik yüklediği için CSP almaz; diğer
  başlıkları alır. `CIRCUIF_PUBLIC_BASE_URL` https ise (staging ve
  production'da zorunlu) yanıtlar ayrıca
  `Strict-Transport-Security: max-age=<CIRCUIF_HTTP__HSTS_MAX_AGE_SECONDS>`
  (varsayılan 31536000, 0 kapatır) taşır (`app/core/security_headers.py`).

### 1.2 Kimlik doğrulama

Korunan uç noktalar `Authorization: Bearer <access_token>` başlığı ister.
Access token `/auth/register`, `/auth/login` veya `/auth/refresh` yanıtındaki
`tokens.access_token` değeridir (HMAC JWT, varsayılan 15 dk).

| Durum | Yanıt |
| --- | --- |
| Başlık yok | 401 `authentication_required`, `WWW-Authenticate: Bearer` |
| Başlık `Bearer <token>` biçiminde değil, imza veya talepler geçersiz, süresi dolmuş | 401 `invalid_token`, `WWW-Authenticate: Bearer error="invalid_token"` |
| Token tek oturum çıkışıyla iptal edilmiş (`jti` denylist'te), hesap etkin değil, `token_version` veya rol değişmiş | 401 `token_revoked`, `WWW-Authenticate: Bearer error="invalid_token"` |
| Rolün izni yok | 403 `permission_denied` |

İsteğe bağlı kimlik doğrulayan uç noktalarda (tam liste
[bölüm 21.3](#213-token-isteğe-bağlı-olan-uç-noktalar)'te; OpenAPI'de
`security: [{}, {"bearer": []}]`) başlığın hiç gönderilmemesi anonim istek
demektir; gönderilmiş ama geçersiz bir başlık her zaman 401'dir, sessizce
anonime düşmez. Okuma sınırları ([bölüm 1.5](#15-hız-sınırları)) çağıranı bu
başlıkla tanır.

Her doğrulanmış istek hesabın güncel `{role, status, token_version}` değerini
Redis'teki `auth:state:<user_id>` önbelleğinden (en fazla
`CIRCUIF_SECURITY__AUTH_STATE_CACHE_SECONDS`, varsayılan 60 sn) okur. Redis
erişilemezse istek 500 ile başarısız olur: bir token hiçbir zaman denetlenmeden
kabul edilmez ([architecture.md, bölüm 8.3](architecture.md#83-oturum-access-ve-refresh-tokenları)).

Rol ve izinler ([architecture.md, bölüm 8.4](architecture.md#84-yetkilendirme-rbac)):
uç noktalarda kullanılan izinler `observation:submit` (her rol),
`observation:review` (yalnızca `expert`) ve yalnızca `moderator` rolünün
taşıdığı `badge:manage`, `contest:manage`, `announcement:manage`,
`event:manage` ([bölüm 13](#13-moderatör-uç-noktaları-admin)), `report:handle`,
`content:moderate` ([bölüm 16](#16-şikâyetler-ve-moderasyon)) ve
`support:handle` ([bölüm 20.3](#203-destek-yönetimi-adminsupporttickets))
izinleridir.

### 1.3 Hata yanıtları

Bütün hatalar RFC 9457 `application/problem+json` biçimindedir:

```json
{
  "type": "urn:circuif:problem:invalid_cursor",
  "title": "Unprocessable Entity",
  "status": 422,
  "detail": "The pagination cursor is invalid.",
  "instance": "/api/v1/observations/mine",
  "code": "invalid_cursor",
  "request_id": "6f1c..."
}
```

- İstemci davranışını `code` alanına göre belirler; `detail` insan için
  İngilizce bir açıklamadır ve değişebilir.
- Bazı hatalar ek alan taşır: `request_validation_failed` için `errors`
  (her biri `loc`, `message`, `type`; gönderilen değer hiçbir zaman geri
  yansıtılmaz), `weak_password` için `issues`, `rate_limited`, `overloaded`
  ve `service_unavailable` için `retry_after`, `upload_too_large` için
  `max_bytes`, `invalid_badge_rule` için `errors` (`"<alan>: <hata türü>"`
  metinleri; gönderilen değer yansıtılmaz), `content_rejected` için `rule`
  (moderasyon kuralının adı) ve `finding_code` (bulgu kodu); metin hiçbir
  zaman yansıtılmaz. `moderation_unavailable` 503'tür ve `Retry-After: 30`
  taşır.
- Biçim OpenAPI'de `Problem` bileşeniyle belgelenir
  ([bölüm 21.1](#211-openapi-belgesi-ve-hata-modeli-problem)).
- Beklenmeyen hatalar iç ayrıntı göstermeden 500 `internal_error` olur.
- Hata yanıtları hiçbir zaman ham koordinat, EXIF veya parola yansıtmaz.

Bütün kodlar [bölüm 25](#25-hata-kodları-dizini)'tedir.

### 1.4 Sayfalama

Liste uç noktaları keyset (imleç) sayfalaması kullanır:

- Sorgu parametreleri: `limit` (1-100, varsayılan 20) ve `cursor` (bir önceki
  sayfanın `next_cursor` değeri, en fazla 1024 karakter).
- Yanıt: `{"items": [...], "next_cursor": "..." | null}`. `next_cursor`
  `null` ise son sayfadır.
- İmleç opaktır ve HMAC ile imzalıdır (anahtar JWT anahtarından türetilir).
  Değiştirilmiş, bozuk, başka bir listeye ait ya da kanonik olmayan biçimde
  yazılmış imleç 422 `invalid_cursor` döner. JWT anahtarı değişince eski
  imleçler geçersiz olur.
- `limit` aralık dışındaysa 422 `request_validation_failed` döner.

| Liste | Sıralama | İmleç kapsamı |
| --- | --- | --- |
| `GET /species` (aramasız) | `scientific_name`, `id` artan | `"species.browse"` |
| `GET /observations/mine` | `created_at`, `id` azalan (yeniden eskiye) | `"observations.mine"` |
| `GET /review/queue` | `created_at`, `id` artan (eskiden yeniye) | `"review.queue"` |
| `GET /journal`, `GET /users/{user_id}/journal` | `observed_at`, `id` azalan | `"journal"` |
| `GET /notifications` | `created_at`, `id` azalan | `"notifications"` |
| `GET /badges/mine`, `GET /users/{user_id}/badges` | `awarded_at`, `id` azalan | `"badges.awards"` |
| `GET /contests?status=active\|upcoming` | `starts_at`, `id` artan | `"contests.active"`, `"contests.upcoming"` |
| `GET /contests?status=past` | `ends_at`, `id` azalan | `"contests.past"` |
| `GET /contests/{slug}/entries/mine` | `created_at`, `id` azalan | `"contests.entries.mine"` |
| `GET /announcements` | sabitlenmişler önce, sonra `published_at`, `id` azalan | `"announcements"` |
| `GET /events?when=upcoming` | `starts_at`, `id` artan | `"events.upcoming"` |
| `GET /events?when=past` | `ends_at`, `id` azalan | `"events.past"` |
| `GET /admin/contests`, `/admin/announcements`, `/admin/events` | `created_at`, `id` azalan | `"contests.admin"`, `"announcements.admin"`, `"events.admin"` |
| `GET /species/{species_id}/observations` | `verified_at`, `id` azalan | `"observations.species"` |
| `GET /users/{user_id}/posts`, `GET /me/saved` | `created_at`, `id` azalan | `"social.user_posts"`, `"social.saved"` |
| `GET /posts/{post_id}/comments`, `GET /comments/{comment_id}/replies` | `created_at`, `id` artan | `"social.comments"`, `"social.replies"` |
| `GET /users/{user_id}/followers`, `/following` | `accepted_at` azalan | `"social.followers"`, `"social.following"` |
| `GET /me/follow-requests`, `GET /me/blocks`, `GET /me/reports` | `created_at` azalan | `"social.follow_requests"`, `"social.blocks"`, `"social.my_reports"` |
| `GET /admin/reports` | açıkta öncelik, `created_at`, `id` artan; çözülende `handled_at`, `id` azalan | `"moderation.queue"`, `"moderation.handled"` |
| `GET /messages/conversations` | `last_message_at`, `conversation_id` azalan | `"messages.inbox"` |
| `GET /messages/conversations/{conversation_id}/messages` | `seq` azalan | `"messages.history"` |
| `GET /support/tickets`; `GET /admin/support/tickets` | `created_at`, `id` azalan; eskiden yeniye | `"support.own"`; `"support.admin"` |

Sosyal, ayar ve destek listelerinde `limit` varsayılanı
`CIRCUIF_SOCIAL__PAGE_SIZE_DEFAULT` (20), üst sınırı
`CIRCUIF_SOCIAL__PAGE_SIZE_MAX` (50) değeridir (daha büyük değer ona indirilir);
mesaj listelerinin boyutları [bölüm 17](#17-doğrudan-mesajlar-messages)'dedir.
Mesaj senkronizasyonu (`GET /messages/sync`, WebSocket) ayrı bir imleç
kullanır ([bölüm 17.5](#175-senkronizasyon-ve-yoklama-get-messagessync)).

Akış uç noktalarının (`GET /feed`, `GET /feed/explore`) imleci farklıdır: ilk
sayfanın sıralamasından oluşturulan anlık görüntüdeki konumu taşır, süresi
dolunca 410 `feed_expired` döner ([bölüm 10.3](#103-sayfalama-ve-anlık-görüntü)).

### 1.5 Hız sınırları

Sınırlar Redis'te kayan pencereyle uygulanır. Sınırı aşan istek 429
`rate_limited` alır; `Retry-After` başlığı ve `retry_after` alanı saniye
cinsinden bekleme süresini verir. Reddedilen istekler sayılmaz.

| Sınırlayıcı | Uç nokta | Anahtar | Varsayılan | Ayar (`CIRCUIF_...`) |
| --- | --- | --- | --- | --- |
| `login` | `POST /auth/login` | İstemci + hesap | 300 sn'de 10 | `SECURITY__LOGIN_ATTEMPTS_PER_WINDOW`, `SECURITY__LOGIN_WINDOW_SECONDS` |
| `login-ip` | `POST /auth/login` | İstemci | 300 sn'de 100 | `SECURITY__LOGIN_IP_ATTEMPTS_PER_WINDOW` (pencere `login` ile aynı) |
| `login-account` | `POST /auth/login` | Hesap | 900 sn'de 30 | `SECURITY__LOGIN_ACCOUNT_ATTEMPTS_PER_WINDOW`, `SECURITY__LOGIN_ACCOUNT_WINDOW_SECONDS` |
| `register` | `POST /auth/register` | İstemci | 3600 sn'de 5 | `SECURITY__REGISTRATIONS_PER_WINDOW`, `SECURITY__REGISTRATION_WINDOW_SECONDS` |
| `refresh` | `POST /auth/refresh` | İstemci | 300 sn'de 60 | `SECURITY__REFRESH_ATTEMPTS_PER_WINDOW`, `SECURITY__REFRESH_WINDOW_SECONDS` |
| `media-upload` | `POST /media/uploads` | Kullanıcı | 3600 sn'de 60 | `MEDIA__UPLOADS_PER_WINDOW`, `MEDIA__UPLOAD_WINDOW_SECONDS` |
| `map-read` | Bütün `/map` uç noktaları ve `GET /species/{species_id}/observations` | Kimliği doğrulanmış çağıranda kullanıcı (`user:<uuid>`), anonimde istemci | 60 sn'de 240 | `MAP__REQUESTS_PER_WINDOW`, `MAP__WINDOW_SECONDS` |
| `feed-read` | `GET /feed`, `GET /feed/explore` | Aynı | 60 sn'de 120 | `FEED__REQUESTS_PER_WINDOW`, `FEED__WINDOW_SECONDS` |
| `public-read` | Herkese açık sosyal okumalar (`GET /posts/{post_id}`, `/users/{user_id}/posts`, yorum listeleri, profil, takipçi ve takip edilen listeleri) ve `/help` | Aynı | 60 sn'de 240 (harita sayıları, ayrı pencere) | `MAP__REQUESTS_PER_WINDOW`, `MAP__WINDOW_SECONDS` |
| `observation-write` | `POST /observations`, `PATCH /observations/{observation_id}` (silme sınırsızdır) | Kullanıcı | 3600 sn'de 120 | `OBSERVATIONS__WRITE_LIMIT__*` |
| `social-post` | `POST /posts` | Kullanıcı | 3600 sn'de 30 | `SOCIAL__POST_LIMIT__*` |
| `social-edit` | `PATCH`, `DELETE /posts/{post_id}`, `DELETE /comments/{comment_id}` | Kullanıcı | 3600 sn'de 60 | `SOCIAL__EDIT_LIMIT__*` |
| `social-comment` | `POST /posts/{post_id}/comments` | Kullanıcı | 3600 sn'de 120 | `SOCIAL__COMMENT_LIMIT__*` |
| `social-reaction` | Beğeni, gönderi ve tür kaydetme (`PUT`/`DELETE`), `DELETE /me/saved/{bookmark_id}` | Kullanıcı | 3600 sn'de 600 | `SOCIAL__REACTION_LIMIT__*` |
| `social-follow` | Takip, takipten çıkma, istek kabul ve reddi, takipçi çıkarma | Kullanıcı | 3600 sn'de 200 | `SOCIAL__FOLLOW_LIMIT__*` |
| `social-block` | Engelleme ve engel kaldırma | Kullanıcı | 3600 sn'de 100 | `SOCIAL__BLOCK_LIMIT__*` |
| `social-report` | `POST /reports` | Kullanıcı | 3600 sn'de 20 | `SOCIAL__REPORT_LIMIT__*` |
| `dm-open-attempt` | Her `POST /messages/conversations` | Kullanıcı | 3600 sn'de 120 | `MESSAGES__OPEN_ATTEMPT_LIMIT__*` |
| `dm-open` | Yalnızca yeni sohbet oluşturma | Kullanıcı | 86400 sn'de 30 | `MESSAGES__NEW_CONVERSATION_LIMIT__*` |
| `dm-send`, `dm-send-daily` | Mesaj gönderme | Kullanıcı | 60 sn'de 30; 86400 sn'de 1000 | `MESSAGES__SEND_LIMIT__*`, `MESSAGES__DAILY_SEND_LIMIT__*` |
| `dm-state` | Okundu, sessize alma/arşiv, temizleme, geri alma | Kullanıcı | 60 sn'de 300 | `MESSAGES__STATE_LIMIT__*` |
| `dm-sync` | `GET /messages/sync` | Kullanıcı | 60 sn'de 120 | `MESSAGES__SYNC_LIMIT__*` |
| `dm-ws-ip` | WebSocket bağlantısı, kimlik doğrulamadan önce | İstemci | 60 sn'de 120 | `MESSAGES__WS_IP_CONNECT_LIMIT__*` |
| `dm-ws-user` | WebSocket bağlantısı, kimlik doğrulamadan sonra | Kullanıcı | 60 sn'de 30 | `MESSAGES__WS_CONNECT_LIMIT__*` |
| `account-profile` | `PATCH /settings`, `PATCH /settings/notifications`, `PATCH /account/profile`, `PUT`/`DELETE /account/avatar` | Kullanıcı | 3600 sn'de 30 | `ACCOUNT__PROFILE_LIMIT__*` |
| `account-reauth` | `POST /account/password`, `/freeze`, `/delete` (ayrıca hesabın `login-account` bütçesinden düşer) | Kullanıcı | 900 sn'de 10 | `ACCOUNT__REAUTH_LIMIT__*` |
| `location-apply` | `POST /settings/location-precision/apply` | Kullanıcı | 86400 sn'de 3 | `ACCOUNT__LOCATION_APPLY_LIMIT__*` |
| `support-ticket`, `support-close` | Destek talebi açma ve kapatma | Kullanıcı | 86400 sn'de 5; 3600 sn'de 30 | `SUPPORT__TICKET_LIMIT__*`, `SUPPORT__CLOSE_LIMIT__*` |

- **İstemci anahtarı:** IPv4 adresi; IPv4'e eşlenmiş IPv6 adresi
  (`::ffff:a.b.c.d`) için IPv4 adresi; diğer IPv6 adresleri için adresin /64
  ağı (bir son kullanıcı bütün /64'ü döndürebilir). Adres ASGI sunucusunun
  bildirdiği eş adresidir; uygulama yönlendirme başlıklarını kendisi
  ayrıştırmaz. Ters vekil arkasında uvicorn'un `FORWARDED_ALLOW_IPS` ayarı
  vekili listelemelidir, aksi halde bütün istemciler vekilin adresini paylaşır.
- **Hesap anahtarı:** katlanmış e-posta adresinin SHA-256 özeti; Redis adresi
  hiçbir zaman tutmaz.
- **Giriş sırası:** üç giriş sınırlayıcısı parola işinden önce bu sırayla
  denetlenir. Başarılı giriş yalnızca kendi istemci + hesap penceresini
  sıfırlar; istemci ve hesap pencerelerini sıfırlamaz.
- `*` ile biten ayarlar iki alanlıdır: `__LIMIT` ve `__WINDOW_SECONDS`
  (ör. `CIRCUIF_SOCIAL__POST_LIMIT__LIMIT=50`); yalnızca biri verilirse diğeri
  varsayılanında kalır.
- Yazma sınırları veritabanı ve depolama işinden önce denetlenir; aşılan
  istek hiçbir şey yazmaz. Yeniden kimlik doğrulama, giriş ve
  `/auth/reactivate` hesap başına tek bir `login-account` bütçesini paylaşır.
- Harita (`map-read`), akış (`feed-read`) ve herkese açık sosyal/yardım
  okumaları (`public-read`) ayrı pencerelerde sayılır: akışta sayfa çevirmek
  haritayı aç bırakmaz (`app/core/public_read.py`). Ajanda, rozet, bildirim,
  yarışma, `/me` listeleri ve moderatör uç noktalarının ayrı bir hız sınırı
  yoktur.

### 1.6 Önbellek başlıkları

Token içeren yanıtlar (`/auth/register`, `/auth/login`, `/auth/reactivate`,
`/auth/refresh`) ve `/auth/me` `Cache-Control: no-store` ve `Pragma: no-cache`
ile, imzalı yükleme formu içeren `POST /media/uploads` yanıtı
`Cache-Control: no-store` ile döner. `/account`, `/settings`, `/me`, `/admin`
ve `/support` altındaki her yanıt (başarılı ve hata belgeleri dahil)
`Cache-Control: no-store`, `/messages` altındakiler `private, no-store` taşır.
`/help` yanıtları `public, max-age=<CIRCUIF_SUPPORT__HELP_CACHE_SECONDS>`
(3600 sn) ile döner.

### 1.7 Gizlilik kuralları

- Yanıt şemaları alan izin listeli `PublicSchema` sınıflarıdır; hassas sütun
  adları (`raw_location`, `altitude_m`, `exif`) ve geometri türleri bir yanıt
  şemasında tanımlanamaz. Bir test `app.openapi()` bileşenlerinin tamamında
  bunu doğrular.
- Ham GPS noktası, GPS yüksekliği, EXIF ve orijinal yüklemenin nesne anahtarı
  hiçbir yanıtta yoktur; gözlemin sahibine bile döndürülmez.
- Fotoğraflar her zaman EXIF'siz WebP türevleridir. Herkese açık türevin URL'si
  kalıcıdır (CDN); özel türevin URL'si kısa ömürlü bir presigned GET'tir
  (`CIRCUIF_STORAGE__PRESIGN_TTL_SECONDS`, varsayılan 300 sn).
- Harita (nokta ve yakındaki son gözlem kartları), yarışma kapakları ve
  etkinlik galerileri yalnızca public bucket URL'si verir, hiçbir zaman
  presigned URL vermez: fotoğrafın bütün türevleri public bucket'ta değilse
  (yayımlanması süren bir doğrulama, silinen veya geri alınan bir gözlem)
  URL `null` olur ya da öğe gösterilmez.
- İstemcinin konumu sunucuya hiçbir zaman koordinat olarak gönderilmez:
  `near` parametresi istemcinin kendi hesapladığı çözünürlük 5, 6 veya 7
  H3 hücresidir (küçük harfli onaltılık metin). Sunucu yalnızca hücrenin
  merkezini (veya bir üst hücresini) kullanır; değeri saklamaz ve loglamaz.
  Başka bir değer (çözünürlük, biçim, 16 karakterden uzun veya boşluklu
  metin) 422 `invalid_cell` döner.
- Harita görünümü `bbox=min_lon,min_lat,max_lon,max_lat` biçimindedir:
  sonlu sayılar, `min < max`, boylam -180..180, enlem -85..85, genişlik 180
  dereceden az (antimeridyeni kesen görünüm yoktur), metin en fazla 200
  karakter. Aksi halde 422 `invalid_bbox`.
- Herkese açık kullanıcı nesnesi `{id, username, display_name, avatar_url}`
  biçimindedir (OpenAPI bileşeni `PublicUserOut`); etkin olmayan
  (dondurulmuş, yasaklanmış, anonimleştirilmiş) hesaplar ve çağıranla
  aralarında iki yönden birinde engelleme olan kullanıcılar için `null` olur.
- Konum yalnızca gözlem içeriğinde ve her zaman gözlemin herkese açık
  gösterimiyle görünür. Fotoğraf ve not gönderileri, doğrudan mesaj
  fotoğrafları ve avatarlar hiç konum taşımaz; EXIF'leri saklanmaz ve
  orijinalleri bağlandıkları kayıt commit edilince silinir. Gönderi ve mesaj
  fotoğrafları her zaman özel bucket'tadır ve yalnızca isteğin görünürlük
  denetiminden sonra kısa ömürlü presigned URL olarak verilir; avatarlar ve
  herkese açık gözlem fotoğrafları kalıcı CDN URL'sidir. Türev nesne
  anahtarları sahibin kimliğini içermez.
- Kullanıcının göremediği her kaynak 404 ve kararlı bir kodla döner, hiçbir
  zaman 403 değil; var olduğu ele verilmez. Gönderi gövdeleri, yorumlar,
  mesajlar, biyografiler, şikâyet ayrıntıları ve destek metinleri olaylara,
  bildirim payload'larına, loglara, Redis'e veya Celery sonuçlarına hiç
  girmez.

### 1.8 Aşırı yük: 503

Her API süreci aynı anda en fazla `CIRCUIF_HTTP__MAX_IN_FLIGHT_REQUESTS`
(256) isteği işler. Sınır doluyken gelen istek beklemeden 503 `overloaded`
alır; veritabanı havuzundan `CIRCUIF_DATABASE__POOL_TIMEOUT_SECONDS` (5 sn)
içinde bağlantı alamayan istek 503 `service_unavailable` alır (sunucu
`database_pool_exhausted` uyarısını loglar). İkisi de problem+json'dur,
`Retry-After` başlığını ve `retry_after` alanını
(`CIRCUIF_HTTP__RETRY_AFTER_SECONDS`, 2 sn) taşır. Sağlık yoklamaları
(`/health/...`) hiçbir zaman reddedilmez. İstemci 503'ü `Retry-After` kadar
bekleyip yeniden denemelidir.

İstek gövdesi en fazla `CIRCUIF_HTTP__MAX_REQUEST_BODY_BYTES` (1 MiB) olabilir.
`Content-Length` sınırı aşan istek, uygulama gövdeyi okumadan 413
`payload_too_large` alır (problem+json, `max_bytes` alanı, `Connection: close`);
uzunluğu bildirilmeyen (chunked) gövde sınıra kadar okunur ve sınırı geçtiği
anda aynı yanıtı alır. Gövde sınırı eşzamanlı istek sınırının içinde
çalışır: dolu bir süreç isteği, gövdesinden hiçbir şey okumadan 503 ile
reddeder. Dosyalar API'den geçmez (bölüm 4: doğrudan nesne
deposuna presigned POST), bu yüzden meşru gövdeler bu sınırın çok altındadır.
En büyük meşru gövde bölgeli bir yarışmadır: ayarlar, en büyük bölgesi bu
sınıra sığmayan bir `CIRCUIF_CONTESTS__REGION_MAX_VERTICES` değerini açılışta
reddeder (köşe başına 48 bayt ve diğer alanlar için 192 KiB pay); köşe
sınırını yükselten, gövde sınırını da yükseltmelidir.
WebSocket çerçevelerinin kendi sınırı vardır (bölüm 18).

## 2. Kimlik: `/auth`

Ortak gövdeler:

- **`TokenPair`:** `access_token`, `token_type` (`"bearer"`), `expires_in`
  (access token'ın kalan saniyesi), `refresh_token`, `refresh_expires_in`
  (refresh token'ın kalan saniyesi).
- **`UserMe`:** `id`, `email`, `role` (`user` | `expert` | `moderator`),
  `status` (`active` | `frozen` | `banned` | `deleted`), `username`,
  `display_name` (`null` olabilir), `avatar_url` (başkalarının da gördüğü
  herkese açık avatar URL'si; avatar yoksa `null`), `specialties` (uzmanın
  inceleyebildiği kategori kodları, sıralı).

### 2.1 Kayıt: `POST /auth/register`

Hesap oluşturur ve oturum açar. Kimlik doğrulama istemez.

| Alan | Tür | Kural |
| --- | --- | --- |
| `email` | string | En fazla 320 karakter. NFKC normalize edilir ve kırpılır, sözdizimi DNS sorgusu olmadan denetlenir; alan adı küçük harfe çevrilir |
| `password` | string | En fazla 1024 karakter girdi; parola politikası: 10-256 karakter, yaygın, tekrarlı, ardışık veya e-postanın yerel kısmını içeren parolalar reddedilir ([architecture.md, bölüm 8.2](architecture.md#82-parolalar)) |
| `username` | string | Kırpıldıktan sonra `[A-Za-z0-9_.]` karakterlerinden 3-30 karakter |
| `display_name` | string, isteğe bağlı | NFKC, kırpılır, boşsa `null`; en fazla 80 karakter, tek satır; kontrol, çift yönlü metin denetim ve görünmez biçim karakterleri (U+2060..U+2064, U+FEFF, U+FFF9..U+FFFB) reddedilir |

Hız sınırından ve şema doğrulamasından sonra, parola özetlenmeden ve hiçbir
şey yazılmadan önce `username` ve verilmişse `display_name` içerik
moderasyonunun `identity` yüzeyinden geçer
([bölüm 16.4](#164-yerleşik-içerik-kuralları-ve-content_rejected)): ayrılmış
personel kelimeleri (ör. `admin`, `destek`, `circuif` içeren adlar), yasaklı
terimler, bağlantılar ve koordinatlar 422 `content_rejected` döner.

Yanıt **201** `{"user": UserMe, "tokens": TokenPair}`.

Hatalar: 422 `invalid_email`; 422 `weak_password` (`issues`: `too_short`,
`too_long`, `too_common`, `repetitive`, `sequential`, `contains_email`); 409
`email_taken`, 409 `username_taken` (eşzamanlı kayıtlarda da kısıt adıyla
yakalanır); 422 `content_rejected`; 422 `request_validation_failed`
(kullanıcı adı veya görünen ad kuralı); 429 `rate_limited` (`register`); 503
`moderation_unavailable`.

### 2.2 Giriş: `POST /auth/login`

Gövde: `email` (1-320), `password` (1-1024). Yanıt **200**
`{"user": UserMe, "tokens": TokenPair}`; her giriş yeni bir token ailesi
başlatır.

- Bilinmeyen e-posta ve yanlış parola aynı yanıtı alır: 401
  `invalid_credentials`. Bilinmeyen adreste de bir Argon2 doğrulaması
  çalışır; yanıt süresi kayıtlı adresleri ele vermez.
- Hesap durumu yalnızca parola doğruysa denetlenir: 403 `account_banned`,
  403 `account_frozen`; silinmiş hesap 401 `invalid_credentials`.
- Parola özeti eski parametrelerle üretilmişse girişte yeniden özetlenir.
- 429 `rate_limited` (`login`, `login-ip`, `login-account`).

### 2.3 Yenileme: `POST /auth/refresh`

Gövde: `refresh_token` (1-256). Yanıt **200** `{"tokens": TokenPair}`.

Rotasyon katıdır (ek süre penceresi yoktur): her yenileme sunulan token'ı
`rotated` olarak iptal eder ve aynı ailede halefini üretir; halefin ömrü yeniden
`refresh_token_ttl_seconds` (30 gün) olur. Yanıtı kaybeden istemci yeniden
giriş yapmalıdır.

| Durum | Yanıt |
| --- | --- |
| Bilinmeyen, süresi dolmuş veya `rotated` dışında bir nedenle iptal edilmiş token | 401 `invalid_refresh_token` |
| Hesap etkin değil | Aile iptal edilir; 401 `invalid_refresh_token` |
| Daha önce kullanılmış (`rotated`) token yeniden sunuldu | Ailenin bütün canlı token'ları `reuse_detected` ile iptal edilir, uyarı loglanır; 401 `refresh_token_reused` |
| Sınır aşıldı | 429 `rate_limited` (`refresh`) |

Yeniden kullanım tespit edilince hesabın `token_version` değeri ayrı kısa bir
işlemde artırılır ve kimlik durumu önbelleği geçersiz kılınır: o hesabın daha
önce verilmiş access token'ları da hemen geçersiz olur.

### 2.4 Çıkış: `POST /auth/logout`

Bearer gerekir. Gövde: `refresh_token`. Yanıt **204**. Token çağırana aitse
ailesi `logout` ile iptal edilir; değilse yanıt aynıdır (başka bir kullanıcının
token'ı hakkında bilgi verilmez). Çağrıda kullanılan access token'ın `jti`
değeri denylist'e yazılır.

### 2.5 Tüm oturumlardan çıkış: `POST /auth/logout-all`

Bearer gerekir, gövde yoktur. Yanıt **204**. `users.token_version` artırılır
(bütün access token'lar geçersiz olur), bütün canlı refresh token'lar `logout`
ile iptal edilir, kimlik durumu önbelleği geçersiz kılınır ve çağrıdaki access
token denylist'e yazılır.

### 2.6 Hesabım: `GET /auth/me`

Bearer gerekir. Yanıt **200** `UserMe`. Hesap artık yoksa 401 `token_revoked`.

Dondurulmuş hesabı yeniden etkinleştirme (`POST /auth/reactivate`) ve parola,
dondurma ve silme uç noktaları [bölüm 19.6](#196-parola-dondurma-silme-ve-yeniden-etkinleştirme)'dadır.

## 3. Tür ansiklopedisi: `/species`

Üç uç nokta da herkese açıktır (kimlik doğrulama istemez). Yayılış alanı
poligonu hiçbir yanıtta yoktur; yalnızca `has_habitat_range` döner. Referans
görseller public bucket'taki nesnelerin herkese açık URL'leridir.

### 3.1 Kategoriler: `GET /species/categories`

Yanıt **200** `{"items": [CategoryOut]}`; etkin kategoriler gösterim sırasıyla
(`sort_order`, `code`). `CategoryOut`: `code`, `name_tr`, `name_en`, `kind`
(`biological` | `geological` | `landform`), `icon_url`. Liste Redis'te 10 dk
önbelleklenir; Redis erişilemezse veritabanından okunur.

### 3.2 Listeleme ve arama: `GET /species`

| Parametre | Kural |
| --- | --- |
| `q` | Arama metni (bilimsel, Türkçe veya İngilizce ad), 1-100 karakter; katlamadan sonra en az 2 harf veya rakam |
| `category` | Kategori kodu (1-32) |
| `endemic`, `protected`, `sensitive` | `true` / `false` filtreleri (`sensitive`: konumu genelleştirilen türler) |
| `limit`, `cursor` | [Sayfalama](#14-sayfalama) |

- `q` yoksa etkin kayıtlar `scientific_name`, `id` sırasıyla sayfalanır.
- `q` varsa en iyi `limit` eşleşme tek sayfa olarak döner (`next_cursor`
  her zaman `null`); `q` ile birlikte gönderilen `cursor` 422
  `invalid_cursor` olur.
- Arama Türkçe harfleri ve büyük/küçük harfi hem sorguda hem adlarda aynı
  biçimde katlar: "cigdem", "ÇİĞDEM" ve "ILGIN" Çiğdem ve Ilgın'ı bulur.
  Sıralama: adın tam eşleşmesi, sorguyla başlayan bir ad kelimesi, ardından
  pg_trgm `word_similarity` en az 0,4; eşitlikte `scientific_name`, `id`.

Yanıt **200** `CursorPage[SpeciesSummary]`. `SpeciesSummary`: `id`,
`scientific_name`, `common_name_tr`, `common_name_en`, `category_code`,
`is_endemic`, `is_protected`, `iucn_status`, `is_location_sensitive`,
`has_habitat_range`, `cover_image_url`.

Hatalar: 422 `invalid_search_query`, 422 `invalid_cursor`, 422
`request_validation_failed`.

### 3.3 Tür ayrıntısı: `GET /species/{species_id}`

Yanıt **200** `SpeciesDetail`: `SpeciesSummary` alanları ve `taxon_rank`,
`kingdom`, `phylum`, `class_name`, `order_name`, `family`, `genus`,
`description`, `endemic_region`, `active_months` (1-12), `rarity_score`
(0-1), `external_refs` (ör. `{"gbif_key": 3033830}`), `images`
(`id`, `url`, `license`, `attribution`, `source_url`, `is_primary`).

Hatalar: 404 `species_not_found` (bilinmeyen veya pasif kayıt).

Faz 2'de ansiklopediye yazan bir uç nokta yoktur; kayıtlar servis katmanıyla
(`app.modules.species.service.create_species`, `add_reference_media`) eklenir.

## 4. Medya: `/media`

### 4.1 Yükleme izni: `POST /media/uploads`

Bearer gerekir; `purpose = observation` ayrıca `observation:submit` izni ister.
Gövde:

| Alan | Kural |
| --- | --- |
| `purpose` | `observation`, `post`, `message` veya `avatar`. Sistem amaçları (`species_reference`, `badge_icon`, `contest_cover`, `event_gallery`) istemciye açık değildir (422 `request_validation_failed`) |
| `content_type` | `image/jpeg`, `image/png`, `image/webp` veya `image/heic` (1-100 karakter) |
| `byte_size` | Dosyanın tam boyutu (bayt), 1 ile `CIRCUIF_STORAGE__MAX_UPLOAD_BYTES` (15 MiB) arası; `avatar` amacında en fazla `CIRCUIF_ACCOUNT__AVATAR_MAX_BYTES` (5 MiB) |

Yanıt **201**, `Cache-Control: no-store`:

```json
{
  "media_id": "0193...",
  "upload": {"url": "http://localhost:9000/circuif-originals", "fields": {"key": "uploads/...", "Content-Type": "image/jpeg", "...": "..."}, "expires_at": "2026-12-16T10:05:00Z"},
  "max_bytes": 482113
}
```

- `media_assets` satırı `pending_upload` durumunda oluşur. Form tam olarak bu
  anahtarı, `content_type` değerini ve 1 ile `byte_size` arasındaki boyutu
  imzalar; `CIRCUIF_STORAGE__UPLOAD_PRESIGN_TTL_SECONDS` (300 sn) süresince
  geçerlidir. `max_bytes` bildirilen boyuta eşittir.
- İstemci dosyayı `upload.url` adresine `multipart/form-data` ile gönderir:
  önce `fields` içindeki her alan aynen, en sonda dosya `file` alanında.
  Başarılı yükleme S3'ten 204 döner.
- Yükleme burada onaylanmaz; dosyayı kullanan özellik onaylar: gözlem
  ([bölüm 5.1](#51-gözlem-gönderme-post-observations)), gönderi
  ([bölüm 14.1](#141-gönderi-oluşturma-post-posts)), mesaj
  ([bölüm 17.2](#172-mesaj-gönderme)) ve avatar
  ([bölüm 19.5](#195-avatar)). Adım adım protokol:
  [bölüm 21.2](#212-fotoğraf-yükleme-protokolü).

Hatalar: 401; 403 `permission_denied`; 422 `unsupported_content_type`; 422
`upload_too_large` (`max_bytes` = depolama sınırı); 422
`request_validation_failed`; 429 `rate_limited` (`media-upload`; sınır geçersiz
istekleri de sayar).

### 4.2 Yükleme onayı ve fotoğrafın işlenmesi

Bu adımların uç noktası yoktur; gözlem akışı içinde çalışırlar:

- **Onay (`confirm_upload`):** `uploads/` nesnesi HEAD ile denetlenir, ETag'e
  bağlı kopyayla değişmez `ingested/` anahtarına taşınır ve satır `uploaded`
  olur. Tekrarlanan veya eşzamanlı çağrılar güvenlidir; terfiden sonra commit
  edilemeden çöken bir onay sonraki çağrıda `ingested/` kopyasından tamamlanır.
  Hatalar: 404 `media_not_found` (bilinmeyen, başkasının, başka amaçlı, silinmiş,
  `failed` veya `quarantined` medya), 422 `upload_missing` (dosya yüklenmemiş),
  422 `upload_invalid` (tür veya boyut uyuşmuyor), 409 `upload_changed` (form
  terfi sırasında yeniden kullanıldı).
- **İşleme (`process_media`, doğrulama işçisi):** görüntü içerik türünün
  belirttiği biçimde çözülür; `CIRCUIF_MEDIA__MAX_IMAGE_PIXELS` üstü piksel
  sayısı piksel verisi açılmadan reddedilir (sıkıştırma bombası); çok
  karelilerde ilk kare kullanılır. EXIF yönü uygulanır, saydamlık beyaz zemine
  basılır. EXIF'ten yalnızca izin listesindeki alanlar (GPS enlem/boylam/
  yükseklik, `DateTimeOriginal` ve ofseti, `Make`, `Model`, `LensModel`) hassas
  `media_assets.exif` sütununa yazılır; `captured_at` yalnızca kamera UTC
  ofsetini kaydettiyse doldurulur. SHA-256, pHash/dHash ve gömme hesaplanır;
  EXIF'siz WebP türevleri `thumb_256` ve `display_1280` (en uzun kenar
  `CIRCUIF_MEDIA__THUMBNAIL_PX` / `CIRCUIF_MEDIA__DISPLAY_PX`, büyütülmez)
  yazılır. Gözlem fotoğraflarının türevleri doğrulanana kadar özeldir.
  Gönderi, mesaj ve avatar fotoğrafları istekte işlenir; EXIF ve gömme
  saklanmaz, türevler özel bucket'a yazılır (avatar moderasyondan sonra
  herkese açık bucket'a taşınır). Türev anahtarları
  `derived/<amaç>/<yyyy>/<mm>/<medya kimliği>/<türev>.webp` biçimindedir ve
  sahibin kimliğini içermez.
- **Bağlama ve orijinalin silinmesi:** gönderi, mesaj ve avatar medyası onu
  kullanan satırla aynı işlemde bağlanır (`attached_at`); commit'ten sonra
  orijinal (`ingested/`) nesne ve EXIF silinir. Bağlanmamış yüklemeler
  `CIRCUIF_MEDIA__ORPHAN_GRACE_SECONDS` (24 saat) sonra medya GC'si tarafından
  atılır ([bölüm 22.1](#221-periyodik-ve-altyapı-görevleri)).
- **Görünürlük değişikliği (`set_visibility`):** türevler aynı anahtarla
  diğer bucket'a kopyalanır, `variants` güncellenir, eski kopyalar silinir.
  Herkese açık türevler `Cache-Control: public, max-age=3600`, özel türevler
  `private, no-store` ile yazılır; özele dönen bir fotoğraf tarayıcı ve CDN
  önbelleklerinde en fazla 1 saat görünebilir.

## 5. Gözlemler: `/observations`

### 5.1 Gözlem gönderme: `POST /observations`

Bearer + `observation:submit` gerekir; `observation-write` sınırı (saatte 120)
veritabanı işinden önce denetlenir. Gövde:

| Alan | Tür | Kural |
| --- | --- | --- |
| `media_id` | UUID | Çağıranın `observation` amaçlı yüklemesi |
| `latitude`, `longitude` | sayı | WGS84 derece, -90..90 / -180..180, sonlu |
| `altitude_m` | sayı, isteğe bağlı | GPS yüksekliği, -11000..9000 m (yalnızca konum `exact` ise başkalarına gösterilir) |
| `coordinate_uncertainty_m` | sayı, isteğe bağlı | 0..100000 m |
| `location_source` | string | `exif`, `device_gps` veya `manual` |
| `observed_at` | zaman damgası | UTC ofsetli; en fazla 5 dk ileride, 1900-01-01 UTC'den önce olamaz |
| `category_code` | string, isteğe bağlı | Etkin bir kategori (1-32); verilmez ve tür önerilirse önerilen türün kategorisi atanır (gözlem o kategorinin uzmanlarına gider) |
| `suggested_species_id` | UUID, isteğe bağlı | Etkin bir tür; kategori verildiyse aynı kategoriden |
| `note` | string, isteğe bağlı | NFC, satır sonları `\n`, kırpılır, boşsa `null`; en fazla 2000 karakter; `\n` ve `\t` dışındaki kontrol karakterleri, çift yönlü metin denetimleri ve görünmez biçim karakterleri reddedilir; ikiden fazla boş satır ikiye iner |
| `visibility` | string | `public` (varsayılan), `followers` veya `private` |
| `location_visibility` | string, isteğe bağlı | `exact`, `generalized` veya `hidden`; verilmezse kullanıcının varsayılanı (`user_settings.location_precision`, satır yoksa `exact`) |

İşleyiş:

1. Aynı `media_id` için çağıranın gözlemi varsa (tekrarlanan gönderim) gövde
   ne olursa olsun mevcut gözlem 202 ile döner ve yeni olay yazılmaz.
2. Boş olmayan `note` yükleme onaylanmadan önce içerik moderasyonunun
   `observation_note` yüzeyinden geçer: koordinat paylaşımı (ör. `38.55120,
   27.40130`, harita bağlantısı), yasaklı terimler ve fazla bağlantı 422
   `content_rejected`; moderasyon erişilemezse 503 `moderation_unavailable`.
   İki durumda da hiçbir şey saklanmaz ve yükleme onaylanmamış kalır; istemci
   başka bir notla yeniden gönderebilir. Notlar sonradan düzenlenemez.
3. Girdi doğrulanır (zaman penceresi, kategori, önerilen tür) ve konum
   genelleştirilir. Önerilen tür yoksa konum hassas sayılır (fail-closed):
   uygulanan görünürlük en az `generalized`, hücre çözünürlüğü 6 olur.
4. Yükleme onaylanır ([bölüm 4.2](#42-yükleme-onayı-ve-fotoğrafın-işlenmesi)).
5. Gözlem `pending` durumunda ve `observation.submitted` olayı tek işlemde
   yazılır; commit'ten sonra relay'e tetik gönderilir.
6. Aynı yüklemenin eşzamanlı ikinci gönderimi `uq_observations_media_id`
   kısıtında kaybeder ve kazananın gözlemini 202 ile alır.

Yanıt **202** `ObservationOut` ve `Location: <GET /observations/{id} mutlak
adresi>`. Doğrulama arka planda sürer.

Hatalar: 401 `authentication_required`; 403 `permission_denied`; 404
`media_not_found` (bilinmeyen, başkasına ait, başka amaçlı veya silinmiş
yükleme); 409 `media_already_used` (çağıranın sildiği bir gözlemin yüklemesi);
422 `invalid_observed_at`, 422 `unknown_category`, 422 `unknown_species`, 422
`species_category_mismatch`; onaydan gelen 422 `upload_missing`, 422
`upload_invalid`, 409 `upload_changed`; 422 `content_rejected`; 422
`request_validation_failed` (koordinat, yükseklik, belirsizlik sınırları ve
not kuralları dahil); 429 `rate_limited`; 503 `moderation_unavailable`.

### 5.2 Gözlemlerim: `GET /observations/mine`

Bearer gerekir. Parametreler: `status` (isteğe bağlı: `pending`, `processing`,
`verified`, `expert_review`, `rejected`), `limit`, `cursor`. Yanıt **200**
`CursorPage[ObservationOut]`: çağıranın silinmemiş gözlemleri, yeniden eskiye.
İmleç durum filtresine bağlı değildir. Hatalar: 422 `invalid_cursor`, 422
`request_validation_failed`.

### 5.3 Gözlem ayrıntısı: `GET /observations/{observation_id}`

Kimlik doğrulama isteğe bağlıdır ([bölüm 1.2](#12-kimlik-doğrulama)).

- Gözlemin sahibi onu silinmedikçe her durumda görür.
- Diğer herkes `verified` ve silinmemiş gözlemi şu durumda görür: içerik
  görünürlüğü `public` (anonim dahil) veya `followers` ve çağıran etkin
  sahibin kabul edilmiş takipçisi; sahip etkin ve iki yönde de engelleme yok.
  `private` içerik yalnızca sahibine görünür.
- `user` nesnesi yalnızca sahip etkinse ve profili çağırana açıksa doludur;
  gizli bir profilin herkese açık gözlemi bilimsel kayıt olarak görünür ama
  sahibine atfedilmez.
- Görünmeyen her gözlem 404 `observation_not_found` döner; özel bir gözlemin
  varlığı ele verilmez.

Yanıt **200** `ObservationOut`. Hatalar: 401 (geçersiz başlık), 404
`observation_not_found`.

### 5.4 Gözlem silme: `DELETE /observations/{observation_id}`

Bearer gerekir; yalnızca sahibi. Yanıt **204**.

- Satır `FOR UPDATE` ile kilitlenir, `deleted_at` yazılır (`version_id`
  artar) ve `observation.deleted` olayı (`was_verified`) aynı işlemde
  kaydedilir.
- Commit'ten sonra fotoğrafın türevleri özel bucket'a taşınır. Taşıma
  başarısız olursa yanıt yine 204'tür; uyarı loglanır ve reconcile görevi
  onarır.
- Tekrarlanan DELETE 204 döner, yeni olay yazmaz ve taşımayı yeniden dener.
- Başkasının veya bilinmeyen gözlem: 404 `observation_not_found`.

### 5.5 `ObservationOut`

| Alan | Açıklama |
| --- | --- |
| `id`, `status`, `category_code`, `visibility`, `note` | Gözlem alanları |
| `user` | `{id, username, display_name, avatar_url}`; etkin olmayan, anonimleştirilmiş veya profili çağırana kapalı sahipte `null` |
| `species` | Doğrulanmış tür `{id, scientific_name, common_name_tr, common_name_en, category_code, is_endemic, is_protected, is_location_sensitive}` veya `null`. `is_location_sensitive` türün güncel hassasiyetidir; istemci konumun neden genelleştirildiğini açıklamak için kullanır |
| `suggested_species` | Kullanıcının önerdiği tür (aynı biçim) veya `null` |
| `confidence_score` | Otomatik doğrulamanın toplam skoru (0-1) veya `null` |
| `rejection_reason`, `verification_method`, `verified_at` | Karar alanları (`verification_method`: `automatic` veya `expert`) |
| `observed_at`, `created_at` | Zaman damgaları |
| `media` | `{thumb_url, display_url}`; fotoğraf işlenene kadar ikisi de `null`, özelken presigned URL |
| `location` | Aşağıdaki herkese açık konum gösterimi |
| `requested_location_visibility` | Kullanıcının istediği görünürlük; yalnızca sahibine dolu, diğerlerine `null` |

Konum gösterimi (`location`), yalnızca herkese açık sütunlardan üretilir:

| `location.visibility` | `latitude`, `longitude` | `public_altitude_m` | `cell` |
| --- | --- | --- | --- |
| `hidden` | `null` | `null` | `null` |
| `generalized` | H3 hücre merkezi | `null` | `{h3, resolution}` |
| `exact` | Gönderilen nokta | GPS yüksekliği (varsa) | `{h3, resolution}` |

`h3`, standart küçük harfli onaltılık H3 indeksidir. Hassas türlerde ve türü
henüz belli olmayan gözlemlerde görünürlük en az `generalized`, çözünürlük
en fazla 6'dır ([architecture.md, bölüm 7.4](architecture.md#74-genelleştirme-kuralı)).

`duplicate_of_id`, `is_location_sensitive`, `coordinate_uncertainty_m` ve
`location_source` döndürülmez.

### 5.6 Durum yaşam döngüsü

| Durum | Anlamı | Sonraki durumlar |
| --- | --- | --- |
| `pending` | Kaydedildi, doğrulama bekliyor (ya da geçici bir hatadan sonra yeniden deneme bekliyor) | `processing` |
| `processing` | Doğrulama işçisi bir denemeyi yürütüyor | `verified`, `rejected`, `expert_review`, `pending` |
| `expert_review` | Otomatik doğrulama karar veremedi; uzman bekliyor | `verified`, `rejected` |
| `verified` | Tür kesinleşti (otomatik veya uzman) | — |
| `rejected` | Reddedildi (`rejection_reason`) | — |

Silme durumdan bağımsızdır (`deleted_at`).

### 5.7 Gözlem görünürlüğü: `PATCH /observations/{observation_id}`

Bearer, `observation-write` sınırı; yalnızca sahibi. Gövde
`ObservationVisibilityUpdate {visibility?, location_visibility?}`: en az bir
alan, `null` kabul edilmez (aksi halde 422 `empty_update`). Gözlem satırı
kilitlenir (silme, sonuçlandırma ve uzman kararıyla aynı kilit; eski sürüme
dayanan bir uzman kararı sonra 409 `stale_version` alır). Konum görünürlüğü
değişirse konum yeniden genelleştirilir: hassas veya türü belli olmayan
gözlemde `exact` istenirse uygulanan değer `generalized` olur. Bir şey
değiştiyse `observation.visibility_changed` olayı yazılır; ajanda, harita,
yarışmalar ve akış güncel duruma göre yakınsar (paylaşım gönderisi gözlem
`private` iken gizlenir, yeniden açılınca geri gelir). Fotoğrafın bucket'ı
commit'ten sonra yeni duruma taşınır. Yanıt **200** `ObservationOut` (sahip
görünümü). Hatalar: 404 `observation_not_found` (başkasının, bilinmeyen veya
silinmiş); 422 `empty_update`, `request_validation_failed`; 429
`rate_limited`.

Bütün gözlemlere tercih edilen konum hassasiyetini uygulamak için
[bölüm 19.2](#192-konum-tercihini-uygulama)'ye bakın.

### 5.8 Bir türün son gözlemleri: `GET /species/{species_id}/observations`

İsteğe bağlı token, `map-read` sınırı. Parametreler `limit` (1-50, varsayılan
20) ve `cursor` (kapsam `"observations.species"`). Türün, çağıranın gözlem
okuma kuralına göre görebildiği doğrulanmış gözlemleri, `verified_at` ve `id`
azalan sırada döner (yukarıdaki [bölüm 5.3](#53-gözlem-ayrıntısı-get-observationsobservation_id)
kuralı). Yanıt **200** `CursorPage[ObservationCardOut]`:

| Alan | Açıklama |
| --- | --- |
| `id`, `observed_at`, `verified_at` | Gözlem |
| `species` | `ObservationSpeciesOut` (`is_location_sensitive` dahil) |
| `media` | `{thumb_url, display_url}` |
| `observer` | Herkese açık kullanıcı nesnesi veya `null` |
| `location` | `GET /observations/{observation_id}` ile aynı herkese açık gösterim; tür konum hassassa veya konum gizliyse her zaman `null` (hassas türlerin tek konum görünümü ısı haritasıdır) |

Sayfa sabit sayıda sorguyla kurulur (`limit`'ten bağımsız). Hatalar: 404
`species_not_found` (bilinmeyen veya pasif tür); 422 `invalid_cursor`; 429
`rate_limited`.

## 6. Uzman incelemesi: `/review`

Üç uç nokta da Bearer + `observation:review` (rol `expert`) ister; diğer
roller 403 `permission_denied` alır. Uzman bir gözlemi üç çağrıda karara
bağlar: kuyruk, ayrıntı, karar (FOG-7).

**Kapsam** (kuyruk, ayrıntı ve karar için tek koşul): `status =
'expert_review'`, silinmemiş ve kategorisi yok ya da uzmanın uzmanlık
alanlarından biri. Uzmanlık alanı olmayan bir uzman yalnızca kategorisiz
gözlemleri görür (fail-closed). Uzmanın kendi gözlemi kuyrukta yer almaz;
ayrıntı ve kararda 403 `own_observation` döner. Kapsam dışındaki her gözlem
404 `observation_not_found` olur. İçerik görünürlüğü kapsamın parçası
değildir: `private` ve `followers` gözlemler de incelenir.

**Uzmana gösterilen konum:** gözlem hassassa, türü henüz yoksa (her
`expert_review` gözleminde böyledir) ya da konumu `hidden` ise yalnızca
çözünürlük 6 (veya daha kaba) H3 hücresi ve merkezi (`location.region`);
aksi halde tam olarak herkese açık gösterim (`location.public`). Ham nokta,
GPS yüksekliği, EXIF ve orijinal dosya hiçbir zaman gösterilmez.

### 6.1 Kuyruk: `GET /review/queue`

Parametreler: `category` (1-32; kapsam içinde daraltır, uzmanlık dışı bir
kategori boş liste döner), `limit`, `cursor`. Yanıt **200**
`CursorPage[ReviewQueueItem]`, eskiden yeniye (`created_at`, `id`).

`ReviewQueueItem`:

| Alan | Açıklama |
| --- | --- |
| `observation_id`, `created_at`, `category_code`, `is_location_sensitive` | Gözlem alanları |
| `thumb_url` | `thumb_256` türevi (özelken presigned), işlenmemişse `null` |
| `predicted_species` | Saklanan ilk tahmin (`approve` bunu onaylar) veya `null` |
| `predicted_confidence` | Son hatasız `visual_recognition` satırındaki ilk tahminin güveni; yalnızca o satırın tahmini saklanan tahminle aynıysa |
| `suggested_species` | Kullanıcının önerisi veya `null` |
| `confidence_score` | Otomatik toplam skor |
| `reasons` | Son hatasız `aggregate` satırındaki inceleme nedenleri ([bölüm 23.4](#234-uzmana-yönlendirme-nedenleri)) |
| `exif_distance_km` | Konum tutarlılığı kuralının (`location_consistency`) bulduğu, fotoğrafın EXIF GPS noktası ile gönderilen konum arasındaki uzaklık; 5 km'ye yuvarlanmış tam sayı, kural çalışmadıysa veya GPS yoksa `null`. Koordinat hiçbir zaman gösterilmez |

Hatalar: 422 `invalid_cursor`, 422 `request_validation_failed`.

### 6.2 Karar ekranı: `GET /review/observations/{observation_id}`

Yanıt **200** `ReviewDetailOut`: `ReviewQueueItem` alanları ve

| Alan | Açıklama |
| --- | --- |
| `status`, `observed_at` | Gözlem alanları |
| `version_id` | Kararda gönderilecek iyimser kilit değeri |
| `display_url` | `display_1280` türevi (özelken presigned) |
| `predictions` | Son tanıma çalışmasının tahminleri, en iyisi önce: `{species, scientific_name, confidence}` |
| `habitat` | Bölge uyumu kuralının (`habitat_match`) sonucu: `{outcome, score, explanation, species_id, inside, distance_km (tam km), in_season}` veya `null`. Aynı adımda çalışan konum tutarlılığı kuralı ayrı satırdır; özet satırı kural adıyla seçilir |
| `external_reference` | Dış referans sonucu: `{outcome, score, explanation, source, matched}` veya `null` |
| `location` | `{region: {h3, resolution, center: {latitude, longitude}} \| null, public: <herkese açık konum> \| null}`; ikisinden tam olarak biri dolu |
| `trail` | Bütün `verification_logs` satırları `(attempt, seq)` sırasıyla: `{attempt, seq, step, rule_name, rule_version, outcome, score, weight, explanation, details, duration_ms, created_at}` |
| `similar` | En benzer 3 görsel: `{purpose, similarity (4 basamak), phash_distance, dhash_distance, observation_id, observation_status, observation_deleted}`; tür referans görsellerinde gözlem alanları `null` |

Denetim izi temizlenerek gösterilir: konum taşıyabilecek anahtarlar
(`latitude`, `lng`, `cell`, `h3`, `geometry`, `wkt`, hassas sütun adları ve
benzerleri) her derinlikte atılır, orijinal yükleme anahtarı (`ingested/`,
`uploads/`) içeren metinler `null` olur, iç içelik 16 düzeyde kesilir.
Gözlemcinin kimliği, notu, medya kimlikleri ve denetim satırlarının
`actor_id` değeri döndürülmez; benzer görsellerin küçük resmi gösterilmez.

Hatalar: 404 `observation_not_found`, 403 `own_observation`.

### 6.3 Karar: `POST /review/observations/{observation_id}/decision`

Gövde `action` alanına göre ayrışan bir birleşimdir; bilinmeyen alanlar 422
döner. Her eylem tam sözleşme gövdesini kabul eder: eyleme uymayan üye yok
ya da `null` olabilir, dolu olması 422'dir.

| `action` | Zorunlu alanlar | Karar |
| --- | --- | --- |
| `approve` | `version_id` | Saklanan tahmin edilen tür, yoksa kullanıcının önerisi |
| `correct_and_approve` | `species_id`, `version_id` | Verilen tür (uzmanın uzmanlık alanlarından birindeki etkin bir ansiklopedi kaydı) |
| `reject` | `rejection_reason`, `version_id` | Ret (`duplicate`, `not_nature`, `low_quality`, `misidentified`, `out_of_range`, `inappropriate`, `other`) |

`version_id` 1..2^31-1; `comment` isteğe bağlıdır (NFC, satır sonları `\n`,
kırpılır, boşsa `null`, en fazla 1000 karakter, kontrol ve çift yönlü metin
denetim karakterleri reddedilir) ve denetim izine maskelenerek yazılır.

Yanıt **200** `ReviewDecisionOut`: `observation_id`, `status`, `species`,
`rejection_reason`, `verification_method` (`expert`), `verified_at`,
`is_location_sensitive`, `version_id` (yeni değer) ve `duplicate_copies`
(her zaman vardır; aşağıda).

Kararın etkileri (tek işlem): durum, tür, karar veren uzman ve
`verification_method = expert`; hassasiyet anlık görüntüsü (onayda türün
hassasiyeti, retta `true`, fail-closed) ve konumun ham noktadan ve istenen
görünürlükten yeniden genelleştirilmesi; `expert_decision` adımında bir
`verification_logs` satırı; `observation.verified` veya
`observation.rejected` olayı. Commit'ten sonra relay tetiklenir ve fotoğraf
taşınır: doğrulanmış `public` gözlemde public bucket'a, diğer her durumda
özele. Taşıma başarısız olursa karar yine 200 döner, reconcile görevi onarır.

**Kopyaların sonuçlandırılması (Faz 3).** `approve` ve `correct_and_approve`,
onaylanan gözlemin en son hatasız `duplicate_check` satırında `conflict: true`
olarak işaretlenmiş (sayılmamış, yok sayma nedeni olmayan) ve `(created_at,
id)` sırasında gözlemden sonra gelen kopyaları aynı işlemde sonuçlandırır:

| Kopyanın durumu | Eylem (`action`) | Sonuç | Olay |
| --- | --- | --- | --- |
| `verified` | `revoked` | `rejected`, `rejection_reason = duplicate`, `duplicate_of_id` = onaylanan gözlem, `species_id` ve `verified_at` temizlenir | `observation.verification_revoked` (kopyanın kendi türüyle, `reason = duplicate`) |
| `expert_review` | `rejected` | `rejected`, `rejection_reason = duplicate`, `duplicate_of_id` = onaylanan gözlem; kuyruktan çıkar | `observation.rejected` (`rejection_reason = duplicate`, `verification_method = expert`) |
| Diğer durumlar veya silinmiş kopya | — | Dokunulmaz | — |

Sonuçlandırılan her kopyanın `verification_method` değeri `expert`,
`verified_by_id` değeri karar veren uzman olur; konumu fail-closed yeniden
genelleştirilir (hassas sayılır). Her kopyaya `expert_decision` adımında,
`duplicate_revocation` kuralıyla (sürüm `1`, sonuç `failed`) bir
`verification_logs` satırı yazılır: `details = {action: "revoke",
original_observation_id, species_id, previous_status}`. Kopyaların olayları
onaylanan gözlemin olayının kimliğini `causation_id` olarak taşır. Kopyalar
tek deyimde `(created_at, id)` sırasıyla `FOR UPDATE` kilitlenir. Reddetme
kararı kopya sonuçlandırmaz. Commit'ten sonra önce onaylanan gözlemin, sonra
her kopyanın fotoğrafı taşınır (kopyalarınki özele döner); bir taşımanın
hatası diğerlerini durdurmaz.

`duplicate_copies`: `[{"observation_id": "...", "action": "revoked" |
"rejected"}]`, kilit sırasıyla; ret kararlarında ve çakışan kopyası olmayan
onaylarda boş liste. Yeni hata kodu yoktur; kopya üzerinde süren başka bir
karar onayın kilidini bekler ve kendisi 409 `not_reviewable` alır.

Hatalar:

| Kod | Durum |
| --- | --- |
| 404 `observation_not_found` | Kapsam dışında veya silinmiş (istekten önce karara bağlanmış gözlem de kapsam dışıdır) |
| 403 `own_observation` | Uzmanın kendi gözlemi |
| 409 `not_reviewable` | Kapsam kontrolüyle satır kilidi arasında başka bir uzman karar verdi |
| 409 `stale_version` | `version_id` güncel değil (ör. sahibi bu sırada sildi) veya eşzamanlı bir yazma yakalandı |
| 422 `species_required` | `approve`: ne tahmin edilen ne önerilen tür var |
| 422 `unknown_species` | Karar verilen tür yok veya pasif (emekli bir tahmin sessizce öneriye düşmez) |
| 422 `species_outside_specialty` | Onaylanan türün kategorisi uzmanın uzmanlık alanlarında değil (uzman yine de reddedebilir; onayı ilgili alanın uzmanı verir) |
| 422 `request_validation_failed` | Gövde geçersiz |

## 7. Keşif ajandası: `/journal`

Ajanda, `observation.verified` olayının `agenda` tüketicisinin
`journal_entries` tablosuna yazdığı projeksiyondur
([architecture.md, bölüm 5.11](architecture.md#511-keşif-ajandası)). Her
doğrulanmış gözlem bir kayıttır; kullanıcı ve tür başına en erken kayıt
(`observed_at`, eşitlikte `observation_id`) "ilk gözlem" olarak işaretlidir.

**`JournalEntryOut`:** `observation_id`, `species` (`ObservationOut.species`
biçimi), `category_code` (doğrulanan türün kategorisi), `observed_at`,
`is_first_of_species`, `media` (`{thumb_url, display_url}`; herkese açık
URL veya fotoğraf özelken kısa ömürlü presigned URL), `location` (herkese
açık konum gösterimi, [bölüm 5.5](#55-observationout); sahibine de ham nokta
dönmez).

### 7.1 Ajandam: `GET /journal`

Bearer gerekir. Çağıranın bütün kayıtları (her içerik görünürlüğü), gözlem
zamanına göre yeniden eskiye. Parametreler: `category` (1-32 karakter),
`species_id`, `limit`, `cursor` ([sayfalama](#14-sayfalama), kapsam
`"journal"`). Yanıt **200** `CursorPage[JournalEntryOut]`.

Gözlemi bu arada silinmiş, doğrulaması kalkmış veya bulunamayan kayıtlar
(kaldırma olayı henüz işlenmemişken) sayfadan atılır; sayfa kısa gelebilir,
imleç yine doğrudur.

### 7.2 Envanter özeti: `GET /journal/summary`

Bearer gerekir. Yanıt **200** `JournalSummaryOut`:

```json
{
  "totals": {"observations": 12, "unique_species": 9, "first_sightings": 9, "endemic_species": 2},
  "categories": [
    {
      "category_code": "flower", "name_tr": "Çiçek", "name_en": "Flower",
      "observations": 5, "unique_species": 4,
      "species": [{"species": {"id": "...", "scientific_name": "Anemone coronaria", "...": "..."}, "observations": 2, "first_observed_at": "2026-04-12T06:30:00Z"}]
    }
  ]
}
```

Kategoriler `taxon_categories.sort_order` sırasıyladır; artık etkin olmayan
kategoriler sonda koda göre gelir ve `name_tr`, `name_en` alanları `null`
olur. Bir kategorinin türleri ilk gözlem zamanına göre (en eski önce)
listelenir, kategori başına en fazla 500 tür. Endemik sayısı türün
ansiklopedi kaydından okunur.

### 7.3 Başka bir kullanıcının ajandası

`GET /users/{user_id}/journal` (parametreler 7.1 ile aynı) ve
`GET /users/{user_id}/journal/summary`; kimlik doğrulama isteğe bağlıdır.

- Ajanda yalnızca çağıran kullanıcının profilini görebiliyorsa
  (`can_view_profile`: hesap etkin, iki yönden birinde engelleme yok,
  profil `public` ya da çağıran kabul edilmiş takipçi) ve kullanıcı
  `user_settings.show_journal_publicly` ayarını açık tutuyorsa görünür. Aksi
  halde (bilinmeyen kullanıcı dahil) 404 `user_not_found`.
- Görünen kayıtlar: `public`; çağıran kabul edilmiş takipçiyse ayrıca
  `followers`. `private` kayıtlar hiçbir zaman. Süzme SQL'de, keyset
  sayfalamadan önce yapılır; ayrıca gözlemin güncel içerik görünürlüğü de
  denetlenir (fail-closed).
- Sahibi dışındaki çağıranlar için `is_first_of_species` ve özetin
  `first_sightings` değeri her türün **görünen** en erken kaydını gösterir;
  gizli kalan daha erken bir gözlemin varlığı ele verilmez (bu çağıranlarda
  `first_sightings` = `unique_species`). Sahibi kendi ajandasını bu adresten
  çağırırsa her şeyi görür.

Hatalar: 401 (geçersiz başlık), 404 `user_not_found`, 422 `invalid_cursor`,
422 `request_validation_failed`.

## 8. Bildirimler: `/notifications`

Bütün uç noktalar Bearer ister ve yalnızca çağıranın kendi satırlarına
dokunur. Bildirimleri `notifications` olay tüketicisi üretir
([bölüm 8.5](#85-bildirim-türleri)).

**`NotificationOut`:** `id`, `kind`, `payload` (istemci şablonunun
değişkenleri: içerik kimlikleri ve kodları), `actor` (bildirimi doğuran
kullanıcının herkese açık nesnesi; aktörsüz türlerde, etkin olmayan,
anonimleştirilmiş veya engelle ilişkili aktörde `null`), `refs`, `created_at`,
`read_at` (okunmamışsa `null`).

**`refs`** (`NotificationRefsOut`): payload'daki kimliklerin okuma anında
çözülmüş gösterimleri; her üye sayfa başına tek toplu sorguyla doldurulur ve
hedef artık yoksa veya alıcıya görünmüyorsa `null` olur. Payload'lar ad
taşımaz, istemcinin ek sorgu yapması gerekmez:

| Üye | Kaynak | Biçim |
| --- | --- | --- |
| `species` | `species_id` | `ObservationSpeciesOut` |
| `badge` | `badge_id` | `BadgeBriefOut {id, code, name_tr, name_en, tier, icon_url, is_active}` |
| `contest` | `contest_id` | `ContestRefOut {slug, title}` |
| `announcement` | `announcement_id` | `AnnouncementRefOut {id, title}` (yalnızca yayında olan duyuru) |

Engellenen kullanıcıların aktör olduğu bildirimler listede ve okunmamış
sayısında gizlenir.

### 8.1 Liste: `GET /notifications`

Parametreler: `unread_only` (varsayılan `false`), `limit`, `cursor` (kapsam
`"notifications"`). Yanıt **200** `CursorPage[NotificationOut]`, yeniden
eskiye (`created_at`, `id`).

### 8.2 Okunmamış sayısı: `GET /notifications/unread-count`

Yanıt **200** `{"count": n}` (`ix_notifications_unread` kısmi indeksiyle).

### 8.3 Okundu işareti: `POST /notifications/{notification_id}/read`

Yanıt **204**. İdempotenttir: okunmuş bir bildirim ilk `read_at` değerini
korur. Başka bir kullanıcının bildirimi, bilinmeyen kimlikle aynı biçimde 404
`notification_not_found` döner.

### 8.4 Hepsini okundu yap: `POST /notifications/read-all`

Yanıt **204**; çağıranın bütün okunmamış bildirimleri okunmuş olur.

### 8.5 Bildirim türleri

| Olay | `kind` | `payload` | Alıcı |
| --- | --- | --- | --- |
| `observation.verified` | `observation_verified` | `{observation_id, species_id}` | Gözlemin sahibi |
| `observation.rejected` | `observation_rejected` | `{observation_id, rejection_reason}` | Gözlemin sahibi |
| `observation.review_requested` | `observation_in_review` | `{observation_id}` | Gözlemin sahibi |
| `observation.verification_revoked` | `observation_rejected` | `{observation_id, rejection_reason: "duplicate", revoked: true}` | Kopyanın sahibi |
| `badge.awarded` | `badge_awarded` | `{user_badge_id, badge_id, badge_code, contest_id}` | Rozeti alan |
| `contest.finalized` | `contest_result` | `{contest_id, slug, rank, score, is_winner}` (alıcının kendi sonucu) | Yarışmanın her katılımcısı |
| `follow.created` (`accepted`) | `new_follower` | `{}`; aktör takipçi | Takip edilen |
| `follow.created` (`pending`) | `follow_request` | `{}`; aktör isteyen | Takip edilen |
| `follow.accepted` | `follow_accepted` | `{}`; aktör takip edilen | Takipçi |
| `post.liked` | `post_liked` | `{post_id}`; aktör beğenen | Gönderinin yazarı |
| `comment.published` | `post_commented` | `{post_id, comment_id}`; aktör yorumcu | Gönderinin yazarı (aynı zamanda üst yorumun yazarı değilse) |
| `comment.published` (yanıt) | `comment_replied` | `{post_id, comment_id, parent_id}`; aktör yorumcu | Üst yorumun yazarı |
| `message.sent` | `message_received` | `{conversation_id}`; aktör gönderen | Alıcı (okunmamış patlama başına bir kez) |
| `support.ticket_answered` | `support_ticket_answered` | `{ticket_id, status}` | Talebin sahibi |
| `announcement.published` | `announcement` | `{announcement_id}` | Bütün etkin kullanıcılar (yalnızca `notify=true` ile yayımlanınca) |

- Payload'lar koordinat, hücre, ad, başka kullanıcının kimliği, başka bir
  gözlemin kimliği (`original_observation_id` gönderilmez) veya serbest metin
  taşımaz; bilinen kodlar dışındaki bir ret nedeni `"other"` olarak yazılır.
- Etkin olmayan alıcılar ve türü uygulama içi kanal için kapatmış alıcılar
  (`user_settings.notification_preferences`, ör.
  `{"badge_awarded": false}` veya `{"badge_awarded": {"in_app": false}}`)
  atlanır.
- Satırlar `ON CONFLICT (user_id, dedupe_key) DO NOTHING` ile eklenir; aynı
  olayın tekrar teslimi ikinci bildirim üretmez. Anahtar çoğu türde
  `"<event_id>:<kind>"`'dir; aktör anahtarlı türlerde (`new_follower`,
  `follow_request`, `follow_accepted`: `"<kind>:<aktör>"`; `post_liked`:
  `"post_liked:<post_id>:<beğenen>"`) beğen/geri al/beğen veya
  takip et/bırak/takip et döngüsü tek bildirim üretir; duyuruda
  `"announcement:<duyuru kimliği>"` (yeniden yayınlama iki kez bildirmez).
- Sosyal bildirimler atlanır: alıcı aktörün kendisiyse, aktör etkin değilse,
  ikisi engelle ilişkiliyse veya içerik işleme anında artık yoksa (gönderi
  silinmiş veya yayımlanmamış, yorum alıcıya görünmüyor, sohbet okunmuş veya
  sessizde). Sohbet okununca o sohbetin mesaj bildirimleri aynı işlemde
  okunmuş olur.
- Duyuru bildirimleri etkin kullanıcılara `CIRCUIF_NOTIFICATIONS__BROADCAST_BATCH_SIZE`
  (1000) kişilik partilerle, her kullanıcının `announcement` tercihine uyarak
  eklenir; duyuru teslimden önce geri çekildiyse hiç bildirim oluşmaz.
- Okunmuş bildirimler `created_at` değerinden
  `CIRCUIF_NOTIFICATIONS__RETENTION_DAYS` (180) gün sonra her gece silinir
  (`circuif.maintenance.notifications_purge`); okunmamış bildirimler
  silinmez.

Bütün `NotificationKind` değerleri bir tüketici tarafından üretilir. Tür başına
uygulama içi tercih `GET`/`PATCH /settings/notifications` ile yönetilir
([bölüm 19.3](#193-bildirim-tercihleri)).

## 9. Harita: `/map`

Dört uç nokta da herkese açıktır (anonim çağıran kabul edilir) ve `map-read`
hız sınırına tabidir (60 sn'de 240; [bölüm 1.5](#15-hız-sınırları)). Bütün
`species` nesneleri `is_location_sensitive` alanını taşır. Konum
kuralları tek bir bileşende, `SensitiveLocationGuard` içinde uygulanır
([architecture.md, bölüm 5.10](architecture.md#510-harita-ve-ısı-haritası)):

- Konumu hassas türler (endemik, koruma altında, IUCN VU/EN/CR) hiçbir zaman
  nokta, küme veya "yakındaki son gözlem" kartı olarak görünmez; türün güncel
  hassasiyeti de denetlenir. Bu türler yalnızca ısı haritasında hücre
  sayısı olarak yer alır.
- Isı haritası `CIRCUIF_GEO__HEATMAP_H3_RESOLUTIONS` (4, 5, 6) dışındaki ve
  hassas çözünürlükten (6) ince hiçbir çözünürlükte sunulmaz.
- Sayılan gözlemler: doğrulanmış, silinmemiş, içerik görünürlüğü `public`,
  türü bilinen ve (noktalar için) konumu `hidden` olmayan gözlemler.
  Takipçilere özel ve özel gözlemler haritaya hiç girmez.

Ortak parametreler: `bbox` ([bölüm 1.7](#17-gizlilik-kuralları)), `category`
(`^[a-z0-9_]{1,32}$`), `species_id`, `near` (çözünürlük 5-7 H3 hücresi).
Fotoğraf URL'leri yalnızca public bucket'tandır.

### 9.1 Isı haritası: `GET /map/heatmap`

| Parametre | Kural |
| --- | --- |
| `bbox` | Zorunlu |
| `zoom` | 0-22; çözünürlüğe çevrilir: zoom ≤ 6 → 4, 7-8 → 5, ≥ 9 → 6, sonra sunulan çözünürlüklere sıkıştırılır |
| `resolution` | Sunulan çözünürlüklerden biri; değilse (negatif ve 15'ten büyük değerler dahil) 422 `invalid_resolution`. `zoom` ile birlikte verilirse `resolution` geçerlidir |
| `category`, `species_id` | İsteğe bağlı filtreler |
| `month` | 1-12: gözlemin `observed_at` değerinin UTC ayı (ısı haritası defterinin anahtarı); verilmezse bütün aylar toplanır |
| `sensitivity` | `all` (varsayılan), `sensitive` (yalnızca konumu hassas türlerin hücreleri) veya `non_sensitive`. Karo önbelleği anahtarının parçasıdır; çözünürlüğü değiştirmez, hassas hücreler hiçbir süzgeçte çözünürlük 6'dan ince sunulmaz |

`zoom` ve `resolution` ikisi de yoksa 422 `zoom_or_resolution_required`.
Çözünürlük bir üst sınırdır: görünümdeki tahmini hücre sayısı
`1,2 × CIRCUIF_MAP__MAX_CELLS_PER_QUERY` (4000) değerini aşıyorsa çözünürlük
kabalaştırılır; en kaba sunulan çözünürlükte de çok fazlaysa 422
`bbox_too_large` (hücreler sayılmadan, milisaniyeler içinde).

Yanıt **200** `HeatmapOut`:

```json
{"resolution": 5, "cells": [{"h3": "853f646ffffffff", "count": 3, "center": {"latitude": 38.52195, "longitude": 27.45067}}], "max_count": 3}
```

`resolution` kullanılan çözünürlüktür; gözlemi olmayan hücreler listelenmez.
Hücreler merkezi görünümün içinde kalan hücrelerle köşelerin ve merkezin
altındaki hücrelerdir. Sayılar karo başına (iki çözünürlük üstteki ata
hücre) `CIRCUIF_MAP__HEATMAP_CACHE_SECONDS` (120 sn) önbelleklenir.

Hatalar: 422 `invalid_bbox`, `invalid_resolution`,
`zoom_or_resolution_required`, `bbox_too_large`, `request_validation_failed`;
429 `rate_limited`.

### 9.2 Noktalar ve kümeler: `GET /map/observations`

Parametreler: `bbox` (zorunlu), `zoom` (zorunlu, 0-22), `category`,
`species_id`. Yanıt `mode` alanına göre ayrışır:

- `zoom ≥ CIRCUIF_MAP__CLUSTER_MAX_ZOOM` (13) ise ya da görünümde en fazla
  `CIRCUIF_MAP__POINTS_MAX` (500) nokta varsa **noktalar**:
  `{"mode": "points", "points": [MapPointOut]}`. `MapPointOut`:
  `observation_id`, `species`, `latitude`, `longitude` (herkese açık nokta:
  kesin nokta veya genelleştirilmiş hücre merkezi), `location_visibility`
  (`exact` veya `generalized`), `cell` (genelleştirilmiş noktada merkezi
  olduğu H3 hücresi, kesin noktada `null`), `observed_at`, `media`
  (`{thumb_url, display_url}`, public bucket'ta değilse `null`). Sıra:
  `observed_at`, `observation_id` azalan; en fazla `points_max` nokta.
- Aksi halde **kümeler**: `{"mode": "clusters", "clusters": [{h3, count,
  center}]}`; en fazla `CIRCUIF_MAP__POINTS_SCAN_MAX` (5000) nokta
  çözünürlük `clamp(zoom − 3, 2, 9)` hücrelerinde sayılır.

Noktalar slippy-map karoları başına `CIRCUIF_MAP__POINTS_CACHE_SECONDS`
(60 sn) önbelleklenir (16'dan fazla karo gerekirse daha kaba karolarla).
Önbellekten okunan her satır her istekte PostgreSQL'e karşı yeniden
denetlenir: bu arada silinen, doğrulaması geri alınan veya herkese açık
olmaktan çıkan gözlem hemen kaybolur.

Hatalar: 422 `invalid_bbox`, `request_validation_failed`; 429.

### 9.3 Burada keşfedilebilir: `GET /map/discoverable`

Parametreler: `near` (zorunlu), `month` (1-12; sıralanacak mevsim, varsayılan
Europe/Istanbul saatine göre içinde bulunulan ay), `limit` (1-100, varsayılan
20).

Yanıt **200** `{"month": 4, "items": [{"species": {...}, "score": 4.0,
"nearby_observations": 3, "in_habitat": true}]}`:

- `nearby_observations`: `near` hücresinin çözünürlük 5 atasının
  `CIRCUIF_MAP__DISCOVERABLE_RING` (1) halkasındaki hücrelerde, `month ±
  CIRCUIF_MAP__DISCOVERABLE_MONTH_WINDOW` (1) aylarında ısı haritası sayısı.
- `in_habitat`: türün yayılış alanı atanın merkezini kapsıyor ve `month`
  türün aktif aylarındaysa `true`. Konumu hassas türlerde her zaman `null`:
  yayılış alanları hiç kullanılmaz, bu türler yalnızca toplanmış sayılarıyla
  görünür.
- `score = nearby_observations + (in_habitat ? max(1, M) : 0)`; `M` adaylar
  arasındaki en büyük yakın sayıdır. Eşitlikte nadirlik (azalan), sonra
  bilimsel ad. Pasif (emekli) türler listelenmez.

Hatalar: 422 `invalid_cell`, `request_validation_failed`; 429.

### 9.4 Yakındaki son gözlemler: `GET /map/recent`

Parametreler: `near` (zorunlu), `limit` (1-100, varsayılan 20). `near`
hücresinin merkezine `CIRCUIF_MAP__RECENT_RADIUS_KM` (25 km) uzaklıkta, son
`CIRCUIF_MAP__RECENT_DAYS` (30) günde doğrulanmış, herkese açık ve türü hassas
olmayan gözlemler, yeniden eskiye.

Yanıt **200** `{"items": [RecentObservationOut]}`: `observation_id`, `user`
(herkese açık kullanıcı nesnesi; sahip etkin değilse, engelleme varsa veya
profili çağırana kapalıysa `null`), `species`, `category_code`,
`observed_at`, `verified_at`, `location` (herkese açık konum gösterimi),
`media`.

Kartlar `(near, limit)` başına `points_cache_seconds` önbelleklenir; anahtar
hücrenin kendisini değil, JWT anahtarından türetilmiş bir HMAC özetini taşır
(Redis dökümü hangi yerin sorulduğunu ele vermez). Kullanıcı nesnesi,
engellemeler, tür hassasiyeti ve gözlemin güncel durumu önbellekten sonra her
istekte uygulanır.

Hatalar: 422 `invalid_cell`, `request_validation_failed`; 429.

## 10. Akış: `/feed`

İki uç nokta da `feed-read` hız sınırına tabidir (60 sn'de 120). Sıralama
`FeedScorer` ile yapılır, adaylar Redis zaman çizelgelerinden okunur
([architecture.md, bölüm 5.9](architecture.md#59-akış-feedscorer-ve-hibrit-fan-out)).
Akış öğeleri üç tür gönderidir: `feed` tüketicisinin doğrulanmış `public` veya
`followers` gözlemler için oluşturduğu `observation` paylaşımları ve
kullanıcıların `POST /posts` ile oluşturduğu `photo` ve `note` gönderileri
([bölüm 14](#14-gönderiler-yorumlar-ve-kaydedilenler)). Beklemedeki,
kaldırılmış, silinmiş veya etkin görünürlüğü `private` olan gönderiler akışta
yer almaz; geri yüklenen veya yeniden açılan gönderi geri gelir.

Parametreler (iki uç nokta için ortak):

| Parametre | Kural |
| --- | --- |
| `limit` | 1-100; varsayılan `CIRCUIF_FEED__PAGE_SIZE_DEFAULT` (20). `CIRCUIF_FEED__PAGE_SIZE_MAX` (50) üstündeki değerler ona indirilir, 100 üstü 422 |
| `cursor` | Önceki sayfanın `next_cursor` değeri (1-1024 karakter) |
| `near` | İsteğe bağlı, çözünürlük 5-7 H3 hücresi; yalnızca yakınlık sinyali (`geo_proximity`) için kullanılır, saklanmaz ve loglanmaz. Geçersizse 422 `invalid_cell` |

### 10.1 Ana akış: `GET /feed`

Bearer gerekir. Adaylar: çağıranın ana zaman çizelgesi (kabul edilmiş
takiplerinin ve kendi gönderileri), takip ettiği ünlü yazarların en yeni
gönderileri (okuma anında çekilir) ve aday kümesi
`CIRCUIF_FEED__EXPLORE_FILL_MIN` (100) değerinden küçükse keşfet
gönderileri. Yanıt **200** `CursorPage[FeedItemOut]`.

### 10.2 Keşfet: `GET /feed/explore`

Kimlik doğrulama isteğe bağlıdır. Herkese açık, akışa uygun gönderilerin
sıralaması. Anonim çağıranlar `near` hücresinin çözünürlük 4 atası başına tek
bir sıralamayı `CIRCUIF_FEED__EXPLORE_SNAPSHOT_TTL_SECONDS` (30 sn) boyunca
paylaşır (o atanın merkezine göre sıralanır); kimliği doğrulanmış bir
çağıranın `near` değeri yalnızca kendi sıralamasında kullanılır.

### 10.3 Sayfalama ve anlık görüntü

- İlk sayfa adayları sıralar ve sıralamayı bir **anlık görüntü** olarak
  `CIRCUIF_FEED__SNAPSHOT_TTL_SECONDS` (900 sn) saklar; sonraki sayfalar bu
  sıralamada ilerler. İmleç `[snapshot_id, offset]` taşıyan, kapsamı
  `feed.home` veya `feed.explore` olan imzalı bir imleçtir.
- Süresi dolmuş anlık görüntünün imleci 410 `feed_expired` döner: istemci ilk
  sayfayı yeniden ister. Başka bir çağırana veya diğer uç noktaya ait imleç
  422 `invalid_cursor` döner.
- Kimliği doğrulanmış ve `near` göndermeyen bir ilk sayfa, girdileri
  (takipler, engellemeler, kaynak zaman çizelgelerinin durumu, puanlayıcı ve
  aday ayarları) değişmediyse çağıranın önceki sıralamasını
  `CIRCUIF_FEED__SNAPSHOT_REUSE_SECONDS` (30 sn) boyunca yeniden kullanır.
  Boş bir zaman çizelgesinden (ör. takip edilenlerin son 30 günde gönderisi
  yoksa) okunan sıralama yeniden kullanılmaz; ilk yeni gönderi hemen görünür.
- Her sayfa (yeniden kullanılan dahil) döndürülmeden önce PostgreSQL'e karşı
  denetlenir: silinmiş, yayımlanmamış (`held`, `removed`), etkin görünürlüğü
  özel veya gözlemi silinmiş, doğrulanmamış ya da özel olan gönderiler atılır;
  çağıranın göremeyeceği takipçilere özel içerik, etkin olmayan veya engelli
  yazarlar ya da profili görülemeyen yazarlar bu çağıran için atlanır.
  Takipten çıkılan veya engellenen yazarın gönderileri okuyucunun ana zaman
  çizelgesinden okuma sırasında temizlenir. Atlanan öğelerin
  yerine anlık görüntüden yenileri alınır; neredeyse her şey atlanırsa sayfa
  kısa gelebilir (imleç yine doğrudur).

### 10.4 `FeedItemOut`

`FeedItemOut`, `PostCardOut`'un alt sınıfıdır ([bölüm 14.7](#147-yanıt-şemaları));
JSON biçimi aynıdır:

| Alan | Açıklama |
| --- | --- |
| `post` | `{id, kind, created_at, edited_at, visibility, body, like_count, comment_count, bookmark_count, liked_by_me, bookmarked_by_me, status, moderation_reason}`; sayaçlar PostgreSQL'deki güncel değerlerdir; `status` ve `moderation_reason` yalnızca yazara doludur |
| `author` | Herkese açık kullanıcı nesnesi. Şema `null` kabul eder; etkin olmayan, anonimleştirilmiş veya çağıranla arasında engelleme olan yazarların gönderileri sayfa denetiminde zaten atlanır |
| `observation` | Paylaşılan doğrulanmış gözlem `{id, species, category_code, observed_at, verified_at, media, location}` veya `null` (fotoğraf ve not gönderileri). `location` herkese açık konum gösterimidir; `media` herkese açık URL ya da takipçilere özel içerikte kısa ömürlü presigned URL |
| `media` | Fotoğraf gönderisinin fotoğrafları (`PostMediaOut`, presigned URL ve `expires_at`); diğer türlerde boş liste |

Bir sayfanın hidrasyonu sabit sayıda sorguyla yapılır (sayfa boyutundan
bağımsız; fotoğraf gönderileri yalnızca fotoğraf sorgularını ekler).

Hatalar: 401 (`GET /feed` başlıksız veya iki uç noktada geçersiz başlık), 410
`feed_expired`, 422 `invalid_cursor`, `invalid_cell`,
`request_validation_failed`; 429 `rate_limited`.

## 11. Rozetler: `/badges`

Rozetler veri olarak tanımlanır: her `badges` satırı bir kural türü
(`rule_type`) ve parametreleri (`rule_params`) taşır; kural motoru ve
varsayılan katalog [architecture.md, bölüm 5.13](architecture.md#513-rozet-kural-motoru)'tedir.

### 11.1 Katalog: `GET /badges`

Kimlik doğrulama istemez. Yanıt **200** `{"items": [BadgeOut]}`: etkin
rozetler `sort_order`, sonra `code` sırasıyla. `BadgeOut`: `id`, `code`,
`name_tr`, `name_en`, `description_tr`, `description_en`, `tier` (`bronze`,
`silver`, `gold`, `platinum`, `special`), `icon_url` (public bucket),
`is_repeatable`, `sort_order`, `criterion` (`{rule_type, params}`).

### 11.2 Rozetlerim: `GET /badges/mine`

Bearer gerekir. Parametreler `limit`, `cursor` (kapsam `"badges.awards"`).
Yanıt **200** `CursorPage[AwardOut]`, yeniden eskiye (`awarded_at`, `id`).

`AwardOut`: `id`, `badge` (`{id, code, name_tr, name_en, tier, icon_url,
is_active}`; `is_active = false` katalogdan kaldırılmış rozettir),
`awarded_at`, `contest` (`AwardContestOut {id, slug, title, status,
finalized_at}`; `status` yarışma durumu enum'udur; yarışmasız ödüllerde ve
taslak yarışmalarda `null`). Geri alınmış ödüller hiçbir
zaman listelenmez; sonradan pasifleştirilen rozetlerin ödülleri listelenmeye
devam eder.

### 11.3 Bir kullanıcının rozetleri: `GET /users/{user_id}/badges`

Kimlik doğrulama isteğe bağlıdır; parametreler 11.2 ile aynı. Çağıran
kullanıcının profilini göremiyorsa (bilinmeyen kullanıcı dahil) 404
`user_not_found`.

Kullanıcı `user_settings.show_in_leaderboards = false` ise sahibi dışındaki
çağıranlar yarışmada kazanılmış hiçbir ödülü görmez: `contest_id` taşıyan
ödüller (yarışma ödülü, `contest_winner`), bir yarışma sonucunun tetiklediği
kuralların ödülleri (`contest_wins_count`, yarışmayla tetiklenen eklentiler)
ve kural türü artık kayıtlı olmayan ödüller (fail-closed) atlanır. Süzme
keyset imlecinden önce SQL'de yapılır; sayfalar eksiksizdir. Sahibi
(`/badges/mine` ve kendi profili) her ödülü yarışma özetiyle görür.

Hatalar: 401 (geçersiz başlık), 404 `user_not_found`, 422 `invalid_cursor`.

## 12. Yarışmalar, duyurular ve etkinlikler

Yarışma yaşam döngüsü, puanlama ve eşitlik bozma kuralları
[architecture.md, bölüm 5.14](architecture.md#514-yarışmalar)'dadır. Kapak ve
galeri fotoğrafları yalnızca public bucket URL'sidir; kaynak gözlem
doğrulanmış, herkese açık ve silinmemiş değilse `null` olur veya listelenmez.

**`ContestOut`:** `id`, `slug`, `title`, `status` (`scheduled`, `active`,
`finished`, `archived`), `starts_at`, `ends_at`, `scoring_rule`
(`unique_species`, `verified_count`, `rarity_weighted`, `endemic_count`),
`categories` (boşsa bütün kategoriler), `region_name`, `endemic_only`,
`cover_url`, `prize_badge` (`{id, code, name_tr, name_en, tier, icon_url,
is_active}` veya `null`), `participant_count`.

**`ContestMeOut`:** `joined`, `score`, `entry_count`, `rank` (tam sıradaki
konum: önünde olan katılımcı sayısı + 1; sonuçlandırmadan sonra
`final_rank`; katılmamışsa `null`), `is_winner` (sonuçlandırmaya kadar
`false`).

### 12.1 Yarışmalar: `GET /contests`

Kimlik doğrulama istemez. Parametreler: `status` (bir durum değil, liste
sekmesidir: `active` varsayılan, `upcoming` = `scheduled`, `past` =
`finished` veya `archived`), `limit`, `cursor`. Taslaklar hiçbir zaman
listelenmez. Yanıt **200** `ContestPageOut {items: [ContestOut], next_cursor,
server_time}`: `server_time` istek başına bir kez alınan sunucu zamanıdır;
istemci geri sayımı `ends_at - server_time` artı kendi monoton saatiyle
hesaplar.

### 12.2 Yarışma ayrıntısı: `GET /contests/{slug}`

Kimlik doğrulama isteğe bağlıdır. Yanıt **200** `ContestDetailOut`:
`ContestOut` alanları ve `description`, `rules_text`, `max_entries_per_user`
(`null` = sınırsız), `server_time`, `seconds_remaining` (yaklaşan yarışmada
başlangıca, etkin yarışmada bitişe kalan saniye; diğerlerinde `null`),
`finalized_at`, `me` (kimliği doğrulanmış çağıranda `ContestMeOut`, aksi
halde `null`; önbelleklenmez). Taslak ve bilinmeyen slug: 404
`contest_not_found`.

### 12.3 Katılım: `POST /contests/{slug}/join`

Bearer gerekir. `scheduled` veya `active` bir yarışmaya katılır; idempotenttir.
Yanıt **200** `ContestMeOut`. Katılım commit edildikten sonra çağıranın
yarışma penceresindeki (`starts_at <= observed_at < ends_at`) uygun
doğrulanmış gözlemleri hemen girdi olur; sonraki doğrulamalar kendiliğinden
girer. Uygunluk: içerik görünürlüğü `public`, türü bilinen, kategorisi
yarışmanın kategorilerinden (liste boşsa her kategori), `endemic_only`
yarışmada endemik tür, bölgeli yarışmada konumu gizli olmayan ve herkese
açık konumu bölgede kalan gözlem.

Hatalar: 401; 404 `contest_not_found` (taslak dahil); 409 `contest_closed`
(yarışma `scheduled` veya `active` değil).

### 12.4 Liderlik tablosu: `GET /contests/{slug}/leaderboard`

Kimlik doğrulama isteğe bağlıdır. Parametre: `limit` (1-1000; varsayılan ve
üst sınır `CIRCUIF_CONTESTS__LEADERBOARD_MAX`, 100). Yanıt **200**
`LeaderboardOut`:

```json
{"items": [{"rank": 1, "user": {"id": "...", "username": "gozlemci", "display_name": null, "avatar_url": null}, "score": 3.0, "entry_count": 3, "is_winner": false}], "me": {"joined": true, "score": 3.0, "entry_count": 3, "rank": 1, "is_winner": false}, "finalized": false}
```

- Sıra `score` azalan, `last_scored_at` artan (puansız katılımcılar sonda),
  `user_id`; sıralar paylaşılmaz. Tablo sonuçlandırmaya kadar canlıdır.
- `{items, finalized}` slug ve `limit` başına
  `CIRCUIF_CONTESTS__LEADERBOARD_CACHE_SECONDS` (5 sn) önbelleklenir; `me` her
  istekte hesaplanır.
- `user`, etkin olmayan, liderlik tablolarından gizlenen
  (`show_in_leaderboards = false`) veya çağıranla arasında engelleme olan
  katılımcılarda `null` olur (engellemeler her istekte uygulanır; diğer iki
  durum önbellek süresi kadar gecikebilir).

Hatalar: 401 (geçersiz başlık), 404 `contest_not_found`, 422
`request_validation_failed`.

### 12.5 Girdilerim: `GET /contests/{slug}/entries/mine`

Bearer gerekir. Parametreler `limit`, `cursor` (kapsam
`"contests.entries.mine"`). Yanıt **200** `CursorPage[ContestEntryOut]`,
yeniden eskiye: `observation_id`, `status` (`counted` veya `disqualified`),
`points`, `created_at`, `observation` (`{id, species, category_code,
observed_at, verified_at, media, location}` veya gözlem artık görünmüyorsa
`null`).

### 12.6 Duyurular: `GET /announcements`, `GET /announcements/{announcement_id}`

`GET /announcements` kimlik doğrulama istemez. Yayımlanmış ve süresi dolmamış
duyurular: sabitlenmişler önce, sonra en yeni. Yanıt **200** `CursorPage[AnnouncementOut]`:
`id`, `title`, `body`, `kind` (`system`, `contest`, `event`,
`maintenance`), `is_pinned`, `published_at`, `expires_at`, `contest`
(`{id, slug, title, status}` veya `null`), `event` (`{id, slug, title}` veya
`null`). `body` düz metindir (biçimlendirme yok, satır sonları `\n`);
istemciler onu HTML veya Markdown olarak işlemez.

`GET /announcements/{announcement_id}` (isteğe bağlı token): yayımlanmış ve
süresi dolmamış tek duyuru, **200** `AnnouncementOut` (derin bağlantılar ve
duyuru bildirimleri için). Bilinmeyen, yayımlanmamış, ileri tarihli veya
süresi dolmuş duyuru 404 `announcement_not_found` döner; yayımlanmamış olan
bilinmeyenden ayırt edilemez.

### 12.7 Etkinlikler: `GET /events`, `GET /events/{slug}`

`GET /events?when=upcoming|past` kimlik doğrulama istemez: `upcoming`
(varsayılan) yayımlanmış ve bitmemiş etkinlikler (süren etkinlikler dahil),
başlangıca göre; `past` tamamlanmış veya yayımlanmış ve bitmiş etkinlikler,
en son biten önce. `EventOut`: `id`, `slug`, `title`, `kind` (`field_trip`,
`workshop`, `bioblitz`, `ceremony`, `online`, `other`), `status`,
`starts_at`, `ends_at`, `location_name`, `meeting_point`
(`{latitude, longitude}`: organizatörün herkese açık buluşma noktası, gözlem
verisi değildir; veya `null`), `cover_url`, `contest`.

`GET /events/{slug}` kimlik doğrulama isteğe bağlıdır. Yanıt **200**
`EventDetailOut`: `EventOut` alanları ve `description`, `gallery`
(`[{media: {thumb_url, display_url}, caption, position, observation_id,
observer}]`, yalnızca herkese açık fotoğraflar; fotoğraf doğrulanmış, herkese
açık ve canlı bir gözlemin fotoğrafıysa `observation_id` dolu ve `observer`
çağırana göre herkese açık kullanıcı nesnesidir, aksi halde ikisi de
`null`), `winners_summary` (bağlı yarışmanın kazananları
`{contest_id, finalized_at, winners: [{rank, score, user}]}`, `user` çağırana
göre işlenir; özet boşsa `null`). Taslak, iptal edilmiş ve bilinmeyen
etkinlik: 404 `event_not_found`.

## 13. Moderatör uç noktaları: `/admin`

Bütün uç noktalar Bearer ve ilgili izni ister: token yoksa 401, izin yoksa
403 `permission_denied`. İzinler yalnızca `moderator` rolündedir
(`python -m app.cli grant-role --role moderator`). Bu uç noktaların hız sınırı
yoktur ve her yanıtı (hata belgeleri dahil) `Cache-Control: no-store` taşır.
Şikâyet kuyruğu, içerik moderasyonu ve yasaklama
[bölüm 16](#16-şikâyetler-ve-moderasyon)'da, destek talepleri
[bölüm 20.3](#203-destek-yönetimi-adminsupporttickets)'tedir. İstek gövdeleri
`RequestSchema`'dır: bilinmeyen alan 422; güncelleme gövdelerinde yalnızca
gönderilen alanlar değişir, `null` isteğe bağlı bir alanı temizler, boş
olamayan alanlar `null` kabul etmez.

### 13.1 Rozetler (`badge:manage`)

| Uç nokta | Yanıt | Açıklama |
| --- | --- | --- |
| `GET /admin/badges` | 200 `{"items": [AdminBadgeOut]}` | Etkin veya pasif bütün rozetler |
| `POST /admin/badges` | 201 `AdminBadgeOut` | Rozet oluşturur |
| `PATCH /admin/badges/{badge_id}` | 200 `AdminBadgeOut` | `name_tr`, `name_en`, `description_tr`, `description_en`, `tier`, `icon_key`, `rule_params`, `is_active`, `sort_order` |
| `DELETE /admin/users/{user_id}/badges/{user_badge_id}` | 204 | Ödülü geri alır (idempotent) |

`POST /admin/badges` gövdesi: `code` (`^[a-z][a-z0-9_]{1,63}$`), `name_tr`,
`name_en` (en fazla 120 karakter), `description_tr`, `description_en`
(isteğe bağlı, en fazla 2000), `tier`, `icon_key` (isteğe bağlı, public
bucket nesne anahtarı), `rule_type`, `rule_params` (varsayılan `{}`),
`is_repeatable` (varsayılan `false`), `is_active` (varsayılan `true`),
`sort_order` (0-32767).

- `rule_type` kayıtlı bir kural türü olmalı ve `rule_params` o türün
  parametre modeline uymalıdır (kural türleri:
  [architecture.md, bölüm 5.13](architecture.md#513-rozet-kural-motoru)); aksi
  halde 422 `invalid_badge_rule`, `errors` alanında `"threshold:
  greater_than_equal"` gibi alan ve hata türü metinleriyle (değerler
  yansıtılmaz). Tekrarlanabilir olmayan bir `contest_winner` rozeti de 422
  `invalid_badge_rule` (`"is_repeatable: repeatable_required"`) olur.
  Saklanan `rule_params` doğrulanmış modelin yalnızca gönderilen
  anahtarlarıdır; `category_code` biçim olarak denetlenir.
- `uploads/` veya `ingested/` altındaki ya da `/` ile başlayan, boş, `.` veya
  `..` yol parçası ya da ters eğik çizgi içeren ikon anahtarı 422
  `invalid_icon_key`; ikon URL'si yalnızca public bucket'tan üretilir ve
  bucket dışına çıkamaz.
- Kullanılan kod 409 `badge_code_taken`; bilinmeyen rozet 404
  `badge_not_found`.
- Geri alma `user_badges.revoked_at` ve `revoked_by_id` alanlarını yazar,
  satırı korur: benzersizlik kısıtı ödülün yeniden verilmesini engeller.
  İkinci geri alma değişiklik yapmaz; bilinmeyen ödül 404 `award_not_found`.

`AdminBadgeOut`: `id`, `code`, `name_tr`, `name_en`, `description_tr`,
`description_en`, `tier`, `icon_key`, `icon_url`, `rule_type`,
`rule_params`, `is_repeatable`, `is_active`, `sort_order`, `created_at`,
`updated_at`.

### 13.2 Yarışmalar (`contest:manage`)

| Uç nokta | Yanıt | Açıklama |
| --- | --- | --- |
| `GET /admin/contests` | 200 `CursorPage[AdminContestOut]` | Her durumdaki yarışmalar, yeniden eskiye |
| `GET /admin/contests/{contest_id}` | 200 `AdminContestOut` | |
| `POST /admin/contests` | 201 `AdminContestOut` | Taslak oluşturur |
| `PATCH /admin/contests/{contest_id}` | 200 `AdminContestOut` | Yalnızca `draft` ve `scheduled` |
| `POST /admin/contests/{contest_id}/publish` | 200 `AdminContestOut` | `draft` → `scheduled` (idempotent) |
| `POST /admin/contests/{contest_id}/archive` | 200 `AdminContestOut` | Sonuçlandırılmış `finished` → `archived` (idempotent) |

`POST /admin/contests` gövdesi (`ContestCreateIn`):

| Alan | Kural |
| --- | --- |
| `slug` | `^[a-z0-9]+(?:-[a-z0-9]+)*$`, 3-120 karakter, benzersiz (409 `slug_taken`); kural dışı slug 422 `request_validation_failed` |
| `title` | 1-200 karakter |
| `description`, `rules_text` | İsteğe bağlı, en fazla 20 000 karakter |
| `scoring_rule` | `unique_species`, `verified_count`, `rarity_weighted`, `endemic_count` |
| `starts_at`, `ends_at` | UTC ofsetli; `ends_at > starts_at` (422 `invalid_schedule`); geçmişte bir başlangıç kabul edilir |
| `categories` | En fazla 20 kategori kodu; var olmalı (422 `unknown_category`) |
| `region_name` | İsteğe bağlı, en fazla 120 karakter |
| `region` | İsteğe bağlı GeoJSON `Polygon` veya `MultiPolygon` (WGS84): kapalı halkalar, sonlu koordinatlar, toplam en fazla `CIRCUIF_CONTESTS__REGION_MAX_VERTICES` (5000; gövde sınırına sığmalıdır, [bölüm 1.8](#18-aşırı-yük-503)) köşe, PostGIS'e göre geçerli (onarılmaz), jeodezik alanı `CIRCUIF_CONTESTS__REGION_MIN_AREA_KM2` (100) ile `CIRCUIF_CONTESTS__REGION_MAX_AREA_KM2` (200 000) km² arasında; aksi halde 422 `invalid_region` (ayrıntı kuralı adlandırır, koordinat yansıtmaz) |
| `endemic_only` | Varsayılan `false` |
| `max_entries_per_user` | İsteğe bağlı, 1-100 000 (`null` sınırsız) |
| `prize_badge_id` | İsteğe bağlı; rozet var olmalı (422 `unknown_badge`) |
| `cover_observation_id` | İsteğe bağlı; doğrulanmış, herkese açık, silinmemiş bir gözlemin fotoğrafı (422 `observation_not_eligible`) |

- `PATCH` aynı alanları (slug hariç) kabul eder. `scheduled` bir yarışmada
  kural alanları (pencere, puanlama, kategoriler, bölge, endemik bayrağı,
  girdi sınırı) mevcut veya yeni `starts_at` şimdiden en fazla 5 dk sonraya
  düştüğü andan itibaren donar: 409 `contest_locked`. Sunum alanları
  (başlık, metinler, `region_name`, ödül, kapak) değişebilir. Taslaklar
  serbestçe düzenlenir; diğer durumlar her zaman 409 `contest_locked`.
- `publish`: taslak değilse 409 `contest_not_draft`; bitişi geçmiş taslak 422
  `invalid_schedule`. Başlangıcı geçmiş yarışmayı yaşam döngüsü görevi
  etkinleştirir.
- `archive`: sonuçlandırılmamış yarışma 409 `contest_not_finalized`.
- Bilinmeyen kimlik 404 `contest_not_found`.

`AdminContestOut`: `ContestOut` alanlarının yöneticiye ait biçimi: `id`,
`slug`, `title`, `description`, `rules_text`, `status` (`draft` dahil),
`scoring_rule`, `starts_at`, `ends_at`, `categories`, `region_name`, `region`
(GeoJSON `MultiPolygon` veya `null`), `endemic_only`,
`max_entries_per_user`, `prize_badge_id`, `cover_media_id`, `cover_url`,
`finalized_at`, `participant_count`, `created_at`, `updated_at`.

### 13.3 Duyurular (`announcement:manage`)

| Uç nokta | Yanıt | Açıklama |
| --- | --- | --- |
| `GET /admin/announcements` | 200 `CursorPage[AdminAnnouncementOut]` | Yayımlanmamışlar dahil, yeniden eskiye |
| `POST /admin/announcements` | 201 `AdminAnnouncementOut` | Yayımlanmamış duyuru: `title`, `body`, `kind`, `is_pinned`, `contest_id`, `event_id`, `expires_at` |
| `PATCH /admin/announcements/{announcement_id}` | 200 `AdminAnnouncementOut` | Aynı alanlar |
| `POST /admin/announcements/{announcement_id}/publish` | 200 `AdminAnnouncementOut` | İsteğe bağlı gövde `AnnouncementPublishIn {published_at?, notify}`; `published_at` verilmezse şimdi. `notify: true` `announcement.published` olayını yazar ve her etkin kullanıcıya bir `announcement` bildirimi üretir; duyuru şu an görünür değilse (ileri tarihli veya süresi dolmuş) 422 `invalid_schedule`. Yeniden yayınlama iki kez bildirmez |
| `POST /admin/announcements/{announcement_id}/unpublish` | 200 `AdminAnnouncementOut` | `published_at` temizlenir |
| `DELETE /admin/announcements/{announcement_id}` | 204 | |

Hatalar: 404 `announcement_not_found`; 422 `unknown_contest`,
`unknown_event`, `invalid_schedule` (`expires_at` yayın zamanından önce).
`AdminAnnouncementOut`: `id`, `title`, `body`, `kind`, `is_pinned`,
`contest_id`, `event_id`, `published_at`, `expires_at`, `created_at`,
`updated_at`.

### 13.4 Etkinlikler (`event:manage`)

| Uç nokta | Yanıt | Açıklama |
| --- | --- | --- |
| `GET /admin/events` | 200 `CursorPage[AdminEventOut]` | Her durum, yeniden eskiye |
| `GET /admin/events/{event_id}` | 200 `AdminEventOut` | |
| `POST /admin/events` | 201 `AdminEventOut` | Taslak: `slug`, `title`, `description`, `kind`, `starts_at`, `ends_at`, `location_name`, `meeting_point` (`{latitude, longitude}`), `contest_id`, `cover_observation_id` |
| `PATCH /admin/events/{event_id}` | 200 `AdminEventOut` | Aynı alanlar (slug hariç) |
| `POST /admin/events/{event_id}/publish` | 200 | `draft` → `published` |
| `POST /admin/events/{event_id}/cancel` | 200 | `draft` veya `published` → `cancelled` |
| `POST /admin/events/{event_id}/complete` | 200 | `published` → `completed` |
| `POST /admin/events/{event_id}/gallery` | 200 `AdminEventOut` | `{observation_id, caption, position}`: uygun bir gözlemin fotoğrafını ekler veya başlığını ve sırasını günceller |
| `DELETE /admin/events/{event_id}/gallery/{media_id}` | 204 | Fotoğrafı çıkarır (idempotent) |

- Geçişler idempotenttir; tabloda olmayan bir geçiş 409
  `event_status_conflict`.
- Etkinlik sonuçlandırılmış bir yarışmaya bağlanınca (oluşturma veya
  `PATCH`) yarışmanın kazanan özeti etkinliğe kopyalanır; başka bir yarışmaya
  bağlanınca yeniden hesaplanır, bağ kaldırılınca `{}` olur. Özet ad
  içermez: yalnızca sıra, puan ve kullanıcı kimliği; adlar okuma anında
  çağırana göre işlenir.
- Hatalar: 404 `event_not_found`; 409 `slug_taken`; 422 `invalid_schedule`
  (`ends_at < starts_at`), `unknown_contest`, `observation_not_eligible`
  (kapak veya galeri fotoğrafı doğrulanmış, herkese açık, silinmemiş bir
  gözlemin fotoğrafı değil).

`AdminEventOut`: `EventOut` alanlarının yönetici biçimi ve `description`,
`contest_id`, `cover_media_id`, `winners_summary` (saklanan özet), `gallery`
(`[{media_id, caption, position, media}]`), `created_at`, `updated_at`.

## 14. Gönderiler, yorumlar ve kaydedilenler

Uç noktalar `social` modülündedir (`app/modules/social/api_posts.py`,
`api_comments.py`). Ortak kurallar:

- **Görünürlük.** Bir gönderi şu durumda görünür: silinmemiştir ve ya
  çağıran yazardır (her durumda) ya da hepsi birden: durum `published`; yazar
  etkin, iki yönde de engelleme yok ve profili çağırana açık (`public` profil
  veya kabul edilmiş takip); **etkin görünürlük** (gönderinin ve gözlem
  paylaşımında gözlemin görünürlüğünden daha kısıtlayıcı olanı) `public` ya da
  `followers` iken çağıran yazarın kabul edilmiş takipçisi; gözlem
  paylaşımında gözlem canlı ve doğrulanmış. Etkileşim (beğeni, yorum,
  kaydetme, şikâyet) ayrıca `published` durumunu ister, yazar için de.
  Görünmeyen her şey 404 `post_not_found` döner, hiçbir zaman 403 değil.
- **Hız sınırları.** Yazmalar kullanıcı başına, veritabanı işinden önce
  denetlenir ([bölüm 1.5](#15-hız-sınırları)): `social-post`, `social-edit`,
  `social-comment`, `social-reaction`. Herkese açık okumalar (`GET
  /posts/{post_id}`, `GET /users/{user_id}/posts`, yorum listeleri) ortak
  `public-read` sınırına tabidir; `/me` listeleri sınırsızdır.
- **Metin.** Gövdeler `normalize_user_text` ile normalleştirilir (NFC,
  satır sonları LF, U+2028/U+2029 satır sonu sayılır, ikiden fazla boş satır
  ikiye iner); kontrol, yön değiştirme ve görünmez biçim karakterleri
  (U+2060..U+2064, U+FEFF, U+FFF9..U+FFFB) 422 `request_validation_failed`
  verir. Ardından içerik moderasyonundan geçer
  ([bölüm 16.4](#164-yerleşik-içerik-kuralları-ve-content_rejected)).
- **Sayfalama.** `limit` 1-100, varsayılan `CIRCUIF_SOCIAL__PAGE_SIZE_DEFAULT`
  (20), en fazla `CIRCUIF_SOCIAL__PAGE_SIZE_MAX` (50); `cursor` imzalı keyset
  imlecidir. Görünmeyen öğeler elendiğinde sayfa en fazla
  `CIRCUIF_SOCIAL__LIST_MAX_ROUNDS` (4) ek okumayla doldurulur; sayfa kısa
  gelebilir, `next_cursor` yine doğrudur.
- `/me` altındaki her yanıt (hata belgeleri dahil) `Cache-Control: no-store`
  taşır.

### 14.1 Gönderi oluşturma: `POST /posts`

Bearer, `social-post`. Gövde `PostCreate`:

| Alan | Kural |
| --- | --- |
| `kind` | `photo` (1-4 fotoğraf, isteğe bağlı açıklama) veya `note` (yalnızca metin). Gözlem paylaşımları (`observation`) bu uç noktayla oluşturulmaz; doğrulanan gözlem için akış tüketicisi oluşturur |
| `body` | En fazla 5000 karakter (`CIRCUIF_SOCIAL__POST_BODY_MAX_CHARS` daha da kısaltabilir); notta zorunlu, fotoğraf gönderisinde açıklama |
| `visibility` | `public` (varsayılan) veya `followers`; başka değer 422 `request_validation_failed` |
| `media_ids` | Fotoğraf gönderisinde 1-4 farklı yükleme kimliği (`purpose = post`), sırası fotoğraf sırasıdır; yinelenen kimlik veya 4'ten fazlası 422 `request_validation_failed`; notta boş olmalı |

Türe bağlı kurallar (fotoğrafsız fotoğraf gönderisi, fotoğraflı veya metinsiz
not, `CIRCUIF_SOCIAL__MAX_POST_PHOTOS` üstü fotoğraf) 422 `invalid_post`
döner.

Fotoğraf gönderisinin akışı:

1. **Yeniden kullanım denetimi** (salt okuma, hiçbir şey atılmaz): kimliklerin
   hepsi çağıranın silinmemiş aynı gönderisine aynı sırayla aitse yanıt **200**
   ve o gönderidir (idempotent yeniden gönderim). Başka bir kullanıcının
   gönderisindeki fotoğraf 404 `media_not_found`, kullanılmış bir fotoğraf
   409 `media_already_used`.
2. Her fotoğraf onaylanır ([bölüm 4.2](#42-yükleme-onayı-ve-fotoğrafın-işlenmesi))
   ve EXIF ile gömme saklanmadan, özel bucket'a işlenir. Çözülemeyen görüntü
   422 `invalid_image`.
3. Açıklama ve fotoğraflar moderasyondan geçer: `REJECT` 422 `content_rejected`
   (isteğin fotoğrafları atılır); `REVIEW` veya erişilemeyen kural gönderiyi
   `held` olarak saklar ve bir sistem şikâyeti açar.
4. Tek işlem: gönderi, fotoğrafları, bağlama işareti, yazarın `post_count`
   sayacı ve `post.state_changed` olayı. Eşzamanlı aynı gönderim yarışı
   kaybedince 1. adımın sonucuyla (200, 404 veya 409) yanıtlanır.
5. Commit'ten sonra orijinaller silinir; yalnızca EXIF'siz türevler kalır.

Yanıt **201** `PostCardOut` (200: idempotent yeniden gönderim). Not
gönderisinde 2-3. adımlar yalnızca metin moderasyonudur. Fotoğraf ve not
gönderileri konum taşımaz.

Hatalar: 401; 404 `media_not_found`; 409 `media_already_used`, `upload_changed`;
422 `invalid_post`, `invalid_image`, `content_rejected`, `upload_missing`,
`upload_invalid`, `request_validation_failed`; 429 `rate_limited`.

### 14.2 Gönderi okuma, düzenleme ve silme

- **`GET /posts/{post_id}`** (isteğe bağlı token): görünür gönderi, **200**
  `PostCardOut`; aksi halde 404 `post_not_found`.
- **`PATCH /posts/{post_id}`** (yazar, `social-edit`): gövde `PostUpdate
  {body?, visibility?}`, en az bir alan (aksi halde 422 `empty_update`);
  `body: null` açıklamayı siler. Değişen gövde moderasyondan geçer; yayımlanmış
  bir gönderide `REVIEW` veya erişilemeyen kural gönderiyi `held` yapar,
  `REJECT` 422 `content_rejected`. `edited_at` yalnızca gövde değişince
  yazılır. Görünürlük yalnızca fotoğraf ve not gönderisinde değişir
  (gözlem paylaşımında 422 `visibility_not_editable`); kaldırılmış gönderi 409
  `post_removed`; başkasının veya bilinmeyen gönderi 404 `post_not_found`.
  **200** `PostCardOut`.
- **`DELETE /posts/{post_id}`** (yazar, `social-edit`): **204**, idempotent.
  İçerik hemen silinir; gönderinin açık bir şikâyeti varsa içerik herkesten
  gizli olarak son şikâyet çözülene kadar kalır. Başkasının gönderisi 404.

Durum geçişleri:

| Önce | Tetik | Sonra | `post_count` | `post.state_changed.change` |
| --- | --- | --- | --- | --- |
| yeni | oluşturma, moderasyon `ALLOW` | `published` | +1 | `published` |
| yeni | oluşturma, `REVIEW` veya moderasyon erişilemez | `held` + sistem şikâyeti | 0 | yok |
| `published` | gövde düzenlemesi, `REVIEW` veya erişilemez | `held` + sistem şikâyeti | -1 | `held` |
| `published` | görünürlük düzenlemesi | `published` | 0 | `visibility_changed` |
| `published` veya `held` | moderatör kaldırması | `removed` | yayımlanmışsa -1 | `removed` |
| `held` veya `removed` | moderatör geri yüklemesi | `published` | +1 | `restored` |
| canlı | yazarın silmesi | silinmiş | yayımlanmışsa -1 | `deleted` |

### 14.3 Kullanıcının gönderileri: `GET /users/{user_id}/posts`

İsteğe bağlı token. Profil çağırana açık değilse 404 `user_not_found`.
Parametreler `kind` (`observation`, `photo`, `note`; isteğe bağlı), `limit`,
`cursor` (kapsam `"social.user_posts"`). Yanıt **200**
`CursorPage[PostCardOut]`, yeniden eskiye.

### 14.4 Beğeni ve kaydetme

Bearer, `social-reaction`:

| Uç nokta | Yanıt |
| --- | --- |
| `PUT /posts/{post_id}/like` | **200** `LikeStateOut {liked, like_count}`; etkileşime açık olmayan gönderi 404 `post_not_found` |
| `DELETE /posts/{post_id}/like` | **204**, gövdesiz; bilinmeyen ve görünmeyen kimlikler dahil her zaman |
| `PUT /posts/{post_id}/bookmark` | **200** `BookmarkStateOut {bookmarked, bookmark_count}` |
| `DELETE /posts/{post_id}/bookmark` | **204**, her zaman |
| `PUT /species/{species_id}/bookmark` | **200** `SpeciesBookmarkOut {bookmarked}`; bilinmeyen veya pasif tür 404 `species_not_found` |
| `DELETE /species/{species_id}/bookmark` | **204**, her zaman |
| `GET /species/{species_id}/bookmark` | **200** `SpeciesBookmarkOut` (sınırsız okuma) |

`PUT` idempotenttir: yeni bir beğeni sayacı artırır ve `post.liked` olayını
yazar, tekrar çağrı hiçbir şey değiştirmez. `DELETE` yalnızca çağıranın kendi
satırını siler ve sayacı `GREATEST(sayaç - 1, 0)` ile azaltır. Tür
kaydetmenin sayacı ve olayı yoktur.

### 14.5 Kaydedilenler: `/me/saved`

- **`GET /me/saved?kind=all|post|species`** (Bearer; varsayılan `all`):
  **200** `CursorPage[SavedItemOut]`, yeniden eskiye (kapsam `"social.saved"`).
  Hedefi artık görünmeyen öğe (silinmiş, beklemede veya kaldırılmış gönderi;
  engelli, dondurulmuş veya silinmiş yazar; kabul edilmiş takip olmadan
  takipçilere özel gönderi; pasif tür) `available: false` ve iki nesnesi de
  `null` olan bir yer tutucudur; hedef hakkında başka bir şey göstermez.
- **`DELETE /me/saved/{bookmark_id}`** (`social-reaction`): kendi kaydını siler
  (gönderi sayacı azalır), **204**; başkasının kimliği 404 `bookmark_not_found`.

### 14.6 Yorumlar

Yorumlar iki seviyelidir: üst düzey yorum veya aynı gönderinin bir üst düzey
yorumuna yanıt; yanıta yanıt 422 `invalid_parent` (istemci üst düzey kimliği
gönderir). Yorumlar düzenlenemez. Bir yorum şu durumda görünür: gönderisi
görünür; yorum silinmemiş; `published` veya çağıranın kendisi yazmış; üstü
(varsa) aynı kurala göre görünür; çağıran yazardır ya da yazar etkin ve
çağıran onu engellememiş. Profil gizliliği yorumları gizlemez: gizli bir
profilin görünür gönderideki yorumu yazar nesnesiyle görünür. `comment_count`
canlı, yayımlanmış ve üstü canlı ve yayımlanmış yorumları sayar.

- **`GET /posts/{post_id}/comments`** (isteğe bağlı token): görünür gönderinin
  üst düzey yorumları, eskiden yeniye (kapsam `"social.comments"`); gönderi
  görünmüyorsa 404 `post_not_found`. **200** `CursorPage[CommentOut]`.
- **`GET /comments/{comment_id}/replies`** (isteğe bağlı token): görünür bir
  üst düzey yorumun yanıtları, eskiden yeniye (kapsam `"social.replies"`);
  aksi halde 404 `comment_not_found`.
- **`POST /posts/{post_id}/comments`** (Bearer, `social-comment`): gövde
  `CommentCreate {body (1-2000), parent_id?}`. Gönderi etkileşime açık
  olmalıdır (404 `post_not_found`); görünmeyen üst yorum 404
  `comment_not_found`. Metin moderasyonu (`comment` yüzeyi): `REJECT` 422
  `content_rejected`; `REVIEW` veya erişilemeyen kural yorumu `held` saklar
  (yalnızca yazarına görünür) ve sistem şikâyeti açar. Yayımlanan yorum
  sayacı artırır ve `comment.published` olayını yazar. **201** `CommentOut`.
- **`DELETE /comments/{comment_id}`** (yorumun veya gönderinin yazarı,
  `social-edit`): **204**, idempotent; başka biri 404 `comment_not_found`.
  Üst düzey bir yorum silinince yanıtları kalır ama görünmez olur; sayaç
  yorum ve görünür yanıtları kadar azalır. İçerik, açık şikâyeti yoksa hemen
  silinir.

### 14.7 Yanıt şemaları

| Şema | Alanlar |
| --- | --- |
| `PostCardOut` | `post` (`PostOut`), `author` (herkese açık kullanıcı nesnesi veya `null`), `observation` (yalnızca gözlem paylaşımında: gözlemin herkese açık gösterimi, `PostObservationOut`), `media` (yalnızca fotoğraf gönderisinde, `[PostMediaOut]`) |
| `PostOut` | `id`, `kind` (`observation`, `photo`, `note`), `created_at`, `edited_at`, `visibility`, `body`, `like_count`, `comment_count`, `bookmark_count`, `liked_by_me`, `bookmarked_by_me`, `status` ve `moderation_reason` (yalnızca yazara; diğerlerine `null`) |
| `PostMediaOut` | `position`, `thumb_url`, `display_url`, `width`, `height`, `expires_at`: gönderi fotoğrafları her zaman özel bucket'tadır, URL'ler kısa ömürlü presigned GET'tir (`CIRCUIF_STORAGE__PRESIGN_TTL_SECONDS`) ve `expires_at` anına kadar geçerlidir. İstemci görüntüyü `(gönderi kimliği, position)` ile önbellekler ve süresi dolunca gönderiyi yeniden okur |
| `CommentOut` | `id`, `post_id`, `parent_id`, `author`, `body`, `created_at`, `reply_count` (yalnızca üst düzey yorumda), `status` (yalnızca çağıranın kendi yorumunda), `can_delete` |
| `SavedItemOut` | `id` (kaydın kimliği), `kind` (`post`, `species`), `saved_at`, `available`, `post` (`PostCardOut`), `species` (`SavedSpeciesOut {id, scientific_name, common_name_tr, common_name_en, category_code, is_endemic, is_protected, cover_url}`) |

## 15. Profil, takip ve engelleme

Uç noktalar `social` modülündedir (`app/modules/social/api_graph.py`). Yazmalar
`social-follow` veya `social-block` sınırına, herkese açık okumalar
`public-read` sınırına tabidir; `/me` yanıtları `Cache-Control: no-store`
taşır.

### 15.1 Profil başlığı

`GET /users/{user_id}` ve `GET /users/lookup?username=` (isteğe bağlı token;
kullanıcı adı 1-50 karakter, büyük/küçük harf duyarsız tam eşleşme) **200**
`ProfileOut` döner:

| Alan | Açıklama |
| --- | --- |
| `id`, `username`, `display_name`, `avatar_url`, `bio` | Herkese açık profil |
| `location_label` | Yalnızca `content_visible` iken dolu |
| `profile_visibility` | `public`, `followers` veya `private` |
| `follower_count`, `following_count`, `post_count` | İşlemsel sayaçlar (yalnızca kabul edilmiş takipler ve yayımlanmış, silinmemiş gönderiler) |
| `content_visible` | Çağıran profilin içeriğini (gönderiler, listeler, ajanda) görebiliyor mu |
| `is_self`, `viewer_follow_status` (`accepted`, `pending`, `null`), `follows_viewer` | Çağırana göre ilişki |

Bilinmeyen, etkin olmayan (dondurulmuş, yasaklanmış), anonimleştirilmiş
hesaplar ve iki yönden birinde engelleme 404 `user_not_found` döner. Gizli bir
profilin başlığı görünür (takip isteği gönderilebilsin diye); içeriği görünmez.
Gözlem ve tür toplamları ajanda özetindedir
([bölüm 7.2](#72-envanter-özeti-get-journalsummary)).

### 15.2 Takip ve istekler

| Uç nokta | Davranış |
| --- | --- |
| `PUT /users/{user_id}/follow` | **200** `FollowStateOut {status}`. `public` ve `followers` profiller takibi hemen kabul eder (`accepted`); `private` profilde `pending` istek oluşur. Var olan bir ilişki durumunu döndürür. Profili artık gizli olmayan birine bekleyen istek bu çağrıyla kabul edilir. Hatalar: 422 `cannot_follow_self`; 404 `user_not_found` (bilinmeyen, etkin olmayan veya engelle ilişkili) |
| `DELETE /users/{user_id}/follow` | Takipten çıkma veya isteği geri alma; **204**, idempotent (kendini hedeflemek 422 `cannot_follow_self`) |
| `GET /me/follow-requests` | Bekleyen istekler, yeniden eskiye (kapsam `"social.follow_requests"`): `CursorPage[FollowRequestOut {user, requested_at}]`; etkin olmayan veya engelle ilişkili isteyenler atlanır |
| `POST /me/follow-requests/{user_id}/accept` | **204**; bekleyen istek yoksa 404 `follow_request_not_found` |
| `POST /me/follow-requests/{user_id}/decline` | **204**; bekleyen istek yoksa 404 `follow_request_not_found` |
| `DELETE /me/followers/{user_id}` | Kabul edilmiş bir takipçiyi çıkarır; **204**, idempotent |

Kabul edilmiş yeni takip `follow.created` (`status: accepted` veya
`pending`), istek kabulü `follow.accepted` olayını yazar; takipten çıkma olay
yazmaz. Profil `private`'tan çıkınca bütün bekleyen istekler kabul edilir
([bölüm 19.1](#191-gizlilik-ve-arayüz-ayarları-settings)).

### 15.3 Takipçi ve takip edilen listeleri

`GET /users/{user_id}/followers` ve `GET /users/{user_id}/following` (isteğe
bağlı token): profil çağırana açık değilse 404 `user_not_found`. Kabul edilmiş
ilişkiler, `accepted_at` azalan (kapsam `"social.followers"`,
`"social.following"`); öğe `FollowUserOut {user, since, viewer_follow_status}`.
Etkin olmayan veya çağıranla engelle ilişkili kullanıcılar atlanır.

### 15.4 Engelleme

| Uç nokta | Davranış |
| --- | --- |
| `PUT /users/{user_id}/block` | **204**, idempotent. İki yöndeki takip ilişkileri silinir, sayaçlar düzelir. Hatalar: 422 `cannot_block_self`; 404 `user_not_found` (yalnızca bilinmeyen veya anonimleştirilmiş hesap; dondurulmuş ve yasaklanmış hesaplar engellenebilir); 409 `block_limit_reached` (`CIRCUIF_SOCIAL__MAX_BLOCKS_PER_USER`, 5000) |
| `DELETE /users/{user_id}/block` | **204**, idempotent |
| `GET /me/blocks` | Engellenenler, yeniden eskiye (kapsam `"social.blocks"`): `CursorPage[BlockedUserOut {user_id, user, blocked_at}]`. `user_id` engeli kaldırmak için her zaman vardır; `user` etkin olmayan, anonimleştirilmiş veya çağıranı da engellemiş hesapta `null` |

Engelleme iki yönde de profili, kullanıcıya bağlı listeleri, gönderileri,
yorumları, kaydedilenleri, ajandayı, rozetleri ve takipleri gizler (404 veya
atlanır); akış öğeleri okuyucu başına süzülür; aralarında bildirim oluşmaz ve
var olan bildirimlerin aktörü gizlenir; doğrudan mesajlar
[bölüm 17](#17-doğrudan-mesajlar-messages)'deki kurala uyar. Var olan beğeni ve
yorumlar kalır, okuyucu başına süzülür; şikâyet iki yönde de mümkündür.

## 16. Şikâyetler ve moderasyon

Kullanıcı şikâyetleri `app/modules/social/report_router.py`, moderatör
uç noktaları `app/modules/social/admin_router.py` içindedir. Her yanıt (hata
belgeleri dahil) `Cache-Control: no-store` taşır. Moderatör izinleri
(görev ayrılığı): `report:handle` kuyruk, çözüm, yasaklama ve yasak
kaldırmayı; `content:moderate` gönderi ve yorumların doğrudan kaldırılıp geri
yüklenmesini kapsar. İkisi de yalnızca `moderator` rolündedir; diğer roller
403 `permission_denied` alır. Kimse kendisini moderasyonla hedefleyemez.

### 16.1 Şikâyet: `POST /reports`, `GET /me/reports`

**`POST /reports`** (Bearer, `social-report`, veritabanı işinden önce): gövde
`ReportCreate`:

| Alan | Kural |
| --- | --- |
| `target_type` | `user`, `post`, `comment`, `observation` veya `message` |
| `target_id` | Hedefin kimliği |
| `reason` | `spam`, `harassment`, `inappropriate`, `misinformation`, `sensitive_location`, `copyright`, `other` |
| `details` | İsteğe bağlı, normalleştirilmiş, en fazla 2000 karakter |

Hedef kilitlenir, şikâyetçinin onu görebildiği denetlenir (engellemeler yok
sayılır: şikâyet iki yönde de mümkündür) ve şikâyet eklenir. Öncelik nedenden
gelir: `sensitive_location` 0, `harassment` 1, `inappropriate` ve `copyright`
2, diğerleri 3. Aynı hedef için açık bir şikâyet varsa o döner. Mesaj
şikâyetinde yalnızca sohbetin katılımcısı şikâyet edebilir ve moderatör
yalnızca o mesajı görür. Yanıt **202** `ReportReceiptOut {id, status,
created_at}`.

Hatalar: 404 `report_target_not_found` (yok veya şikâyetçi göremiyor); 422
`cannot_report_own_content`; 429 `rate_limited`.

**`GET /me/reports`** (Bearer): kendi şikâyetleri, yeniden eskiye (kapsam
`"social.my_reports"`): `CursorPage[MyReportOut {id, target_type, target_id,
reason, status, created_at, handled_at}]`. Çözüm notu ve başkalarının
şikâyetleri hiçbir zaman gösterilmez.

### 16.2 Moderasyon kuyruğu: `/admin/reports`

- **`GET /admin/reports?status&target_type&reason&source&cursor&limit`**
  (`report:handle`): `status` yoksa veya `open`/`reviewing` ise açık
  şikâyetler önceliğe, sonra yaşa göre (kapsam `"moderation.queue"`);
  `actioned`/`dismissed` için çözülenler `handled_at` azalan (kapsam
  `"moderation.handled"`). `source`: `user` veya `system` (moderasyon hattının
  beklemeye aldığı içerik). Öğe `AdminReportOut {id, source, target_type,
  target_id, reason, priority, details, rule_name, status, action, created_at,
  handled_at, resolution_note, reporter, target_owner, handled_by,
  open_reports_on_target}`; kişiler `AdminUserOut {id, username, role,
  status}` biçimindedir, e-posta hiçbir zaman gösterilmez. `reviewing`
  durumunu şu an hiçbir uç nokta yazmaz.
- **`GET /admin/reports/{report_id}`** (`report:handle`): **200**
  `AdminReportDetailOut {report, target}`; `target` `ReportTargetPreviewOut
  {available, post | comment | user | observation | message}` önizlemesidir
  (gönderi: tür, gövde, durum, görünürlük, silinmiş, fotoğraf URL'leri;
  yorum: gövde, durum; kullanıcı: kullanıcı adı, görünen ad, biyografi, avatar,
  durum; gözlem: herkese açık konumlu kart; mesaj: yalnızca şikâyet edilen
  mesaj, gönderen ve bu yanıt için imzalanmış görsel URL'leri). Ham konum hiçbir
  önizlemede yoktur. 404 `report_not_found`.
- **`POST /admin/reports/{report_id}/resolve`** (`report:handle`): gövde
  `ResolveRequest {action, note? (en fazla 2000)}`. Tek işlem hedefin bütün
  açık şikâyetlerini çözer: hedef kilitlenir, açık şikâyetleri `FOR UPDATE
  ORDER BY id` ile alınır. `dismiss` beklemedeki (`held`) hedefi yayımlar,
  şikâyetler `dismissed` olur; `remove_content` hedefi kaldırır (kullanıcı
  hedefinde profil içeriği: görünen ad, biyografi, konum etiketi ve avatar
  silinir, geri getirilemez), şikâyetler `actioned` olur; `ban_user` içeriği
  kaldırır ve sahibini yasaklar (önce hesap kilitlenir). Yanıt **200**
  `ResolutionOut {action, target_type, target_id, resolved_reports}`.
  Hatalar: 404 `report_not_found`, `user_not_found` (sahip bu sırada silindi;
  şikâyetler açık kalır); 409 `report_already_resolved`; 422
  `cannot_moderate_self`; 403 `cannot_target_staff`.

Hedef türleri ve eylemleri:

| Hedef | `remove_content` | Geri yükleme | Not |
| --- | --- | --- | --- |
| `user` | Profil içeriği silinir, avatar nesneleri iki bucket'tan da hemen silinir | Yok | `ban_user` önce içeriği siler |
| `post` | Gönderi `removed` | `dismiss` beklemedekini yayımlar; doğrudan geri yükleme kaldırılanı da yayımlar | Kaldırılan içeriğin yazar tarafından silinmiş hali son şikâyet çözülünce silinir |
| `comment` | Yorum `removed` | Aynı | Aynı |
| `observation` | Gözlem silinir, fotoğraf görünürlüğü güncellenir | Yok | |
| `message` | Mesaj herkes için silinir, katılımcılara senkronizasyon girdisi gider | Yok | Geri alınmış ama şikâyetli mesajın içeriği son şikâyet çözülünce silinir |

### 16.3 Doğrudan moderasyon ve yasaklama

| Uç nokta | İzin | Davranış |
| --- | --- | --- |
| `POST /admin/posts/{post_id}/remove` | `content:moderate` | İsteğe bağlı gövde `{note?}`; **204**; hedefin açık şikâyetleri `actioned` olur; 404 `post_not_found`; 422 `cannot_moderate_self` |
| `POST /admin/posts/{post_id}/restore` | `content:moderate` | Beklemedeki veya kaldırılmış gönderiyi yayımlar; açık şikâyetler `dismissed`; **204** |
| `POST /admin/comments/{comment_id}/remove` | `content:moderate` | Yorum için aynısı; 404 `comment_not_found` |
| `POST /admin/comments/{comment_id}/restore` | `content:moderate` | Üst düzey yorum geri gelince görünür yanıtları da sayaca eklenir |
| `POST /admin/users/{user_id}/ban` | `report:handle` | **204** (zaten yasaklıysa da); hesabın bütün token'ları hemen geçersiz olur, açık WebSocket'leri bir heartbeat içinde kapanır. Hatalar: 404 `user_not_found`, 422 `cannot_target_self`, 403 `cannot_target_staff` |
| `POST /admin/users/{user_id}/unban` | `report:handle` | **204**; yasaklı değilse 409 `not_banned` |

Yasak, dondurma gibi hiçbir veriyi yeniden yazmaz: hesap her yüzeyde okuma
anında gizlenir; giriş 403 `account_banned` döner ve yalnızca moderatör yasağı
kaldırır ([bölüm 19.6](#196-parola-dondurma-silme-ve-yeniden-etkinleştirme)).

### 16.4 Yerleşik içerik kuralları ve `content_rejected`

Başkalarına gösterilen her metin ve görsel `ContentModerationPipeline`'dan
geçer ([architecture.md, bölüm 5.16](architecture.md#516-moderasyon-hattı-contentmoderationpipeline)).
Yüzeyler ve sonuçlar:

| Yüzey | Nerede | `REJECT` | `REVIEW` | Moderasyon erişilemez |
| --- | --- | --- | --- | --- |
| `post`, `comment` | Gönderi gövdesi, açıklama, fotoğraflar, yorum | 422, hiçbir şey saklanmaz | `held` + sistem şikâyeti | `held` + sistem şikâyeti |
| `identity` | Kayıtta ve `PATCH /account/profile`'da `username`, `display_name` | 422 | 422 | 503 `moderation_unavailable` |
| `profile` | `bio`, `location_label`, avatar görseli | 422 | 422 | 503 |
| `observation_note` | `POST /observations` notu | 422, yükleme onaylanmaz | 422 | 503 |
| `message` metni | Doğrudan mesaj gövdesi | 422 | Yok sayılır | Gönderilir (fail open) |
| `message` görseli | Mesaj fotoğrafı | 422, fotoğraf atılır | Yok sayılır | 503; aynı `client_message_id` ile yeniden denenir |

`content_rejected` problem belgesi `rule` (kural adı) ve `finding_code`
(bulgu kodu) alanlarını taşır; metnin kendisi hiçbir zaman yansıtılmaz.
`moderation_unavailable` 503'tür ve `Retry-After: 30` taşır.

| Kural | Yüzeyler | Bulgu kodları | Ne yakalar |
| --- | --- | --- | --- |
| `blocked_terms` | Hepsi | `blocked_terms` | Paketteki Türkçe ve İngilizce kesin anlamlı terim listesi (`app/core/data/blocked_terms.txt`) ve `CIRCUIF_MODERATION__BLOCKED_TERMS_EXTRA`. Türkçeye duyarlı büyük/küçük harf katlama, aksan katlama, leetspeak, tekrarlanan harfler, başka alfabelerin benzer harfleri ve görünmez karakterler eşleşmeyi bozamaz. Sözdizimi: tam kelime, çok kelimeli terim, `kök*` (en az 4 harf), `*kelime*` (kelimenin içinde, en az 6 harf) |
| `link_limit` | Hepsi | `too_many_links`, `blocked_link` | Yüzey başına bağlantı sınırı (`CIRCUIF_MODERATION__MAX_LINKS`: gönderi 2, yorum 1, mesaj 3, profil 1, kimlik 0, gözlem notu 1) ve yasaklı alan adları (alt alan adları dahil) |
| `coordinate_disclosure` | `post`, `comment` (`REVIEW`); `profile`, `identity`, `observation_note` (`REJECT`) | `coordinate_disclosure` | Ondalık derece çiftleri (en az 4 ondalık), derece-dakika-saniye çiftleri (N/S/E/W veya K/G/D/B), `lat`/`lng`/`enlem`/`boylam` etiketli çiftler, `geo:` URI'leri ve harita bağlantıları (`@`, `q=`, `ll=`, `center=`, OpenStreetMap). Tarih, saat, fiyat ve sürüm aralıkları eşleşmez |
| `reserved_names` | Yalnızca `identity` | `reserved_name` | Personel ve hizmet kelimeleri (`*circuif*`, `admin`, `administrator`, `moderator`, `moderatör`, `yönetici`, `destek`, `support`, `official`, `staff`); ad ve soyadlar ile doğa uzmanlarının unvanları listelenmez |
| `image_labels` | Görseller (`post`, `message`, `profile`) | `image_<etiket>` | Yapılandırılan sınıflandırıcının etiket skorları; `CIRCUIF_MODERATION__IMAGE_THRESHOLDS` eşikleri. Varsayılan adaptör `none`: görsel denetlenmez |

## 17. Doğrudan mesajlar: `/messages`

Bire bir mesajlaşma `messages` modülündedir (`app/modules/messages/router.py`).
Her uç nokta Bearer ister ve her yanıt (hata belgeleri dahil)
`Cache-Control: private, no-store` taşır. Gönderme, okuma, silme ve şikâyet
REST ile yapılır; WebSocket ([bölüm 18](#18-mesaj-websocketi-messagesws))
yalnızca teslim eder. Yoklama (`GET /messages/sync`) ve WebSocket aynı
senkronizasyon günlüğünü ve aynı görüntüleyiciyi kullanır: iki kanalın
öğeleri birebir aynıdır.

**Kim kime yazabilir.** S kullanıcısı C sohbetinde R'ye ancak R'nin satırı
varsa ve R etkinse, ikisi birbirini engellememişse ve ya R bu sohbeti kabul
etmişse (sohbeti açmış veya yanıtlamış; son temizlemesinden beri) ya da R'nin
`messages_from` ayarı izin veriyorsa (`everyone`; `followers`: S, R'nin kabul
edilmiş takipçisi; `nobody`: hiçbir zaman) yazabilir. Varsayılan `followers`.
Reddedilen gönderim nedeni ne olursa olsun 403 `messaging_not_allowed` döner
(gönderen engeli dondurulmuş hesaptan veya politikadan ayırt edemez).

**Hız sınırları** (kullanıcı başına): `dm-open-attempt` (her sohbet açma),
`dm-open` (yalnızca yeni sohbet), `dm-send` ve `dm-send-daily` (gönderim),
`dm-state` (okundu, sessize alma/arşiv, temizleme, geri alma), `dm-sync`
(yoklama); varsayılanlar [bölüm 1.5](#15-hız-sınırları)'te.

### 17.1 Sohbetler

| Uç nokta | Davranış |
| --- | --- |
| `POST /messages/conversations` | Gövde `{user_id}`. Yeni sohbet **201**, var olan **200** `ConversationOut` (`can_send` `false` olsa da döner). Sohbeti açmak, o sohbette mesaj almayı kabul etmektir. Hatalar: 422 `cannot_message_self`; 404 `user_not_found` (bilinmeyen, etkin olmayan, anonimleştirilmiş veya engelle ilişkili); 403 `messaging_not_allowed` (yalnızca politikanın yasakladığı yeni sohbet); 429 |
| `GET /messages/conversations?archived=false` | Gelen kutusu (veya arşiv), son etkinlik önce; `limit` 1-50 (varsayılan 20), kapsam `"messages.inbox"`. **200** `ConversationPage {items, next_cursor, sync_cursor}`: `sync_cursor` sayfadan önce okunur. Boş ve temizlenmiş sohbetler yeni mesaja kadar listede yoktur |
| `GET /messages/conversations/{conversation_id}` | **200** `ConversationOut`; katılımcı değilse 404 `conversation_not_found` |
| `PATCH /messages/conversations/{conversation_id}` | `{is_muted?, is_archived?}` en az bir alan (422 `empty_update`); `dm-state`. Hiçbir değer değişmiyorsa hiçbir şey yazılmaz. Sessize alınan sohbet okunmamış toplamına girmez ve bildirim üretmez; yeni mesaj arşivden çıkarır |
| `DELETE /messages/conversations/{conversation_id}` | "Benim için temizle": geçmiş yalnızca çağıran için gizlenir, karşı taraf geçmişini korur; kabul sıfırlanır (`messages_from` yeniden uygulanır); iki tarafın da temizlediği ve şikâyeti olmayan mesajlar silinir. **204**, idempotent; `dm-state` |

### 17.2 Mesaj gönderme

`POST /messages/conversations/{conversation_id}/messages` (`dm-send`,
`dm-send-daily`), gövde `SendMessageRequest`:

| Alan | Kural |
| --- | --- |
| `client_message_id` | İstemcinin ürettiği UUID; gönderim bununla idempotenttir |
| `kind` | `text` (yalnızca `body`), `image` (`media_id`, isteğe bağlı açıklama `body`), `observation_card` (`observation_id`, isteğe bağlı yorum `body`); başka birleşim 422 `invalid_message` |
| `body` | En fazla 4000 karakter (`CIRCUIF_MESSAGES__BODY_MAX_CHARS`) |
| `media_id` | `purpose = message` yüklemesi |
| `observation_id` | Gönderenin görebildiği doğrulanmış, canlı bir gözlem |

Sıra: sınırlar; aynı `client_message_id` ile önceki gönderim aranır (bu
sohbetteyse **200** ve o mesaj, başka sohbetteyse 409
`client_message_id_conflict`); kilitsiz ön denetimler: üyelik (404
`conversation_not_found`), gönderme kuralı (403 `messaging_not_allowed`), gözlem
kartında kartın görünürlüğü (404 `observation_not_found`), fotoğrafta yeniden
kullanım (409 `media_already_used`); bunlar geçmeden görüntü işi yapılmaz.
Fotoğraf onaylanır, EXIF ve gömme saklanmadan özel bucket'a işlenir ve
moderasyondan geçer (`REJECT` 422 `content_rejected` ve fotoğraf atılır;
erişilemeyen kural 503 `moderation_unavailable`, fotoğraf atılmaz). Metin
moderasyonu `REJECT`'te 422, erişilemezse mesajı gönderir. Ardından tek işlemde
sohbetin sıra numarası artar, mesaj eklenir, okunmamış sayıları ve
senkronizasyon girdileri yazılır; bir yanıtı gönderen kişi karşı tarafın
önceki mesajlarını da okumuş sayılır. Bildirim olayı (`message.sent`) yalnızca
alıcının okunmamış sayısı 0'dan çıkarken ve sohbet sessizde değilken yazılır.
Commit'ten sonra fotoğrafın orijinali silinir. Yanıt **201** `MessageOut`
(**200**: aynı istemci kimliğiyle tekrar).

Hatalar: 403 `messaging_not_allowed`; 404 `conversation_not_found`,
`media_not_found`, `observation_not_found`; 409 `client_message_id_conflict`,
`media_already_used`, `upload_changed`; 422 `invalid_message`, `invalid_image`,
`upload_missing`, `upload_invalid`, `content_rejected`; 429; 503
`moderation_unavailable`.

### 17.3 Geçmiş, tek mesaj ve geri alma

- **`GET /messages/conversations/{conversation_id}/messages`**: geçmiş, sıra
  numarası azalan; `limit` 1-100 (varsayılan 30), kapsam `"messages.history"`;
  çağıranın temizleme noktasından önceki mesajlar dönmez. **200**
  `CursorPage[MessageOut]`; başka sohbetin imleci 422 `invalid_cursor`.
- **`GET /messages/conversations/{conversation_id}/messages/{message_id}`**:
  tek mesaj, taze presigned fotoğraf URL'leriyle; 404 `message_not_found`.
- **`DELETE /messages/conversations/{conversation_id}/messages/{message_id}`**
  (`dm-state`): yalnızca gönderen, her zaman, herkes için geri alır. **204**,
  idempotent; başkasının mesajı 403 `not_message_sender`, bilinmeyen 404
  `message_not_found`. İçerik hemen silinir; açık şikâyeti olan mesajın
  içeriği iki katılımcıdan da gizli olarak son şikâyet çözülene kadar kalır.

### 17.4 Okundu işareti ve okunmamış sayısı

- **`POST /messages/conversations/{conversation_id}/read`** (`dm-state`):
  gövde `{up_to_seq: int >= 0}`; hedef `min(up_to_seq, last_seq)` olur, işaret
  geri gitmez. **200** `ReadStateOut {last_read_seq, unread_count}`. Hiçbir şey
  değişmiyorsa hiçbir şey yazılmaz. Okundu bilgisi her zaman açıktır; engelleme
  varken veya karşı taraf etkin değilken karşıya gönderilmez. Sohbetin mesaj
  bildirimleri aynı işlemde okunmuş olur.
- **`GET /messages/unread-count`**: **200** `UnreadTotalsOut {conversations,
  messages}`; sessize alınan sohbetler sayılmaz.

### 17.5 Senkronizasyon ve yoklama: `GET /messages/sync`

Parametreler: `cursor` (isteğe bağlı), `limit` 1-100 (varsayılan 100);
`dm-sync` sınırı. **200** `SyncPage {items, cursor, has_more}`:

- İmleçsiz çağrı öğe döndürmez, güncel imleci verir (başlangıç).
- `items`, `type` alanına göre ayrışan birleşimdir: `message`
  (`{conversation_id, message: MessageOut}`), `read` (`{conversation_id,
  last_read_seq, unread_count, counterpart_last_read_seq}`), `conversation`
  (`{conversation_id, conversation: ConversationOut | null}`; sohbet artık yoksa
  `null`). Öğeler okunma anındaki güncel durumu gösterir; aynı varlığa ait
  birden fazla girdi son konumunda tek öğeye birleşir; çağıranın görmemesi
  gereken varlıklar (silinmiş mesaj, temizleme noktasından önceki mesaj)
  atlanır ama imleç ilerler.
- Saklama süresi (`CIRCUIF_MESSAGES__SYNC_RETENTION_DAYS`, 30 gün) dolmuş bir
  önekin gerisindeki imleç 410 `sync_cursor_expired`; başka kullanıcının, bozuk
  veya kullanıcının son numarasından ileri imleç 422 `invalid_cursor`.

**Başlangıç kuralı (istemci):** önce bir senkronizasyon imleci alın (imleçsiz
`GET /messages/sync` veya `ConversationPage.sync_cursor`), sonra gelen kutusunu
ve geçmişi REST ile yükleyin, sonra imleci izleyin (WebSocket veya yoklama).
410'da baştan başlayın. Öğeleri kimliğe göre güncelleyin (aynı öğe birden çok
kez gelebilir).

### 17.6 Yanıt şemaları

| Şema | Alanlar |
| --- | --- |
| `ConversationOut` | `id`, `counterpart` (herkese açık kullanıcı nesnesi; etkin olmayan, anonimleştirilmiş veya engelle ilişkili karşı tarafta `null`), `can_send`, `is_muted`, `is_archived`, `unread_count`, `last_read_seq`, `counterpart_last_read_seq` (karşı taraf `null` ise `null`), `cleared_through_seq`, `last_seq`, `last_message`, `last_message_at`, `created_at` |
| `MessageOut` | `id`, `conversation_id`, `seq`, `kind`, `is_mine` (gönderen kimliği hiçbir zaman yoktur), `client_message_id` (yalnızca kendi mesajında), `body` (silinmişte `null`), `attachment`, `deleted`, `created_at` |
| `MessageAttachmentOut` | `status` (`ready` veya `unavailable`), `image` (`MessageImageOut {thumb_url, display_url, width, height, expires_at}`: özel bucket'tan presigned URL'ler), `observation` (`MessageObservationOut`: gözlem kartı, herkese açık konum gösterimiyle; `observer` yalnızca profili çağırana açık gözlemcide dolu) |

Gözlem kartının görünürlüğü her okumada görüntüleyen için yeniden denetlenir:
gözlem silinir, gizlenir, geri alınır veya gözlemci engellenir ya da
dondurulursa kart her yerde `unavailable` olur.

## 18. Mesaj WebSocket'i: `/messages/ws`

Yalnızca teslim eden WebSocket'tir: senkronizasyon günlüğünün girdilerini
`events` çerçeveleriyle gönderir. Bütün çerçeveler JSON metin çerçevesidir.
Sunucu uvicorn'da `--ws-max-size 65536` ile çalışır; vekillerin boşta kalma
zaman aşımı `CIRCUIF_MESSAGES__WS_IDLE_TIMEOUT_SECONDS` (75 sn) değerinden uzun
olmalıdır.

### 18.1 Bağlantı ve kimlik doğrulama

Bağlantı sırası (bağlayıcı):

1. Süreç `CIRCUIF_MESSAGES__WS_MAX_CONNECTIONS_PER_PROCESS` (5000) sokete
   ulaşmışsa bağlantı kabul edilip 1013 ile kapanır. Ardından istemci adresi
   başına `dm-ws-ip` sınırı (kimlik doğrulamadan önce): aşılırsa 4429.
2. İlk istemci çerçevesi `CIRCUIF_MESSAGES__WS_AUTH_TIMEOUT_SECONDS` (5 sn)
   içinde `{"type": "hello", "token": "<access token>", "cursor": "<imleç>" |
   null}` olmalıdır (aksi halde 4408); bozuk bir `hello` 4400 ile kapanır.
   Sunucu kimlik bilgisini hiçbir zaman sorgu dizesinden, çerezden,
   `Authorization` başlığından veya `Sec-WebSocket-Protocol`'den okumaz ve alt
   protokol seçmez. Token bir Bearer başlığı gibi denetlenir; başarısızlık
   4401 (neden metni hata kodudur: `invalid_token`, `token_revoked`).
3. Kabul: kullanıcı başına `dm-ws-user` sınırı, ardından süreçler arası
   kullanıcı başına soket sınırı (`CIRCUIF_MESSAGES__WS_MAX_CONNECTIONS_PER_USER`,
   5); ikisinde de aşım 4429 (`rate_limited`, `connection_cap`).
4. Teslim aboneliği kurulur, başlangıç imleci belirlenir (`hello` imleci veya
   günlüğün güncel sonu; süresi dolmuş imleç 4410, geçersiz 4422), `ready`
   gönderilir, sonra birikmiş girdiler, sonra canlı teslim.

### 18.2 Çerçeveler

Sunucu çerçeveleri:

| `type` | Alanlar | Ne zaman |
| --- | --- | --- |
| `ready` | `cursor`, `heartbeat_seconds`, `max_unacked`, `token_expires_at`, `unread {conversations, messages}` | Başarılı `hello`'dan sonra bir kez |
| `events` | `items` ([bölüm 17.5](#175-senkronizasyon-ve-yoklama-get-messagessync)'teki öğeler), `cursor` | Bir parti, en fazla `CIRCUIF_MESSAGES__WS_BATCH_SIZE` (100) günlük girdisi; istemci öğeleri sakladıktan sonra `cursor`'ı onaylar |
| `ping` | `ts` | Her `heartbeat_seconds` (25 sn); istemci `pong` ile yanıtlar |
| `pong` | | İstemcinin `ping`'ine yanıt |
| `reauthed` | `token_expires_at` | Bağlantı artık son `reauth` token'ıyla çalışıyor |

İstemci çerçeveleri (her biri en fazla `CIRCUIF_MESSAGES__WS_MAX_FRAME_BYTES`,
8192 bayt):

| `type` | Alanlar | Kural |
| --- | --- | --- |
| `hello` | `token`, `cursor?` | Yalnızca ilk çerçeve |
| `ack` | `cursor` | Bu bağlantıya gönderilmiş bir imleç olmalı (aksi halde 4422 `invalid_ack`) |
| `ping` | `ts?` | Sunucu `pong` döner |
| `pong` | `ts?` | Sunucu `ping`'ine yanıt |
| `reauth` | `token` | Süre dolmadan aynı kullanıcının yeni access token'ı; başka kullanıcı 4401 `reauth_user_mismatch` |

Başka tür, geçersiz JSON veya ikinci `hello` 4400; ikili çerçeve 1003; büyük
çerçeve 1009; dakikada `CIRCUIF_MESSAGES__WS_FRAMES_PER_MINUTE` (120) üstü
çerçeve 4429 `flood`.

### 18.3 Teslim, onay penceresi ve heartbeat

- Sunucu, onaylanmamış en fazla `max_unacked`
  (`CIRCUIF_MESSAGES__WS_MAX_UNACKED_FRAMES`, 4) `events` çerçevesi bekletir;
  pencere doluyken `CIRCUIF_MESSAGES__WS_ACK_TIMEOUT_SECONDS` (30 sn) onay
  gelmezse veya bir gönderim `CIRCUIF_MESSAGES__WS_SEND_TIMEOUT_SECONDS`
  (10 sn) aşarsa 4408 ile kapatır. Bellekte kuyruk tutulmaz; istemci son
  onayladığı imleçten devam eder (en az bir kez teslim, istemci kimliğe göre
  günceller).
- Her heartbeat'te: `ping`; `CIRCUIF_MESSAGES__WS_IDLE_TIMEOUT_SECONDS` (75 sn)
  boyunca istemci çerçevesi gelmezse 4408 `idle_timeout`; kimlik yeniden
  denetlenir (çıkış, dondurma, yasak, silme bir heartbeat içinde 4401
  `token_revoked`); `reauth` yapılmadan token süresi dolarsa 4401
  `token_expired`.
- Her `CIRCUIF_MESSAGES__WS_SAFETY_POLL_SECONDS` (60 sn, rastgele kaydırmalı)
  günlüğün sonu son gönderilenle karşılaştırılır: kaçırılmış bir uyandırma
  yalnızca gecikmeye yol açar. Soket boştayken veritabanı bağlantısı tutulmaz.
- Başka bir API sürecinden gönderilen mesaj Redis pub/sub üzerinden
  uyandırma olarak gelir; uyandırmanın tek yükü alıcının günlük numarasıdır
  ([architecture.md, bölüm 5.20](architecture.md#520-doğrudan-mesajlar-ve-gerçek-zamanlı-teslim)).

### 18.4 Kapanış kodları ve istemci davranışı

| Kod | Neden metni | Anlamı |
| --- | --- | --- |
| 1000 | `normal` | Normal kapanış |
| 1001 | `going_away` | Sunucu kapanıyor (yaşam döngüsü kapanışı) |
| 1003 | `binary_frame` | İkili çerçeve |
| 1009 | `frame_too_large` | Çerçeve çok büyük |
| 1011 | `internal_error` | Beklenmeyen hata |
| 1012 | (uvicorn) | Sunucu yeniden başlıyor; 1001 gibi ele alınır |
| 1013 | `at_capacity` | Süreç soket sınırında |
| 4400 | `malformed_frame`, `unexpected_frame` | Bozuk veya beklenmeyen çerçeve |
| 4401 | `invalid_token`, `token_revoked`, `token_expired`, `reauth_user_mismatch`, `not_authenticated` | Kimlik geçersiz, iptal edilmiş, süresi dolmuş, hesap etkin değil veya başka kullanıcının `reauth`'u |
| 4408 | `auth_timeout`, `idle_timeout`, `ack_timeout`, `send_timeout` | Zaman aşımları |
| 4410 | `sync_cursor_expired` | İmleç saklanan günlükten eski |
| 4422 | `invalid_cursor`, `invalid_ack` | Geçersiz imleç veya onay |
| 4429 | `rate_limited`, `connection_cap`, `flood` | Bağlantı sınırı, kullanıcı başına soket sınırı, çerçeve seli |

İstemci sözleşmesi: 1-30 sn tam rastgele üstel geri çekilmeyle yeniden
bağlanın ve son onaylanan imleçten devam edin; 4401'de token'ı yenileyip
bağlanın; 4410'da baştan başlayın
([bölüm 17.5](#175-senkronizasyon-ve-yoklama-get-messagessync)); üç başarısız
bağlantıdan sonra yoklamaya geçip soketi her 2 dakikada bir yeniden deneyin.
Bağlantı logları (`dm_ws_opened`, `dm_ws_closed`) yalnızca bağlantı ve
kullanıcı kimliğini, kapanış kodunu ve süreyi içerir.

## 19. Ayarlar ve hesap

Uç noktalar `settings` modülündedir (`app/modules/settings/router.py`;
`POST /auth/reactivate` kimlik router'ındadır). Hepsi Bearer ister (yeniden
etkinleştirme hariç) ve her yanıt (hata belgeleri dahil) `Cache-Control:
no-store` taşır. Yazmalar veritabanı işinden önce kullanıcı başına sınırlanır
(`account-profile`, `location-apply`, `account-reauth`). Hesap bu sırada
dondurulmuş, yasaklanmış veya silinmişse yazmalar 401 `token_revoked` döner.

### 19.1 Gizlilik ve arayüz ayarları: `/settings`

- **`GET /settings`**: **200** `SettingsOut`; ilk değişikliğe kadar
  varsayılanlar.
- **`PATCH /settings`** (`account-profile`): gövde `SettingsUpdate`; her alan
  isteğe bağlı, hiçbiri `null` olamaz, en az biri gerekir (422 `empty_update`).
  **200** `SettingsOut`.

| Alan | Değerler (varsayılan) | Etki |
| --- | --- | --- |
| `profile_visibility` | `public`, `followers`, `private` (`public`) | `private`'tan çıkınca bütün bekleyen takip istekleri kabul edilir |
| `location_precision` | `exact`, `generalized`, `hidden` (`exact`) | YENİ gözlemlerin varsayılan konum görünürlüğü; hassas türler her zaman genelleştirilir. Var olan gözlemlere uygulamak için [bölüm 19.2](#192-konum-tercihini-uygulama) |
| `messages_from` | `everyone`, `followers`, `nobody` (`followers`) | Doğrudan mesaj kuralı ([bölüm 17](#17-doğrudan-mesajlar-messages)) |
| `show_in_leaderboards` | `true`/`false` (`true`) | Liderlik tablolarında görünme |
| `show_journal_publicly` | `true`/`false` (`true`) | Ajandanın başkalarına görünmesi |
| `language` | `tr`, `en` (`tr`) | Arayüz dili |
| `theme` | `system`, `light`, `dark` (`system`) | Arayüz teması |

Bu ayarlar olay yazmaz: profil, ajanda, liderlik tablosu, akış yazar
denetimi ve mesaj kuralı onları her istekte okur.

### 19.2 Konum tercihini uygulama

`POST /settings/location-precision/apply` (`location-apply`, 24 saatte 3):
**202** `{"status": "scheduled"}` ve `user.location_preference_applied`
olayı. `observation_privacy` tüketicisi kullanıcının canlı gözlemlerini
GÜNCEL `location_precision` değerine göre partilerle yeniden genelleştirir
(hassas türler genelleştirilmiş kalır) ve değişen her gözlem için
`observation.visibility_changed` yazar. Dondurulmuş ve yasaklanmış
sahiplerin gözlemlerine de uygulanır; silinmiş sahipleri silme temizliği
işler. Sınır aşıldığında olay yazılmaz.

### 19.3 Bildirim tercihleri

- **`GET /settings/notifications`**: **200** `{channels: ["in_app"], items:
  [{kind, in_app}]}`; her bildirim türü için bir öğe, kapatılmadıkça açık.
- **`PATCH /settings/notifications`** (`account-profile`): gövde `{items:
  [{kind, in_app}]}` (1-64 öğe, türler tekil); bilinmeyen tür 422
  `unknown_notification_kind`. Yanıt güncel tam listedir. Kapatılan tür yeni
  bildirim üretmez; var olanlar silinmez.

### 19.4 Hesap ve profil: `/account`

- **`GET /account`**: **200** `AccountOut {id, email, role, status, username,
  display_name, bio, location_label, avatar_url, specialties, created_at}`.
- **`PATCH /account/profile`** (`account-profile`): gövde `ProfileUpdate
  {username?, display_name?, bio?, location_label?}`, en az bir alan;
  `display_name`, `bio` ve `location_label` `null` ile silinir. Sınırlar:
  `username` 3-30 karakter, `^[A-Za-z0-9_.]+$`; `display_name` en fazla 80
  (tek satır); `bio` en fazla 500; `location_label` en fazla 120 (tek satır).
  Yalnızca değişen alanlar moderasyondan geçer: `username` ve `display_name`
  `identity`, `bio` ve `location_label` `profile` yüzeyinde
  ([bölüm 16.4](#164-yerleşik-içerik-kuralları-ve-content_rejected)).
  **200** `AccountOut`. Hatalar: 409 `username_taken`; 422 `empty_update`,
  `content_rejected`; 429; 503 `moderation_unavailable`.

### 19.5 Avatar

- **`PUT /account/avatar`** (`account-profile`): gövde `{media_id}`; yükleme
  `purpose = avatar` ile, en fazla `CIRCUIF_ACCOUNT__AVATAR_MAX_BYTES` (5 MiB).
  Güncel avatarın kimliği yeniden gönderilirse hiçbir şey yapılmaz. Aksi halde
  fotoğraf onaylanır, EXIF ve gömme saklanmadan özel olarak işlenir, görsel
  moderasyonundan geçer (`REJECT` veya `REVIEW`: fotoğraf atılır, 422
  `content_rejected`; erişilemez: 503, fotoğraf özel kalır), ardından herkese
  açık bucket'a taşınır ve tek işlemde profile bağlanır. Önceki avatarın
  nesneleri iki bucket'tan da hemen silinir, yeni avatarın orijinali silinir.
  **200** `AccountOut`. Hatalar: 404 `media_not_found`; 409 `upload_changed`;
  422 `upload_missing`, `upload_invalid`, `invalid_image`, `content_rejected`;
  429; 503 `moderation_unavailable`.
- **`DELETE /account/avatar`** (`account-profile`): **204**, idempotent; önceki
  avatarın nesneleri hemen silinir.

Avatar URL'si her yerde (`PublicUserOut`, `ProfileOut`, `UserMe`, `AccountOut`)
herkese açık küçük resim türevinin kalıcı URL'sidir.

### 19.6 Parola, dondurma, silme ve yeniden etkinleştirme

Parola değişikliği, dondurma ve silme güncel parolayı ister. Sıra:
`account-reauth` sınırı (kullanıcı başına, 900 sn'de 10); hesabın giriş
bütçesi (`login-account`: giriş, yeniden etkinleştirme ve yeniden kimlik
doğrulama aynı hesap başına bütçeyi paylaşır); Argon2 doğrulaması (veritabanı
işlemi dışında). Yanlış parola 403 `invalid_password` döner (401 değil:
access token geçerlidir); eşzamanlı bir parola değişikliği veya hesabın bu
sırada dondurulması, yasaklanması ya da silinmesi de 403 `invalid_password`
olur.

| Uç nokta | Gövde | Davranış |
| --- | --- | --- |
| `POST /account/password` | `{current_password, new_password}` (her biri en fazla 1024) | NFKC'ye göre aynı parola 422 `password_unchanged`; politika ihlali 422 `weak_password` (`issues`). Bütün oturumlar kapanır (refresh token'lar `password_changed` ile iptal, `token_version` artar); çağırana yeni oturum verilir: **200** `PasswordChangedOut {tokens}` |
| `POST /account/freeze` | `{password}` | Bütün oturumlar kapanır, açık WebSocket'ler bir heartbeat içinde kapanır, hesap her yerde gizlenir. **204** |
| `POST /account/delete` | `{password}` | Hesap hemen silinmiş olur (giriş imkânsız, her token reddedilir, kullanıcı adı yeniden kullanılabilir); veri arka planda temizlenir ([architecture.md, ADR-04](architecture.md#adr-04-hesap-silme-kvkk-anonimleştirmesi)). **204** |
| `POST /auth/reactivate` | `{email, password}` (Bearer yok) | Dondurulmuş hesabı etkinleştirir ve giriş yanıtı (`AuthResponse`) döner; etkin hesapta giriş gibi davranır. Giriş sınırlayıcıları, sırası ve zamanlaması aynıdır: bilinmeyen e-posta ve yanlış parola 401 `invalid_credentials`; yasaklı hesap 403 `account_banned` (yasağı yalnızca moderatör kaldırır); 429 |

Dondurulmuş veya yasaklı hesap: giriş 403 `account_frozen` / `account_banned`;
profil, ajanda, rozet, gönderi ve liste uç noktaları 404 `user_not_found`;
herkese açık kullanıcı nesneleri `null`; akışta gönderileri okuyucu başına
atlanır; takipler, beğeniler, yorumlar ve sayaçlar korunur; bildirim
gönderilmez; rozet ve yarışma ödülleri dondurulmuş hesaba verilmeye devam
eder. Yeniden etkinleştirme veya yasak kaldırma her şeyi onarım gerekmeden geri
getirir.

## 20. Yardım ve destek

Uç noktalar `app/modules/settings/help_router.py` ve `admin_router.py`
içindedir.

### 20.1 Kullanım rehberi ve doğrulama kuralları: `/help`

İsteğe bağlı token, `public-read` sınırı, `lang=tr|en` (varsayılan `tr`; başka
değer 422 `request_validation_failed`); yanıtlar `Cache-Control: public,
max-age=<CIRCUIF_SUPPORT__HELP_CACHE_SECONDS>` (3600) taşır.

- **`GET /help/guide`**: **200** `HelpGuideOut {lang, version, sections: [{id,
  title, body}]}` (paketteki `help_content/guide.json`).
- **`GET /help/verification-rules`**: **200** `VerificationRulesOut {lang,
  version, rules, thresholds, outcomes, rejection_reasons, location_privacy}`:
  yerleşik doğrulama kuralları hat sırasıyla (`name`, `version`, `step`,
  `on_error`, `weight`, başlık ve açıklama; altı kural, altıncısı
  `location_consistency`), herkese açık eşikler (`auto_verify_threshold`,
  `min_prediction_confidence`, `habitat_max_distance_km`), her doğrulama
  sonucu, her ret nedeni ve konum genelleştirmesi (H3 çözünürlükleri ve
  ortalama hücre kenarları). Tespit eşikleri, moderasyon parametreleri,
  adaptör adları ve dış uç noktalar hiçbir zaman gösterilmez.

### 20.2 Destek talepleri: `/support/tickets`

Bearer; her yanıt `Cache-Control: no-store`.

| Uç nokta | Davranış |
| --- | --- |
| `POST /support/tickets` | `support-ticket` (24 saatte 5). Gövde `TicketCreate {category, subject (3-200, tek satır), body (10-5000)}`; `category`: `account`, `verification`, `bug`, `abuse`, `other`. **201** `TicketOut`. Açık veya işlemdeki talep sayısı `CIRCUIF_SUPPORT__MAX_OPEN_TICKETS` (10) ise 409 `too_many_open_tickets` |
| `GET /support/tickets?status` | Kendi talepleri, yeniden eskiye (kapsam `"support.own"`): `CursorPage[TicketOut]` |
| `GET /support/tickets/{ticket_id}` | Kendi talebi; aksi halde 404 `ticket_not_found` |
| `POST /support/tickets/{ticket_id}/close` | `support-close` (saatte 30). Talebi kapatır, idempotent: **200** `TicketOut` |

`TicketOut {id, category, subject, body, status, response, responded_at,
resolved_at, created_at, updated_at}`; `status`: `open`, `in_progress`,
`resolved`, `closed`.

### 20.3 Destek yönetimi: `/admin/support/tickets`

`support:handle` izni (yalnızca `moderator`); her yanıt `Cache-Control:
no-store`.

- **`GET /admin/support/tickets?status&category`**: bütün talepler, eskiden
  yeniye (kapsam `"support.admin"`): `CursorPage[AdminTicketOut]`.
- **`GET /admin/support/tickets/{ticket_id}`**: **200** `AdminTicketOut`; 404
  `ticket_not_found`.
- **`PATCH /admin/support/tickets/{ticket_id}`**: gövde `TicketUpdate
  {status?: in_progress | resolved | closed, response? (1-5000)}`, en az bir
  alan (422 `empty_update`; `null` kabul edilmez). Kapalı talep 409
  `ticket_closed`. Çağıran işleyen moderatör olur; yanıt sahibine gösterilir
  ve `support.ticket_answered` olayıyla `support_ticket_answered` bildirimi
  üretir. **200** `AdminTicketOut`.

`AdminTicketOut` = `TicketOut` + `user` ve `handled_by` (`SupportUserOut {id,
username, role, status}`; e-posta hiçbir zaman gösterilmez).

## 21. Mobil istemci rehberi

Bu bölüm istemci geliştiricilerinin ihtiyaç duyduğu, uç noktalara dağılmış
kuralları bir araya getirir.

### 21.1 OpenAPI belgesi ve hata modeli (`Problem`)

- API'nin OpenAPI belgesi `docs/openapi.json` dosyasındadır ve koddan üretilir
  (`make openapi`, `app.api.openapi.build_openapi`); bir birim testi dosyanın
  üretilen belgeyle aynı kaldığını doğrular. Çalışan bir API'de (`production`
  dışında) `/openapi.json` aynı belgeyi verir.
- Her işlemin `422` yanıtı ve `default` yanıtı `application/problem+json`
  içerik türüyle `Problem` bileşenini gösterir; FastAPI'nin
  `HTTPValidationError` biçimi API'de hiç kullanılmaz ve belgede yoktur.
- `Problem`: zorunlu `type`, `title`, `status`, `instance`, `code`; isteğe
  bağlı `detail`, `request_id`, `errors` (`[{loc, message, type}]` veya rozet
  kuralı metinleri), `retry_after`, `issues`, `max_bytes`, `rule`,
  `finding_code`. İstemci yalnızca `code` alanına göre dallanır
  ([bölüm 1.3](#13-hata-yanıtları), kodlar [bölüm 25](#25-hata-kodları-dizini)).
- Kimlik doğrulama tek şemadır: `bearer` (HTTP Bearer, JWT). İşlemin
  `security` alanı `[{"bearer": []}]` ise token zorunludur, `[{}, {"bearer":
  []}]` ise isteğe bağlıdır, alan yoksa token kullanılmaz.
- `servers` alanı `CIRCUIF_PUBLIC_BASE_URL` değeridir (dışa aktarımda
  varsayılan `http://localhost:8000`). Bileşen adları tekildir; aynı biçimdeki
  herkese açık kullanıcı nesnesi tek bileşendir (`PublicUserOut`).

### 21.2 Fotoğraf yükleme protokolü

Gözlem, gönderi, mesaj ve avatar fotoğrafları aynı iki adımlı protokolle
yüklenir; API dosya baytı taşımaz:

1. **İzin:** `POST /media/uploads {purpose, content_type, byte_size}`
   ([bölüm 4.1](#41-yükleme-izni-post-mediauploads)). `purpose`: `observation`,
   `post`, `message` veya `avatar`; `content_type`: JPEG, PNG, WebP veya HEIC;
   `byte_size` en fazla 15 MiB (avatarda 5 MiB). Yanıt: `media_id` ve presigned
   POST formu (`upload.url`, `upload.fields`, `expires_at`, 5 dk).
2. **Yükleme:** dosya `upload.url` adresine `multipart/form-data` olarak
   gönderilir: önce `fields` alanlarının hepsi aynen, en sonda dosya `file`
   alanında. Nesne deposu 204 döner.
3. **Kullanım:** `media_id` amacına uygun uç noktaya verilir: `POST
   /observations` (`media_id`), `POST /posts` (`media_ids`, sıralı), `POST
   /messages/conversations/{id}/messages` (`kind = image`), `PUT
   /account/avatar`. Yükleme bu çağrıda onaylanır, işlenir ve (gönderi, mesaj
   ve avatarda) moderasyondan geçer. Onay hataları: 404 `media_not_found`
   (bilinmeyen, başkasının veya başka amaçlı), 422 `upload_missing` (dosya
   yüklenmemiş), 422 `upload_invalid` (tür veya boyut uyuşmuyor), 409
   `upload_changed`; işleme hatası 422 `invalid_image`.
4. Bir yükleme tek bir kayda bağlanır: kullanılmış bir fotoğraf 409
   `media_already_used`. 429, 503 ve 5xx yanıtlarında yükleme atılmaz; aynı
   kimlikle yeniden denenebilir. Hiçbir kayda bağlanmayan gönderi, mesaj ve
   avatar yüklemeleri `CIRCUIF_MEDIA__ORPHAN_GRACE_SECONDS` (24 saat) sonra
   atılır.
5. Bağlandıktan sonra orijinal (EXIF'li) dosya silinir; istemciye yalnızca
   EXIF'siz WebP türevleri (`thumb_256`, `display_1280`) sunulur. Gözlem
   fotoğrafları gözlem doğrulanıp herkese açık olunca kalıcı CDN URL'si,
   gönderi ve mesaj fotoğrafları her zaman kısa ömürlü presigned URL alır
   (`expires_at` ile birlikte).

### 21.3 Token isteğe bağlı olan uç noktalar

Bu uç noktalarda başlığın hiç gönderilmemesi anonim istek demektir; gönderilmiş
ama geçersiz bir başlık her zaman 401'dir, sessizce anonime düşmez. Token
gönderen çağıran kendi görünürlük kurallarıyla (takipler, engellemeler,
kendi içeriği) yanıt alır.

| Alan | Uç noktalar |
| --- | --- |
| Gözlem | `GET /observations/{observation_id}`, `GET /species/{species_id}/observations` |
| Ajanda ve rozet | `GET /users/{user_id}/journal`, `GET /users/{user_id}/journal/summary`, `GET /users/{user_id}/badges` |
| Harita ve akış | `GET /map/heatmap`, `GET /map/observations`, `GET /map/discoverable`, `GET /map/recent`, `GET /feed/explore` |
| Yarışma, duyuru, etkinlik | `GET /contests/{slug}`, `GET /contests/{slug}/leaderboard`, `GET /announcements/{announcement_id}`, `GET /events/{slug}` |
| Sosyal | `GET /users/{user_id}`, `GET /users/lookup`, `GET /users/{user_id}/followers`, `GET /users/{user_id}/following`, `GET /users/{user_id}/posts`, `GET /posts/{post_id}`, `GET /posts/{post_id}/comments`, `GET /comments/{comment_id}/replies` |
| Yardım | `GET /help/guide`, `GET /help/verification-rules` |

Token kullanmayan uç noktalar: sağlık yoklamaları, `POST /auth/register`,
`/auth/login`, `/auth/reactivate`, `/auth/refresh`, `GET /species`,
`/species/categories`, `/species/{species_id}`, `GET /badges`, `GET
/contests`, `GET /announcements`, `GET /events`. Diğer her uç nokta token
ister.

### 21.4 Etkin alan sınırları

İstek şemalarındaki kısıtlar sunucunun uyguladığı sınırlardır (OpenAPI'deki
`maxLength`, `minLength`, `pattern`, `maxItems`, `uniqueItems`); bir ayar bu
sınırları yalnızca daraltabilir. Uzunluklar normalleştirmeden sonra sayılır;
sınırın dört katından uzun ham metin normalleştirilmeden reddedilir. Sınırı
aşan değer 422 `request_validation_failed` döner ve alan `errors[].loc`
içindedir.

| İstek alanı | Sınır |
| --- | --- |
| `username` (kayıt, profil) | 3-30 karakter, `^[A-Za-z0-9_.]+$` |
| `display_name` (kayıt, profil) | En fazla 80, tek satır |
| Profil `bio` / `location_label` | En fazla 500 / 120 (`location_label` tek satır) |
| Gözlem `note` (oluşturma) | En fazla 2000 |
| Uzman kararı `comment` | En fazla 1000 |
| Gönderi `body` | En fazla 5000 |
| Gönderi `media_ids` | En fazla 4, tekil |
| Yorum `body` | 1-2000 |
| Mesaj `body` | En fazla 4000 |
| Şikâyet `details`, moderasyon `note` | En fazla 2000 |
| Destek `subject` / `body` / moderatör `response` | 3-200 (tek satır) / 10-5000 / 1-5000 |

### 21.5 Ay parametreleri

- `GET /map/heatmap?month=1..12`: gözlemin `observed_at` değerinin **UTC**
  ayıdır (ısı haritası defterinin anahtarı); verilmezse bütün aylar.
- `GET /map/discoverable?month=1..12`: sıralanacak mevsim; verilmezse
  **Europe/Istanbul** saat dilimindeki güncel ay.

### 21.6 Önerilen yoklama aralıkları

Gerçek zamanlı kanal yalnızca doğrudan mesajlar içindir (WebSocket);
bildirimler, doğrulama durumu ve liderlik tabloları yoklanır:

| Ne | Uç nokta | Aralık |
| --- | --- | --- |
| Okunmamış bildirim sayısı | `GET /notifications/unread-count` | Uygulama ön plandayken 60 sn |
| Gözlem durumu | `GET /observations/{observation_id}` | Yüklemeden sonraki ilk dakika 5 sn, sonra 30 sn |
| Liderlik tablosu | `GET /contests/{slug}/leaderboard` | Ekranda görünürken 30 sn (sunucu 5 sn önbellekler) |
| Doğrudan mesajlar (WebSocket yoksa) | `GET /messages/sync` | Açık bir sohbet ön plandayken 5 sn, aksi halde 30 sn |

### 21.7 Harita alanları: `sensitivity`, `cell`, `location_visibility`

- `GET /map/heatmap?sensitivity=all|sensitive|non_sensitive` (varsayılan
  `all`): hücreleri türün konum hassasiyetine göre süzer; karo önbelleği
  anahtarının parçasıdır. Çözünürlüğü değiştirmez: hassas hücreler hiçbir
  süzgeçte çözünürlük 6'dan ince sunulmaz.
- `GET /map/observations` noktaları (`MapPointOut`) `location_visibility`
  (`exact` veya `generalized`) ve `cell` taşır: genelleştirilmiş noktada
  noktanın merkezi olduğu H3 hücresi (küçük harfli onaltılık), kesin noktada
  `null`. Genelleştirilmiş nokta zaten hücre merkezidir; hücre kimliği yeni
  bilgi vermez, istemcinin noktayı hücre olarak çizmesini sağlar. Gizli
  konumlar ve hassas türler nokta olarak hiç görünmez.

## 22. Celery görevleri

Görevler adlarına göre kuyruğa yönlenir (`circuif.<kuyruk>.<görev>`);
istisnalar ad bazında listelenir (`TASK_ROUTES`). `circuif.default.<görev>`
adlı görevler `default` kuyruğuna düşer. Kuyruklar ve teslim garantileri
[architecture.md, bölüm 4.1](architecture.md#41-kuyruklar) ve
[bölüm 6](architecture.md#6-olay-teslim-semantiği)'dadır.

### 22.1 Periyodik ve altyapı görevleri

| Görev | Kuyruk | Tetikleyici (beat girdisi) | Davranış |
| --- | --- | --- | --- |
| `circuif.heartbeat.record` | `heartbeat` | `worker-heartbeat`, `CIRCUIF_BROKER__HEARTBEAT_INTERVAL_SECONDS` (30 sn) | İşçi canlılık zaman damgasını Redis'e yazar |
| `circuif.outbox.relay` | `outbox_relay` | `outbox-relay`, `CIRCUIF_OUTBOX__RELAY_INTERVAL_SECONDS` (2 sn); API ve işçilerin commit sonrası tetikleri | Bekleyen outbox satırlarını aboneliklerine Celery görevi olarak yayınlar. Hiçbir zaman hata vermez (hatalar loglanır, sonraki tik yeniden dener); dead-letter'a düşmez |
| `circuif.outbox.cleanup` | `maintenance` | `outbox-cleanup`, her gün 03:17 UTC | `published_retention_days` (7) günden eski yayınlanmış outbox satırlarını ve `processed_retention_days` (30) günden eski idempotency işaretlerini sınırlı partilerle siler; `dead` satırlar korunur |
| `circuif.maintenance.purge_refresh_tokens` | `maintenance` | `refresh-token-purge`, her gün 03:47 UTC | Süresi 30 günden uzun süre önce dolmuş refresh token'ları sınırlı partilerle (`SKIP LOCKED`) siler |
| `circuif.verification.reconcile` | `maintenance` | `verification-reconcile`, 300 sn'de bir | Takılmış gözlemleri kurtarır, yanlış bucket'taki fotoğrafları onarır. Hiçbir zaman hata vermez; süre bütçesinin bitiminden 10 sn önce yeni iş başlatmaz |
| `circuif.maintenance.notifications_purge` | `maintenance` (ad bazında) | `notifications-purge`, her gün 04:17 UTC | `created_at` değeri `CIRCUIF_NOTIFICATIONS__RETENTION_DAYS` (180) günden eski okunmuş bildirimleri 1000'lik partilerle, her parti kendi işleminde siler. Hiçbir zaman hata vermez (hata türü loglanır); ertesi günün çalışması kalanı siler |
| `circuif.maintenance.media_gc` | `maintenance` (ad bazında) | `media-gc`, `CIRCUIF_MEDIA__GC_INTERVAL_SECONDS` (600 sn) | Medya çöp toplama, her tik sırayla üç sınırlı iş: `media.orphan_grace_seconds` (24 sa) önce oluşturulmuş ve hiçbir kayda bağlanmamış gönderi, mesaj ve avatar yüklemelerini atar; bir GC aralığından önce bağlanmış bu medyaların orijinallerini (`ingested/` nesnesi ve EXIF) siler; atılmış kayıtların nesnelerini iki bucket'tan siler (`objects_purged_at`). Her parti (`CIRCUIF_MEDIA__GC_BATCH_SIZE`, 200) kendi kısa işlemindedir, bir tik iş başına en fazla 50 parti işler. Hiçbir zaman hata vermez; sonuç `{discarded, originals_purged, objects_purged}` sayılarıdır |
| `circuif.maintenance.account_erasure_sweep` | `maintenance` (ad bazında) | `account-erasure-sweep`, her saat 37. dakikada (UTC) | Silme isteğinden `CIRCUIF_ACCOUNT__ERASURE_SWEEP_GRACE_MINUTES` (30) dk sonra hâlâ temizliği bitmemiş (`erased_at IS NULL`) en fazla `CIRCUIF_ACCOUNT__ERASURE_SWEEP_MAX_USERS` (20) hesabın temizliğini aynı kullanıcı kilidi altında tamamlar (olayı dead-letter'a düşmüş veya hiç işlenmemiş silmeler). Olay sahiplenmez; hiçbir zaman hata vermez |
| `circuif.maintenance.contest_lifecycle` | `maintenance` (ad bazında) | `contest-lifecycle`, `CIRCUIF_CONTESTS__LIFECYCLE_INTERVAL_SECONDS` (60 sn) | Yarışmaların zaman geçişlerini (`scheduled` → `active` → `finished`) tek deyimde uygular ve ek süresi (`CIRCUIF_CONTESTS__FINALIZE_GRACE_HOURS`, 48 sa) dolan bitmiş yarışmaları yarışma başına bir işlemle sonuçlandırır (`FOR UPDATE SKIP LOCKED`); her `contest.finalized` kaydından sonra relay'i tetikler. Hiçbir zaman hata vermez; süre bütçesinin bitiminden 10 sn önce yeni sonuçlandırma başlatmaz |

### 22.2 Olay tüketicisi görevleri

Relay'in yayınladığı abone görevleri `kwargs={"envelope": {...}}` alır
([bölüm 15.1](#231-zarf)). Hepsi `ignore_result`'tır; geçici bir altyapı
hatasında (veritabanı, Redis, depolama bağlantısı veya zaman aşımı) aynı
zarfla yeniden denenir, bozuk zarf veya tüketicinin işlemediği bir olay türü
requeue edilmeden reddedilir (dead-letter).

| Görev | Kuyruk | Tüketici (`processed_events.consumer`) | Olaylar | Yeniden deneme |
| --- | --- | --- | --- | --- |
| `circuif.verification.verify_observation` | `verification` | `verification` | `observation.submitted` | Geri çekilmeli, `max_retries = verification.max_attempts` (5); süre sınırları `CIRCUIF_BROKER__TASK_*` |
| `circuif.default.agenda` | `default` | `agenda` | `observation.verified`, `observation.deleted`, `observation.verification_revoked`, `observation.visibility_changed` | `outbox.retry_base_seconds` sonra, en fazla `outbox.max_attempts` |
| `circuif.default.notifications` | `default` | `notifications` | `observation.verified`, `observation.rejected`, `observation.review_requested`, `observation.verification_revoked`, `badge.awarded`, `contest.finalized`, `follow.created`, `follow.accepted`, `post.liked`, `comment.published`, `message.sent`, `support.ticket_answered`, `announcement.published` | Aynı |
| `circuif.default.map` | `default` | `map` | `observation.verified`, `observation.deleted`, `observation.verification_revoked`, `observation.visibility_changed` | Aynı |
| `circuif.default.contests` | `default` | `contests` | `observation.verified`, `observation.deleted`, `observation.verification_revoked`, `observation.visibility_changed` | Aynı |
| `circuif.badges.award` | `badges` | `badges` | `observation.verified`, `contest.finalized` | Aynı |
| `circuif.fanout.feed` | `fanout` | `feed` | `observation.verified`, `observation.deleted`, `observation.verification_revoked`, `observation.visibility_changed`, `post.state_changed`, `follow.created`, `follow.accepted` | Aynı |
| `circuif.default.observation_privacy` | `default` | `observation_privacy` | `user.location_preference_applied` | Aynı (`outbox.max_attempts`); süre bütçesi dolunca kaldığı yerden yeniden denenir |
| `circuif.default.account_erasure` | `default` | `account` | `user.deleted` | `max_retries = account.erasure_max_runs` (100); bekleme süresi, başka bir çalıştırıcının kilidi veya süre bütçesi dolması yeniden deneme ister |

Görev gövdeleri:

- Relay görevi argüman almaz. Bir olayın görev kimliği olay kimliğinden ve
  tüketici adından türetilir (`uuid5(EVENT_NAMESPACE, "<event_id>:<consumer>")`);
  yeniden yayınlanan olay aynı görev kimliğini üretir.
- Tüketici görevleri `app/workers/` altındaki ince sarmalayıcılardır
  (`projections.py`: ajanda, bildirimler ve temizlik; `heatmap.py`;
  `badge.py`; `fanout.py`; `app/workers/contests.py`: yarışma tüketicisi ve
  yaşam döngüsü; `account.py`: hesap silme temizliği, konum tercihi ve
  süpürme; `maintenance.py`: medya GC); iş modülün
  `consumers.handle(envelope)` fonksiyonundadır.
- Aynı tüketiciler, seed ve testler için süreç içinde de çalıştırılabilir:
  `app/workers/inline.py` (`drain_outbox`) gerçek relay'i taşıma olarak Celery
  yerine doğrudan işleyicilerle kullanır; satırlar üretimdeki gibi
  `published` işaretlenir.
- Asenkron görev gövdeleri `prefork` veya `solo` havuzu ister; `threads`,
  `gevent` ve `eventlet` havuzları reddedilir.
- İşçi açılışında doğrulama adaptörleri (sınıflandırıcı, dış referans,
  içerik denetimi aşamaları) ve rozet kural kaydı (yerleşik kurallar ve
  `CIRCUIF_BADGES__RULE_PLUGINS`) bir kez yüklenir; yüklenemeyen yapılandırma
  işçiyi açılışta durdurur (rozet kayıt defterinde çıkış kodu 1). `staging`
  ve `production` ortamında sahte (mock) adaptör seçiliyse açılışta uyarı
  loglanır.
- Rozet tüketicisi ve yarışma yaşam döngüsü, olay yazan her commit'ten sonra
  relay'i hemen tetikler (`request_relay_sync`); beat tiki güvenlik ağıdır.

## 23. Alan olayları kataloğu

Olaylar `app/events/events.py` içinde tanımlıdır (`EVENT_TYPES`); abonelikler
`app/events/subscriptions.py` içindedir. Olay, durum değişikliğiyle aynı
işlemde `outbox_events` tablosuna yazılır ve relay tarafından yayınlanır
([architecture.md, bölüm 6](architecture.md#6-olay-teslim-semantiği)). Bütün
olayların sürümü `1`'dir.

**Payload kuralı (FOG-6, KVKK):** yalnızca kimlikler ve küçük, kişisel
olmayan bilgiler. Koordinat, gizli konumun H3 hücresi, e-posta, ad, kullanıcı
adı, EXIF, IP adresi ve serbest metin (`note`, `comment`, `body`, `bio`,
`caption`, `details`, `subject`, `text`, `response`) ile `token` ve
`password_hash` yasaktır; kayıt fonksiyonu bu adlarda bir alan taşıyan olay
sınıfını import anında reddeder.

### 23.1 Zarf

Tüketici görevin aldığı JSON zarfı:

| Alan | Açıklama |
| --- | --- |
| `event_id` | Olay kimliği (UUIDv7, `outbox_events.id`) |
| `event_type`, `event_version` | Ör. `observation.submitted`, `1`; uyumsuz payload değişikliği yeni sürümdür |
| `aggregate_type`, `aggregate_id` | `observation` ve gözlem kimliği; `contest.finalized` için `contest` ve yarışma kimliği; `badge.awarded` için `user` ve kullanıcı kimliği |
| `payload` | Olayın alanları |
| `headers` | `correlation_id` (olayı başlatan isteğin `X-Request-ID` değeri) ve `causation_id` (olayı tetikleyen olayın kimliği, varsa) |
| `occurred_at` | Olay zamanı |

Bilinmeyen tür veya sürüm ya da şemaya uymayan payload kalıcı hatadır:
görev mesajı requeue etmeden reddeder ve mesaj `circuif.dead_letter`
kuyruğuna düşer.

### 23.2 Gözlem olayları

Bütün gözlem olayları `observation_id` ve `user_id` (gözlemin sahibi) taşır.

| Olay | Ek payload alanları | Üreten | Aboneler (tüketici → görev) |
| --- | --- | --- | --- |
| `observation.submitted` | `media_id` | `POST /observations`; outbox satırı temizlenmiş takılı gözlemler için reconcile | `verification` → `circuif.verification.verify_observation` |
| `observation.verified` | `species_id`, `category_code` (doğrulanan türün kategorisi), `verification_method` (`automatic` veya `expert`), `confidence_score` (otomatikte toplam skor; uzman onayında yalnızca onaylanan tür tahminle aynıysa, aksi halde `null`), `is_location_sensitive`, `observed_at`, `verified_at` | Doğrulama hattı, uzman kararı | `agenda`, `notifications`, `map`, `contests` → `circuif.default.*`; `badges` → `circuif.badges.award`; `feed` → `circuif.fanout.feed` |
| `observation.rejected` | `rejection_reason`, `verification_method` | Doğrulama hattı, uzman kararı (kopya sonuçlandırması dahil) | `notifications` |
| `observation.review_requested` | `category_code` (gözlemin kategorisi), `reasons` | Doğrulama hattı, reconcile (`retries_exhausted`) | `notifications` |
| `observation.deleted` | `was_verified` | `DELETE /observations/{observation_id}` | `agenda`, `map`, `feed`, `contests` |
| `observation.verification_revoked` | `species_id` (kopyanın kendi türü), `reason` (`duplicate`), `original_observation_id`, `revoked_at` | Uzman onayının kopya sonuçlandırması ([bölüm 6.3](#63-karar-post-reviewobservationsobservation_iddecision)) | `agenda`, `notifications`, `map`, `feed`, `contests` |
| `observation.visibility_changed` | `changed_at` (görünürlük değeri taşımaz; tüketiciler işlenmiş durumu yeniden okur) | `PATCH /observations/{observation_id}`, konum tercihinin toplu uygulanması | `feed`, `agenda`, `map`, `contests` |

Projeksiyon tüketicileri `observation.verification_revoked` olayını
`observation.deleted` gibi işler: gözleme ait ne tutuyorlarsa kaldırırlar.
Silme ve geri almada `was_verified` değerine bakılmaz; kaldırılacak bir şey
yoksa (sıra dışı teslim) olay yine sahiplenilir.

### 23.3 Yarışma ve rozet olayları

| Olay | Payload | Üreten | Aboneler |
| --- | --- | --- | --- |
| `contest.finalized` | `contest_id`, `slug`, `prize_badge_id` (veya `null`), `winners` (sıra düzeninde `[{user_id, rank, score}]`, en fazla `CIRCUIF_CONTESTS__WINNERS_COUNT`), `participant_count`, `finalized_at` | Yarışma yaşam döngüsü görevi ve `contest-finalize` komutu (sonuçlandırma işlemiyle aynı işlemde) | `notifications` (her katılımcıya sonucu), `badges` (kazananlara ödül ve yarışma kuralları) |
| `badge.awarded` | `user_badge_id`, `user_id`, `badge_id`, `badge_code`, `context_key` (tekrarlanamayan rozette `''`, tekrarlanabilirde ayırıcı, ör. yarışma kimliği), `contest_id` (yarışmada kazanılan ödülde), `awarded_at` | Rozet tüketicisi (her yeni `user_badges` satırı için; `causation_id` tetikleyen olaydır) | `notifications` |

Her katılımcının sırası `contest_participants` tablosundadır; olay yalnızca
kazananları taşır.

### 23.5 Sosyal, mesaj, hesap ve duyuru olayları (Faz 4)

| Olay | `aggregate_type` | Payload | Üreten | Aboneler |
| --- | --- | --- | --- | --- |
| `post.state_changed` | `post` | `post_id`, `author_id`, `change` (`published`, `held`, `removed`, `restored`, `deleted`, `visibility_changed`) | Gönderi oluşturma, düzenleme, silme ve moderatör geçişleri (beklemeye alınarak oluşturulan gönderi olay yazmaz) | `feed` |
| `post.liked` | `post` | `post_id`, `author_id`, `user_id` | Yeni beğeni (tekrar beğeni olay yazmaz) | `notifications` |
| `comment.published` | `comment` | `comment_id`, `post_id`, `post_author_id`, `author_id`, `parent_id`, `parent_author_id` | Yayımlanan yorum (beklemedeki yorum olay yazmaz) | `notifications` |
| `follow.created` | `user` | `follower_id`, `followee_id`, `status` (`accepted`, `pending`) | Yeni takip veya istek | `notifications`, `feed` (kabul edilmişse takipçinin ana zaman çizelgesini doldurur) |
| `follow.accepted` | `user` | `follower_id`, `followee_id` | İstek kabulü, profilin `private`'tan çıkması, iyileştirilen bekleyen istek | `notifications`, `feed` |
| `message.sent` | `conversation` | `message_id`, `conversation_id`, `sender_id`, `recipient_id`, `sent_at` | Alıcının okunmamış patlamasının ilk mesajı (sohbet sessizde değilse) | `notifications` |
| `user.location_preference_applied` | `user` | `user_id`, `requested_at` | `POST /settings/location-precision/apply` | `observation_privacy` |
| `user.deleted` | `user` | `user_id`, `deleted_at` | `POST /account/delete` (tombstone işlemiyle aynı işlemde) | `account` |
| `support.ticket_answered` | `support_ticket` | `ticket_id`, `user_id`, `status`, `answered_at` | Moderatörün yanıtlı `PATCH /admin/support/tickets/{ticket_id}` çağrısı | `notifications` |
| `announcement.published` | `announcement` | `announcement_id` | `notify=true` ile duyuru yayını | `notifications` |

Payload'lar içerik metni, ad veya konum taşımaz: tüketiciler kimliklerle
güncel durumu servis arayüzlerinden okur. Mesaj ve sosyal olaylar okuma anında
yeniden denetlenir (içerik artık yoksa bildirim atlanır).

### 23.4 Uzmana yönlendirme nedenleri

`observation.review_requested.reasons` ve `aggregate` satırının
`details.reasons` alanı, uygulanabilen bütün kodları bu sırayla listeler:

| Kod | Anlamı |
| --- | --- |
| `retries_exhausted` | Geçici hatalar deneme bütçesini (`verification.max_attempts`) tüketti |
| `media_unavailable` | Fotoğraf okunamıyor (yeniden denemeyle düzelmez) |
| `no_prediction` | Sınıflandırıcı etkin bir türe çözülen yeterince güvenli bir tahmin vermedi |
| `conflict` | Tahmin edilen tür kullanıcının önerdiği türden farklı |
| `low_confidence` | Toplam skor `verification.auto_verify_threshold` (0,80) altında |
| `duplicate_conflict` | Fotoğrafın kopyası daha sonra gönderilmiş ve zaten kabul edilmiş (doğrulanmış veya incelemede) bir gözlemde; uzman bu gözlemi onaylarsa o kopyalar sonuçlandırılır ([bölüm 6.3](#63-karar-post-reviewobservationsobservation_iddecision)) |
| `exif_location_mismatch` | Konum tutarlılığı kuralı: fotoğrafın EXIF GPS noktası gönderilen konumdan `CIRCUIF_VERIFICATION__EXIF_LOCATION_TOLERANCE_KM` (25 km) daha uzak. Hiçbir zaman otomatik ret değildir (EXIF eksik, eski veya düzenlenmiş olabilir); uzman yuvarlanmış uzaklığı görür (`exif_distance_km`) |
| `mock_classifier` | `staging`/`production` ortamında sınıflandırıcı sahte adaptör; başka neden yoksa eklenir ve otomatik doğrulamayı engeller |

## 24. Operasyon komutları

`python -m app.cli <komut>` (compose içinde
`docker compose exec api python -m app.cli <komut>`):

| Komut | Açıklama |
| --- | --- |
| `bootstrap-storage [--attempts N] [--delay S]` | Bucket'ları, erişim politikalarını ve `uploads/` yaşam döngüsü kuralını kurar (`init` servisi çalıştırır) |
| `outbox-requeue --dead [--event-type T]` | `dead` outbox satırlarını sıfır denemeyle `pending` yapar; relay sonraki çalışmada yeniden yayınlar |
| `grant-role --email E --role user\|expert\|moderator` | Rolü değiştirir. Değişiklik `token_version` değerini artırır, refresh token'ları `admin` ile iptal eder ve kimlik durumu önbelleğini geçersiz kılar: kullanıcı yeni rolle yeniden giriş yapar. Uzmanlık alanı olmayan bir uzman için uyarı loglar |
| `grant-specialty --email E --category KOD` | Hesaba bir kategoriyi inceleme yetkisi verir (hesap uzman değilse uyarır) |
| `revoke-specialty --email E --category KOD` | Yetkiyi geri alır |
| `heatmap-rebuild [--batch-size N]` | Bütün `heatmap_cells` satırlarını `heatmap_contributions` defterinden yeniden hesaplar: her `(tür, ay, çözünürlük 4 hücresi)` grubu, harita tüketicisiyle aynı danışma kilidi altında kendi kısa işleminde (tüketici çalışmaya devam edebilir). Ardından hiçbir katkının desteklemediği satırları ve `CIRCUIF_GEO__HEATMAP_H3_RESOLUTIONS` dışındaki çözünürlüklerin satırlarını siler. `--batch-size` bir sorguda okunan grup sayısıdır (varsayılan 500, pozitif tamsayı). İdempotenttir; değiştirdiklerini loglar |
| `seed [--password PW]` | Geliştirme ve test için idempotent tanıtım verisi (Türkçe doğa içeriği) yükler; veriyi süreç içinde gerçek API üzerinden oluşturur ve sonunda dünyayı doğrular. `staging`/`production` ortamında, canlı bir Celery işçisi varken (işçi heartbeat'i), bucket'lar eksikken veya veritabanı son migration'da değilken hiçbir şey yazmadan reddeder. İkinci çalıştırma hiçbir şey yazmaz (yalnızca vadesi gelen yarışma geçişleri). Varsayılan ortak parola `Spil-Dagi-Lalesi-2026`; çıktı tür başına sayıları, yarışma durumlarını ve tanıtım hesaplarını yazar, hiçbir zaman konum yazmaz. Compose'da `make seed` işçi ve beat'i durdurup çalıştırır |
| `contest-finalize SLUG` | Bitmiş bir yarışmayı ek süreyi beklemeden hemen sonuçlandırır: son sıralar, kazananlar, bağlı etkinliklerin kazanan özeti ve `contest.finalized` olayı; ardından relay tetiklenir. Bitişi geçmiş `active` veya `scheduled` bir yarışma önce `finished` yapılır. İdempotenttir (sonuçlandırılmış yarışma değişmeden başarılı döner) |

Çıkış kodları:

| Komut | 0 | 1 | 2 | 3 | 4 |
| --- | --- | --- | --- | --- | --- |
| Hesap komutları (`grant-role`, `grant-specialty`, `revoke-specialty`) | Başarı (değişiklik gerekmese de) | Veritabanı veya Redis hatası | Kullanım hatası | Bilinmeyen hesap veya kategori | — |
| `outbox-requeue` | Başarı | Veritabanı hatası | Kullanım hatası | — | — |
| `heatmap-rebuild` | Başarı | Veritabanı hatası | Kullanım hatası | — | — |
| `contest-finalize` | Sonuçlandırıldı veya zaten sonuçlandırılmış | Veritabanı hatası | Kullanım hatası | Bilinmeyen slug | Yarışma henüz bitmedi veya taslak |
| `seed` | Dünya kuruldu ve doğrulandı | Doğrulama veya bir API adımı başarısız (`SeedVerificationError`) | Reddedildi (ortam, işçi, bucket, migration, zayıf parola) veya kullanım hatası | — | — |

Hesap komutları idempotenttir. Loglar e-posta değil kullanıcı kimliği
içerir.

## 25. Hata kodları dizini

| Kod | HTTP | Nerede |
| --- | --- | --- |
| `request_validation_failed` | 422 | Her uç nokta: şema doğrulaması (`errors` alanıyla) |
| `internal_error` | 500 | Beklenmeyen hata (Redis erişilemezken doğrulanmış istekler dahil) |
| `overloaded` | 503 | Süreç başına eşzamanlı istek sınırı dolu (`Retry-After`, `retry_after`; [bölüm 1.8](#18-aşırı-yük-503)) |
| `service_unavailable` | 503 | Veritabanı havuzundan zamanında bağlantı alınamadı (`Retry-After`, `retry_after`) |
| `payload_too_large` | 413 | İstek gövdesi `CIRCUIF_HTTP__MAX_REQUEST_BODY_BYTES` sınırını aşıyor (`max_bytes`; [bölüm 1.8](#18-aşırı-yük-503)) |
| `not_found`, `method_not_allowed` | 404, 405 | Bilinmeyen yol veya yöntem |
| `authentication_required` | 401 | Bearer gerektiren uç noktada başlık yok |
| `invalid_token` | 401 | Bozuk, geçersiz veya süresi dolmuş access token |
| `token_revoked` | 401 | İptal edilmiş access token; `GET /auth/me` için hesabı olmayan token; ayar ve profil yazmalarında bu sırada dondurulan, yasaklanan veya silinen hesap |
| `permission_denied` | 403 | Rolün izni yok (`/review`, `/admin`) |
| `content_rejected` | 422 | İçerik moderasyonu reddetti (`rule`, `finding_code` alanlarıyla): kayıt, gözlem notu, gönderi, yorum, profil, avatar, mesaj ([bölüm 16.4](#164-yerleşik-içerik-kuralları-ve-content_rejected)) |
| `moderation_unavailable` | 503 | Moderasyon kuralı erişilemiyor (`Retry-After: 30`): kayıt, gözlem notu, profil, avatar, mesaj fotoğrafı |
| `rate_limited` | 429 | [Hız sınırları](#15-hız-sınırları) |
| `invalid_cursor` | 422 | Liste uç noktaları; akışta başka bir çağırana veya diğer akışa ait imleç |
| `invalid_email` | 422 | `POST /auth/register` |
| `weak_password` | 422 | `POST /auth/register`, `POST /account/password` (`issues` alanıyla) |
| `email_taken`, `username_taken` | 409 | `POST /auth/register`; `username_taken` ayrıca `PATCH /account/profile` |
| `invalid_credentials` | 401 | `POST /auth/login`, `POST /auth/reactivate` |
| `account_banned`, `account_frozen` | 403 | `POST /auth/login`; `account_banned` ayrıca `POST /auth/reactivate` |
| `invalid_refresh_token` | 401 | `POST /auth/refresh` |
| `refresh_token_reused` | 401 | `POST /auth/refresh` |
| `invalid_search_query` | 422 | `GET /species` |
| `species_not_found` | 404 | `GET /species/{species_id}`, `GET /species/{species_id}/observations`, `PUT /species/{species_id}/bookmark` |
| `unsupported_content_type` | 422 | `POST /media/uploads` |
| `upload_too_large` | 422 | `POST /media/uploads` (`max_bytes` alanıyla) |
| `media_not_found` | 404 | `POST /observations`, `POST /posts` (başka kullanıcının fotoğrafı dahil), mesaj gönderme, `PUT /account/avatar` |
| `upload_missing`, `upload_invalid` | 422 | Yükleme onayı: `POST /observations`, `POST /posts`, mesaj gönderme, `PUT /account/avatar` |
| `upload_changed` | 409 | Yükleme onayı (aynı uç noktalar) |
| `media_already_used` | 409 | `POST /observations`, `POST /posts`, mesaj gönderme (fotoğraf başka bir kayda bağlı) |
| `invalid_image` | 422 | `POST /posts`, mesaj gönderme, `PUT /account/avatar`: fotoğraf çözülemedi veya içerik denetiminin kalite aşamasını geçemedi |
| `invalid_observed_at`, `unknown_category`, `unknown_species`, `species_category_mismatch` | 422 | `POST /observations` |
| `observation_not_found` | 404 | `GET`/`PATCH`/`DELETE /observations/{observation_id}`, `/review/observations/...`, gözlem kartı mesajı |
| `own_observation` | 403 | `/review/observations/...` |
| `not_reviewable`, `stale_version` | 409 | `POST /review/observations/{observation_id}/decision` |
| `species_required`, `unknown_species`, `species_outside_specialty` | 422 | `POST /review/observations/{observation_id}/decision` |
| `user_not_found` | 404 | `GET /users/{user_id}` ve `/users/lookup`, `/users/{user_id}/journal`, `.../journal/summary`, `/badges`, `/posts`, `/followers`, `/following` (kullanıcı yok, etkin değil, engelle ilişkili veya çağıran göremiyor); takip, engelleme, sohbet açma; yasaklama ve şikâyet çözümü (sahip bu sırada silindi) |
| `notification_not_found` | 404 | `POST /notifications/{notification_id}/read` (başkasının bildirimi dahil) |
| `invalid_cell` | 422 | `near` parametresi: `/map/discoverable`, `/map/recent`, `/feed`, `/feed/explore` |
| `invalid_bbox` | 422 | `bbox` parametresi: `/map/heatmap`, `/map/observations` |
| `invalid_resolution` | 422 | `GET /map/heatmap`: sunulmayan çözünürlük |
| `zoom_or_resolution_required` | 422 | `GET /map/heatmap`: ne `zoom` ne `resolution` |
| `bbox_too_large` | 422 | `GET /map/heatmap`: en kaba çözünürlükte bile çok fazla hücre |
| `feed_expired` | 410 | `GET /feed`, `GET /feed/explore`: imlecin anlık görüntüsünün süresi doldu |
| `badge_not_found` | 404 | `PATCH /admin/badges/{badge_id}` |
| `award_not_found` | 404 | `DELETE /admin/users/{user_id}/badges/{user_badge_id}` |
| `badge_code_taken` | 409 | `POST /admin/badges` |
| `invalid_badge_rule` | 422 | `POST /admin/badges`, `PATCH /admin/badges/{badge_id}` (`errors` alanıyla) |
| `invalid_icon_key` | 422 | `POST /admin/badges`, `PATCH /admin/badges/{badge_id}` |
| `contest_not_found` | 404 | `/contests/{slug}...` (taslaklar dahil), `/admin/contests/{contest_id}...` |
| `contest_closed` | 409 | `POST /contests/{slug}/join` |
| `contest_locked` | 409 | `PATCH /admin/contests/{contest_id}` |
| `contest_not_draft` | 409 | `POST /admin/contests/{contest_id}/publish` |
| `contest_not_finalized` | 409 | `POST /admin/contests/{contest_id}/archive` |
| `slug_taken` | 409 | `POST /admin/contests`, `POST /admin/events` |
| `invalid_schedule` | 422 | Yarışma, duyuru ve etkinlik oluşturma ve güncelleme; bitişi geçmiş yarışmayı yayımlama; şu an görünür olmayan duyuruyu `notify=true` ile yayımlama |
| `invalid_region` | 422 | `POST`/`PATCH /admin/contests` |
| `unknown_category` | 422 | `POST /observations`, `POST`/`PATCH /admin/contests` |
| `unknown_badge` | 422 | `POST`/`PATCH /admin/contests` |
| `observation_not_eligible` | 422 | Yarışma ve etkinlik kapağı, etkinlik galerisi |
| `unknown_contest`, `unknown_event` | 422 | Duyuru ve etkinlik oluşturma ve güncelleme |
| `announcement_not_found` | 404 | `GET /announcements/{announcement_id}` (bilinmeyen, yayımlanmamış, ileri tarihli veya süresi dolmuş), `/admin/announcements/{announcement_id}...` |
| `event_not_found` | 404 | `GET /events/{slug}` (taslak ve iptal dahil), `/admin/events/{event_id}...` |
| `event_status_conflict` | 409 | `POST /admin/events/{event_id}/publish`, `.../cancel`, `.../complete` |
| `empty_update` | 422 | Gövdesinde hiçbir alan olmayan `PATCH`: `/posts/{post_id}`, `/observations/{observation_id}`, `/settings`, `/account/profile`, `/messages/conversations/{conversation_id}`, `/admin/support/tickets/{ticket_id}` |
| `invalid_post` | 422 | `POST /posts`: türe bağlı kurallar (fotoğrafsız fotoğraf gönderisi, fotoğraflı veya metinsiz not, fotoğraf sayısı ayarı); `PATCH /posts/{post_id}` boşaltılan not |
| `visibility_not_editable` | 422 | `PATCH /posts/{post_id}`: gözlem paylaşımının görünürlüğü |
| `post_removed` | 409 | `PATCH /posts/{post_id}`: kaldırılmış gönderi |
| `post_not_found` | 404 | Gönderi uç noktaları ve yorum yazma/listeleme (gönderi yok veya çağırana görünmüyor/etkileşime açık değil); `/admin/posts/...` |
| `comment_not_found` | 404 | `GET /comments/{comment_id}/replies`, görünmeyen üst yorum, `DELETE /comments/{comment_id}` (yetkisiz dahil), `/admin/comments/...` |
| `invalid_parent` | 422 | `POST /posts/{post_id}/comments`: yanıta yanıt veya başka gönderinin yorumu |
| `bookmark_not_found` | 404 | `DELETE /me/saved/{bookmark_id}` |
| `cannot_follow_self`, `cannot_block_self` | 422 | `PUT`/`DELETE /users/{user_id}/follow`, `PUT /users/{user_id}/block` |
| `follow_request_not_found` | 404 | `POST /me/follow-requests/{user_id}/accept`, `/decline` |
| `block_limit_reached` | 409 | `PUT /users/{user_id}/block` (`CIRCUIF_SOCIAL__MAX_BLOCKS_PER_USER`) |
| `report_target_not_found` | 404 | `POST /reports`: hedef yok veya şikâyetçi göremiyor |
| `cannot_report_own_content` | 422 | `POST /reports` |
| `report_not_found` | 404 | `/admin/reports/{report_id}...` |
| `report_already_resolved` | 409 | `POST /admin/reports/{report_id}/resolve` |
| `cannot_moderate_self` | 422 | Şikâyet çözümü ve doğrudan kaldırma/geri yükleme: hedefin sahibi moderatörün kendisi |
| `cannot_target_self` | 422 | `POST /admin/users/{user_id}/ban`, `/unban` kendine |
| `cannot_target_staff` | 403 | Moderatör yasaklanamaz (doğrudan veya `ban_user` çözümüyle) |
| `not_banned` | 409 | `POST /admin/users/{user_id}/unban` |
| `cannot_message_self` | 422 | `POST /messages/conversations` |
| `messaging_not_allowed` | 403 | Sohbet açma (politikanın yasakladığı yeni sohbet) ve mesaj gönderme (neden ne olursa olsun) |
| `conversation_not_found` | 404 | `/messages/conversations/{conversation_id}...` (katılımcı değil) |
| `message_not_found` | 404 | Tek mesaj ve geri alma |
| `not_message_sender` | 403 | Başkasının mesajını geri alma |
| `client_message_id_conflict` | 409 | Aynı `client_message_id` başka bir sohbette kullanılmış |
| `invalid_message` | 422 | `SendMessageRequest` alan birleşimi veya ayarlanan gövde sınırı |
| `sync_cursor_expired` | 410 | `GET /messages/sync` ve WebSocket `hello` (kapanış 4410): imleç saklanan günlükten eski |
| `invalid_password` | 403 | `POST /account/password`, `/freeze`, `/delete`: yanlış parola veya eşzamanlı kimlik değişikliği |
| `password_unchanged` | 422 | `POST /account/password` |
| `unknown_notification_kind` | 422 | `PATCH /settings/notifications` |
| `ticket_not_found` | 404 | `/support/tickets/{ticket_id}...`, `/admin/support/tickets/{ticket_id}` |
| `too_many_open_tickets` | 409 | `POST /support/tickets` |
| `ticket_closed` | 409 | `PATCH /admin/support/tickets/{ticket_id}` |

WebSocket kapanış kodları ve neden metinleri
[bölüm 18.4](#184-kapanış-kodları-ve-istemci-davranışı)'tedir.

Yalnızca servis katmanından (API dışı çağıranlar) ulaşılabilen kodlar:
`invalid_coordinates`, `purpose_not_allowed`, `media_not_ready`,
`media_changed`, `rejection_reason_required`, `category_not_found` (CLI 3 ile
çıkar), `species_exists`, `invalid_reference_image`, `reference_media_taken`,
`unknown_media`.

## 26. Faz 3 -> Faz 4 istemci değişiklikleri

Bu bölüm Faz 3 OpenAPI dışa aktarımı ile Faz 4'ün üretilen belgesini
(`docs/openapi.json`) karşılaştırır ve davranışı değişen noktaları ekler. Her
madde **ekleme** (var olan istemciyi bozmaz) veya **kırıcı değişiklik**
(istemcinin uyarlanması gerekebilir) olarak işaretlidir. Faz 3'teki hiçbir yol
veya işlem kaldırılmadı; Faz 3 yanıtlarından hiçbir alan çıkarılmadı.

### 26.1 Yeni yollar ve işlemler

Faz 3'te 69 olan işlem sayısı 148'dir; 79 işlemin hepsi **ekleme**dir:

| Alan | İşlemler | Bölüm |
| --- | --- | --- |
| Kimlik | `POST /auth/reactivate` | [19.6](#196-parola-dondurma-silme-ve-yeniden-etkinleştirme) |
| Gözlem | `PATCH /observations/{observation_id}`, `GET /species/{species_id}/observations` | [5.7](#57-gözlem-görünürlüğü-patch-observationsobservation_id), [5.8](#58-bir-türün-son-gözlemleri-get-speciesspecies_idobservations) |
| Duyuru | `GET /announcements/{announcement_id}` | [12.6](#126-duyurular-get-announcements-get-announcementsannouncement_id) |
| Gönderi ve yorum | `POST /posts`; `GET`, `PATCH`, `DELETE /posts/{post_id}`; `GET /users/{user_id}/posts`; `PUT`, `DELETE /posts/{post_id}/like`; `PUT`, `DELETE /posts/{post_id}/bookmark`; `PUT`, `DELETE`, `GET /species/{species_id}/bookmark`; `GET /me/saved`, `DELETE /me/saved/{bookmark_id}`; `GET`, `POST /posts/{post_id}/comments`; `GET /comments/{comment_id}/replies`; `DELETE /comments/{comment_id}` | [14](#14-gönderiler-yorumlar-ve-kaydedilenler) |
| Profil ve ilişkiler | `GET /users/{user_id}`, `GET /users/lookup`; `PUT`, `DELETE /users/{user_id}/follow`; `GET /me/follow-requests`; `POST /me/follow-requests/{user_id}/accept`, `/decline`; `DELETE /me/followers/{user_id}`; `GET /users/{user_id}/followers`, `/following`; `PUT`, `DELETE /users/{user_id}/block`; `GET /me/blocks` | [15](#15-profil-takip-ve-engelleme) |
| Şikâyet ve moderasyon | `POST /reports`, `GET /me/reports`; `GET /admin/reports`, `GET /admin/reports/{report_id}`, `POST /admin/reports/{report_id}/resolve`; `POST /admin/posts/{post_id}/remove`, `/restore`; `POST /admin/comments/{comment_id}/remove`, `/restore`; `POST /admin/users/{user_id}/ban`, `/unban` | [16](#16-şikâyetler-ve-moderasyon) |
| Mesajlar | `GET`, `POST /messages/conversations`; `GET`, `PATCH`, `DELETE /messages/conversations/{conversation_id}`; `GET`, `POST .../messages`; `GET`, `DELETE .../messages/{message_id}`; `POST .../read`; `GET /messages/unread-count`; `GET /messages/sync`; WebSocket `/messages/ws` (OpenAPI'de yer almaz) | [17](#17-doğrudan-mesajlar-messages), [18](#18-mesaj-websocketi-messagesws) |
| Ayarlar ve hesap | `GET`, `PATCH /settings`; `POST /settings/location-precision/apply`; `GET`, `PATCH /settings/notifications`; `GET /account`; `PATCH /account/profile`; `PUT`, `DELETE /account/avatar`; `POST /account/password`, `/freeze`, `/delete` | [19](#19-ayarlar-ve-hesap) |
| Yardım ve destek | `GET /help/guide`, `GET /help/verification-rules`; `GET`, `POST /support/tickets`; `GET /support/tickets/{ticket_id}`; `POST /support/tickets/{ticket_id}/close`; `GET /admin/support/tickets`, `GET`, `PATCH /admin/support/tickets/{ticket_id}` | [20](#20-yardım-ve-destek) |

### 26.2 Var olan işlemlerde değişen alanlar ve parametreler

| İşlem | Değişiklik | Tür |
| --- | --- | --- |
| `POST /auth/register`, `POST /auth/login`, `POST /auth/reactivate`, `GET /auth/me` | `UserMe.avatar_url` (herkese açık avatar URL'si veya `null`) | ekleme |
| `POST /auth/register` | `username` şeması `maxLength 64` yerine `minLength 3`, `maxLength 30`, `pattern ^[A-Za-z0-9_.]+$`; `display_name` `maxLength 320` yerine 80. Sunucu aynı sınırları Faz 3'te de normalleştirmeden sonra uyguluyordu; yalnızca belge daraldı | kırıcı değişiklik (şema) |
| `POST /observations` | `note` şeması `maxLength 8000` yerine 2000 (Faz 3'te de 2000 uygulanıyordu) | kırıcı değişiklik (şema) |
| `POST /review/observations/{observation_id}/decision` | `comment` şeması `maxLength 4000` yerine 1000 (Faz 3'te de 1000 uygulanıyordu) | kırıcı değişiklik (şema) |
| `GET /review/queue`, `GET /review/observations/{observation_id}` | `exif_distance_km` (5 km'ye yuvarlanmış EXIF-konum uzaklığı veya `null`) | ekleme |
| Bütün `ObservationSpeciesOut` kullanan yanıtlar (`/observations*`, `/journal*`, `/users/{user_id}/journal*`, `/map/discoverable`, `/map/observations`, `/map/recent`, `/feed*`, `/review*`, `/contests/{slug}/entries/mine`) | `species.is_location_sensitive` (ve `suggested_species`, `predicted_species`, `predictions[].species` içinde) | ekleme |
| `POST /observations`, `GET /observations/mine`, `GET /observations/{observation_id}` | `user.avatar_url` | ekleme |
| `GET /map/heatmap` | Sorgu parametresi `sensitivity` (`all`, `sensitive`, `non_sensitive`; varsayılan `all`) | ekleme |
| `GET /map/observations` | `points[].location_visibility` (`exact`, `generalized`), `points[].cell` (H3 hücresi veya `null`) | ekleme |
| `GET /notifications` | `items[].actor` (herkese açık kullanıcı nesnesi veya `null`), `items[].refs {species, badge, contest, announcement}` | ekleme |
| `GET /notifications` | `kind` enum'una `follow_accepted`, `comment_replied`, `support_ticket_answered` eklendi; `new_follower`, `follow_request`, `post_liked`, `post_commented`, `message_received` ve `announcement` artık üretiliyor | kırıcı değişiklik (enum genişledi; bilinmeyen türü yok sayan istemci etkilenmez) |
| `GET /feed`, `GET /feed/explore` | `items[]` artık `PostCardOut` biçimidir: `items[].media[]` (fotoğraf gönderisinde `{position, thumb_url, display_url, width, height, expires_at}`), `items[].post.edited_at`, `items[].post.status`, `items[].post.moderation_reason`. Akışta fotoğraf ve not gönderileri de görünür | ekleme |
| `GET /contests` | Yanıt `ContestPageOut`: `server_time` alanı eklendi | ekleme |
| `GET /contests`, `GET /contests/{slug}` | `prize_badge.tier` şemada enum (`bronze`, `silver`, `gold`, `platinum`, `special`; değerler aynı) | ekleme |
| `GET /badges/mine`, `GET /users/{user_id}/badges` | `items[].contest.status` şemada enum (`draft`, `scheduled`, `active`, `finished`, `archived`; değerler aynı); bileşen adı `AwardContestOut` | ekleme |
| `GET /events/{slug}` | `gallery[].observation_id`, `gallery[].observer` (herkese açık kullanıcı nesnesi veya `null`) | ekleme |
| `POST /admin/announcements/{announcement_id}/publish` | Gövdeye `notify` (varsayılan `false`); `true` ile bütün etkin kullanıcılara `announcement` bildirimi. Şu an görünür olmayan duyuruda `notify` 422 `invalid_schedule` | ekleme |

### 26.3 Kimlik doğrulama ve belge düzeyi

| Değişiklik | Tür |
| --- | --- |
| Güvenlik şeması adı `BearerToken` yerine `bearer` (`bearerFormat: JWT`). Üretilen istemcilerin yapılandırmasında şema adı değişir | kırıcı değişiklik (üretilen kod) |
| Faz 3 belgesinde zorunlu görünen ama sunucunun her zaman isteğe bağlı olarak işlediği uç noktalar artık `security: [{}, {"bearer": []}]` ile isteğe bağlı görünür: `GET /observations/{observation_id}`, `/users/{user_id}/journal`, `/users/{user_id}/journal/summary`, `/users/{user_id}/badges`, `/feed/explore`, `/map/heatmap`, `/map/observations`, `/map/discoverable`, `/map/recent`, `/contests/{slug}`, `/contests/{slug}/leaderboard`, `/events/{slug}` | ekleme (belge düzeltmesi) |
| Her işlemin `422` yanıtı ve yeni `default` yanıtı `application/problem+json` ile `Problem` bileşenidir; `HTTPValidationError` ve `ValidationError` bileşenleri kaldırıldı (sunucu Faz 3'te de problem belgesi döndürüyordu) | kırıcı değişiklik (üretilen kod) |
| `servers: [{"url": "http://localhost:8000"}]` eklendi (`CIRCUIF_PUBLIC_BASE_URL`) | ekleme |
| Bileşen adları: `CursorPage_ContestOut_` yerine `ContestPageOut`; `app__modules__badges__schemas__ContestBriefOut` yerine `AwardContestOut`; `app__modules__contests__schemas__ContestBriefOut` yerine `ContestBriefOut`; `FeedPostOut` yerine `PostOut`, `FeedAuthorOut` yerine `PublicUserOut`, `FeedObservationOut` yerine `PostObservationOut`. JSON biçimleri aynıdır | kırıcı değişiklik (üretilen kod) |
| 113 yeni bileşen (Faz 4 istek ve yanıt şemaları, `Problem`, `ProblemFieldError`) | ekleme |

### 26.4 Hız sınırları

| Değişiklik | Tür |
| --- | --- |
| Faz 3'ün ortak `public-read` bütçesi (bütün `/map` ve `/feed`, 60 sn'de 120) bölündü: `map-read` (`/map/*` ve `GET /species/{species_id}/observations`, 60 sn'de 240) ve `feed-read` (`/feed`, `/feed/explore`, 60 sn'de 120). `public-read` artık sosyal ve yardım okumalarına aynı sayılarla ayrı bir pencerede uygulanır | ekleme (bütçeler genişledi) |
| `POST /observations` artık `observation-write` sınırına (saatte 120) tabidir; aynı sınır `PATCH /observations/{observation_id}`'yi de kapsar | kırıcı değişiklik (var olan uç noktada yeni 429) |
| `POST /media/uploads` `purpose = avatar` için en fazla `CIRCUIF_ACCOUNT__AVATAR_MAX_BYTES` (5 MiB) kabul eder (422 `upload_too_large`) | kırıcı değişiklik |
| Yeni sınırlayıcılar: `social-post`, `social-edit`, `social-comment`, `social-reaction`, `social-follow`, `social-block`, `social-report`, `dm-open-attempt`, `dm-open`, `dm-send`, `dm-send-daily`, `dm-state`, `dm-sync`, `dm-ws-ip`, `dm-ws-user`, `account-profile`, `account-reauth`, `location-apply`, `support-ticket`, `support-close`. Hesabın giriş bütçesi (`login-account`) artık yeniden kimlik doğrulama ve yeniden etkinleştirmeyle paylaşılır | ekleme |

### 26.5 Hata kodları

| Değişiklik | Tür |
| --- | --- |
| Yeni uç noktaların yeni kodları: `post_not_found`, `comment_not_found`, `bookmark_not_found`, `follow_request_not_found`, `invalid_post`, `invalid_parent`, `invalid_image`, `empty_update`, `visibility_not_editable`, `post_removed`, `cannot_follow_self`, `cannot_block_self`, `block_limit_reached`, `report_target_not_found`, `report_not_found`, `report_already_resolved`, `cannot_report_own_content`, `cannot_moderate_self`, `cannot_target_self`, `cannot_target_staff`, `not_banned`, `conversation_not_found`, `message_not_found`, `cannot_message_self`, `messaging_not_allowed`, `not_message_sender`, `client_message_id_conflict`, `invalid_message`, `sync_cursor_expired`, `invalid_password`, `password_unchanged`, `unknown_notification_kind`, `ticket_not_found`, `too_many_open_tickets`, `ticket_closed` | ekleme |
| `POST /auth/register`: 422 `content_rejected` (`identity` yüzeyi: ör. ayrılmış kelimeler) ve 503 `moderation_unavailable` | kırıcı değişiklik (var olan uç noktada yeni kodlar) |
| `POST /observations`: not moderasyonu 422 `content_rejected` ve 503 `moderation_unavailable`; 429 `rate_limited` | kırıcı değişiklik (var olan uç noktada yeni kodlar) |
| `GET /announcements/{announcement_id}`: 404 `announcement_not_found` (Faz 3'te yalnızca yönetim uç noktalarındaydı) | ekleme |
| `GET /observations/{observation_id}`: kabul edilmiş takipçi artık takipçilere özel doğrulanmış gözlemi görür; iki yönde engelleme 404 `observation_not_found`; gözlemci nesnesi (`user`) yalnızca profili çağırana açıksa doludur. `/map/recent` kullanıcı nesneleri de aynı kurala uyar | kırıcı değişiklik (davranış) |

