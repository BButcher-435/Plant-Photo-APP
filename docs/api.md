# Circuif API Referansı

Bu doküman Faz 2 ve Faz 3'te yazılan HTTP uç noktalarını, Celery görevlerini,
alan olayları kataloğunu ve operasyon komutlarını anlatır. Kaynak her zaman
koddur: uç noktalar `backend/app/modules/<modül>/router.py` (inceleme için
`review_router.py`, yönetim uç noktaları için `admin_router.py` ve
`badges/router.py` içindeki `admin_router`), istek ve yanıt şemaları
`schemas.py` dosyalarındadır. Çalışan bir API'de aynı
sözleşme OpenAPI olarak `/docs`, `/redoc` ve `/openapi.json` adreslerinden
okunur (`production` ortamında kapalıdır).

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
14. [Celery görevleri](#14-celery-görevleri)
15. [Alan olayları kataloğu](#15-alan-olayları-kataloğu)
16. [Operasyon komutları](#16-operasyon-komutları)
17. [Hata kodları dizini](#17-hata-kodları-dizini)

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

İsteğe bağlı kimlik doğrulayan uç noktalarda (`GET /observations/{observation_id}`,
`GET /users/{user_id}/journal`, `GET /users/{user_id}/journal/summary`,
`GET /users/{user_id}/badges`, `GET /feed/explore`, bütün `/map` uç noktaları,
`GET /contests/{slug}`, `GET /contests/{slug}/leaderboard`, `GET /events/{slug}`)
başlığın hiç gönderilmemesi anonim istek demektir; gönderilmiş ama geçersiz bir
başlık her zaman 401'dir, sessizce anonime düşmez. `/map` ve `/feed` altında bu
kural ortak okuma sınırının ([bölüm 1.5](#15-hız-sınırları)) çağıranı tanıması
için de geçerlidir.

Her doğrulanmış istek hesabın güncel `{role, status, token_version}` değerini
Redis'teki `auth:state:<user_id>` önbelleğinden (en fazla
`CIRCUIF_SECURITY__AUTH_STATE_CACHE_SECONDS`, varsayılan 60 sn) okur. Redis
erişilemezse istek 500 ile başarısız olur: bir token hiçbir zaman denetlenmeden
kabul edilmez ([architecture.md, bölüm 8.3](architecture.md#83-oturum-access-ve-refresh-tokenları)).

Rol ve izinler ([architecture.md, bölüm 8.4](architecture.md#84-yetkilendirme-rbac)):
uç noktalarda kullanılan izinler `observation:submit` (her rol),
`observation:review` (yalnızca `expert`) ve yalnızca `moderator` rolünün
taşıdığı `badge:manage`, `contest:manage`, `announcement:manage` ve
`event:manage` izinleridir ([bölüm 13](#13-moderatör-uç-noktaları-admin)).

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
  metinleri; gönderilen değer yansıtılmaz).
- Beklenmeyen hatalar iç ayrıntı göstermeden 500 `internal_error` olur.
- Hata yanıtları hiçbir zaman ham koordinat, EXIF veya parola yansıtmaz.

Bütün kodlar [bölüm 17](#17-hata-kodları-dizini)'dedir.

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
| `public-read` | Bütün `/map` ve `/feed` uç noktaları (ortak bütçe) | Kimliği doğrulanmış çağıranda kullanıcı (`user:<uuid>`), anonimde istemci | 60 sn'de 120 | `MAP__REQUESTS_PER_WINDOW`, `MAP__WINDOW_SECONDS` |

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
- `POST /observations` ayrı bir sınırlayıcı kullanmaz; her gözlem bir yükleme
  gerektirdiği için yükleme sınırı onu da sınırlar.
- `public-read` sınırı harita ve akış okumalarının tek bütçesidir: bir
  çağıranın `/map/heatmap`, `/map/observations`, `/map/discoverable`,
  `/map/recent`, `/feed` ve `/feed/explore` istekleri aynı pencerede sayılır
  (`app/core/public_read.py`). Ajanda, rozet, bildirim ve yarışma uç
  noktalarının ayrı bir hız sınırı yoktur.

### 1.6 Önbellek başlıkları

Token içeren yanıtlar (`/auth/register`, `/auth/login`, `/auth/refresh`) ve
`/auth/me` `Cache-Control: no-store` ve `Pragma: no-cache` ile, imzalı yükleme
formu içeren `POST /media/uploads` yanıtı `Cache-Control: no-store` ile döner.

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
  biçimindedir; etkin olmayan (dondurulmuş, yasaklanmış, anonimleştirilmiş)
  hesaplar ve çağıranla aralarında iki yönden birinde engelleme olan
  kullanıcılar için `null` olur.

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

## 2. Kimlik: `/auth`

Ortak gövdeler:

- **`TokenPair`:** `access_token`, `token_type` (`"bearer"`), `expires_in`
  (access token'ın kalan saniyesi), `refresh_token`, `refresh_expires_in`
  (refresh token'ın kalan saniyesi).
- **`UserMe`:** `id`, `email`, `role` (`user` | `expert` | `moderator`),
  `status` (`active` | `frozen` | `banned` | `deleted`), `username`,
  `display_name` (`null` olabilir), `specialties` (uzmanın inceleyebildiği
  kategori kodları, sıralı).

### 2.1 Kayıt: `POST /auth/register`

Hesap oluşturur ve oturum açar. Kimlik doğrulama istemez.

| Alan | Tür | Kural |
| --- | --- | --- |
| `email` | string | En fazla 320 karakter. NFKC normalize edilir ve kırpılır, sözdizimi DNS sorgusu olmadan denetlenir; alan adı küçük harfe çevrilir |
| `password` | string | En fazla 1024 karakter girdi; parola politikası: 10-256 karakter, yaygın, tekrarlı, ardışık veya e-postanın yerel kısmını içeren parolalar reddedilir ([architecture.md, bölüm 8.2](architecture.md#82-parolalar)) |
| `username` | string | Kırpıldıktan sonra `[A-Za-z0-9_.]` karakterlerinden 3-30 karakter |
| `display_name` | string, isteğe bağlı | NFKC, kırpılır, boşsa `null`; en fazla 80 karakter; kontrol ve çift yönlü metin denetim karakterleri reddedilir |

Yanıt **201** `{"user": UserMe, "tokens": TokenPair}`.

Hatalar: 422 `invalid_email`; 422 `weak_password` (`issues`: `too_short`,
`too_long`, `too_common`, `repetitive`, `sequential`, `contains_email`); 409
`email_taken`, 409 `username_taken` (eşzamanlı kayıtlarda da kısıt adıyla
yakalanır); 422 `request_validation_failed` (kullanıcı adı veya görünen ad
kuralı); 429 `rate_limited` (`register`).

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

Yeniden kullanım nedeniyle iptal edilen aileden önce verilmiş access token'lar
süreleri dolana kadar (en fazla 15 dk) geçerli kalır.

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
| `byte_size` | Dosyanın tam boyutu (bayt), 1 ile `CIRCUIF_STORAGE__MAX_UPLOAD_BYTES` (15 MiB) arası |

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
- Yükleme burada onaylanmaz; dosyayı kullanan özellik (gözlem oluşturma)
  onaylar ([bölüm 5.1](#51-gözlem-gönderme-post-observations)).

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
- **Görünürlük değişikliği (`set_visibility`):** türevler aynı anahtarla
  diğer bucket'a kopyalanır, `variants` güncellenir, eski kopyalar silinir.
  Herkese açık türevler `Cache-Control: public, max-age=3600`, özel türevler
  `private, no-store` ile yazılır; özele dönen bir fotoğraf tarayıcı ve CDN
  önbelleklerinde en fazla 1 saat görünebilir.

## 5. Gözlemler: `/observations`

### 5.1 Gözlem gönderme: `POST /observations`

Bearer + `observation:submit` gerekir. Gövde:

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
| `note` | string, isteğe bağlı | NFC, satır sonları `\n`, kırpılır, boşsa `null`; en fazla 2000 karakter; `\n` ve `\t` dışındaki kontrol karakterleri ve çift yönlü metin denetimleri reddedilir |
| `visibility` | string | `public` (varsayılan), `followers` veya `private` |
| `location_visibility` | string, isteğe bağlı | `exact`, `generalized` veya `hidden`; verilmezse kullanıcının varsayılanı (`user_settings.location_precision`, satır yoksa `exact`) |

İşleyiş:

1. Aynı `media_id` için çağıranın gözlemi varsa (tekrarlanan gönderim) gövde
   ne olursa olsun mevcut gözlem 202 ile döner ve yeni olay yazılmaz.
2. Girdi doğrulanır (zaman penceresi, kategori, önerilen tür) ve konum
   genelleştirilir. Önerilen tür yoksa konum hassas sayılır (fail-closed):
   uygulanan görünürlük en az `generalized`, hücre çözünürlüğü 6 olur.
3. Yükleme onaylanır ([bölüm 4.2](#42-yükleme-onayı-ve-fotoğrafın-işlenmesi)).
4. Gözlem `pending` durumunda ve `observation.submitted` olayı tek işlemde
   yazılır; commit'ten sonra relay'e tetik gönderilir.
5. Aynı yüklemenin eşzamanlı ikinci gönderimi `uq_observations_media_id`
   kısıtında kaybeder ve kazananın gözlemini 202 ile alır.

Yanıt **202** `ObservationOut` ve `Location: <GET /observations/{id} mutlak
adresi>`. Doğrulama arka planda sürer.

Hatalar: 401 `authentication_required`; 403 `permission_denied`; 404
`media_not_found` (bilinmeyen, başkasına ait, başka amaçlı veya silinmiş
yükleme); 409 `media_already_used` (çağıranın sildiği bir gözlemin yüklemesi);
422 `invalid_observed_at`, 422 `unknown_category`, 422 `unknown_species`, 422
`species_category_mismatch`; onaydan gelen 422 `upload_missing`, 422
`upload_invalid`, 409 `upload_changed`; 422 `request_validation_failed`
(koordinat, yükseklik, belirsizlik sınırları ve not kuralları dahil).

### 5.2 Gözlemlerim: `GET /observations/mine`

Bearer gerekir. Parametreler: `status` (isteğe bağlı: `pending`, `processing`,
`verified`, `expert_review`, `rejected`), `limit`, `cursor`. Yanıt **200**
`CursorPage[ObservationOut]`: çağıranın silinmemiş gözlemleri, yeniden eskiye.
İmleç durum filtresine bağlı değildir. Hatalar: 422 `invalid_cursor`, 422
`request_validation_failed`.

### 5.3 Gözlem ayrıntısı: `GET /observations/{observation_id}`

Kimlik doğrulama isteğe bağlıdır ([bölüm 1.2](#12-kimlik-doğrulama)).

- Gözlemin sahibi onu silinmedikçe her durumda görür.
- Diğer herkes (anonim dahil) yalnızca `verified`, `public` ve silinmemiş
  gözlemi görür. `followers` ve `private` içerik Faz 4'e kadar yalnızca
  sahibine görünür.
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
| `user` | `{id, username, display_name}`; anonimleştirilmiş hesapta `null` |
| `species` | Doğrulanmış tür `{id, scientific_name, common_name_tr, common_name_en, category_code, is_endemic, is_protected}` veya `null` |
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
| `reasons` | Son hatasız `aggregate` satırındaki inceleme nedenleri ([bölüm 15.4](#154-uzmana-yönlendirme-nedenleri)) |

Hatalar: 422 `invalid_cursor`, 422 `request_validation_failed`.

### 6.2 Karar ekranı: `GET /review/observations/{observation_id}`

Yanıt **200** `ReviewDetailOut`: `ReviewQueueItem` alanları ve

| Alan | Açıklama |
| --- | --- |
| `status`, `observed_at` | Gözlem alanları |
| `version_id` | Kararda gönderilecek iyimser kilit değeri |
| `display_url` | `display_1280` türevi (özelken presigned) |
| `predictions` | Son tanıma çalışmasının tahminleri, en iyisi önce: `{species, scientific_name, confidence}` |
| `habitat` | Bölge uyumu sonucu: `{outcome, score, explanation, species_id, inside, distance_km (tam km), in_season}` veya `null` |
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
değişkenleri: çağıranın kendi içeriğinin kimlikleri ve kodları), `created_at`,
`read_at` (okunmamışsa `null`).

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

- Payload'lar koordinat, hücre, ad, başka kullanıcının kimliği, başka bir
  gözlemin kimliği (`original_observation_id` gönderilmez) veya serbest metin
  taşımaz; bilinen kodlar dışındaki bir ret nedeni `"other"` olarak yazılır.
- Etkin olmayan alıcılar ve türü uygulama içi kanal için kapatmış alıcılar
  (`user_settings.notification_preferences`, ör.
  `{"badge_awarded": false}` veya `{"badge_awarded": {"in_app": false}}`)
  atlanır.
- Satırlar `dedupe_key = "<event_id>:<kind>"` ile
  `ON CONFLICT (user_id, dedupe_key) DO NOTHING` eklenir; aynı olayın tekrar
  teslimi ikinci bildirim üretmez. `actor_id` Faz 3 bildirimlerinde boştur.
- Okunmuş bildirimler `created_at` değerinden
  `CIRCUIF_NOTIFICATIONS__RETENTION_DAYS` (180) gün sonra her gece silinir
  (`circuif.maintenance.notifications_purge`); okunmamış bildirimler
  silinmez.

`NotificationKind` ayrıca Faz 4 için `new_follower`, `follow_request`,
`post_liked`, `post_commented`, `message_received` ve `announcement`
değerlerini tanımlar; Faz 3'te bunları üreten bir tüketici yoktur.

## 9. Harita: `/map`

Dört uç nokta da herkese açıktır (anonim çağıran kabul edilir) ve ortak
`public-read` hız sınırına tabidir ([bölüm 1.5](#15-hız-sınırları)). Konum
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
| `month` | 1-12; verilmezse bütün aylar toplanır |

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
  kesin nokta veya genelleştirilmiş hücre merkezi), `observed_at`, `media`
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

Parametreler: `near` (zorunlu), `month` (1-12; varsayılan Europe/Istanbul
saatine göre içinde bulunulan ay), `limit` (1-100, varsayılan 20).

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
(herkese açık kullanıcı nesnesi veya `null`), `species`, `category_code`,
`observed_at`, `verified_at`, `location` (herkese açık konum gösterimi),
`media`.

Kartlar `(near, limit)` başına `points_cache_seconds` önbelleklenir; anahtar
hücrenin kendisini değil, JWT anahtarından türetilmiş bir HMAC özetini taşır
(Redis dökümü hangi yerin sorulduğunu ele vermez). Kullanıcı nesnesi,
engellemeler, tür hassasiyeti ve gözlemin güncel durumu önbellekten sonra her
istekte uygulanır.

Hatalar: 422 `invalid_cell`, `request_validation_failed`; 429.

## 10. Akış: `/feed`

İki uç nokta da ortak `public-read` hız sınırına tabidir. Sıralama
`FeedScorer` ile yapılır, adaylar Redis zaman çizelgelerinden okunur
([architecture.md, bölüm 5.9](architecture.md#59-akış-feedscorer-ve-hibrit-fan-out)).
Faz 3'te akış öğeleri, `feed` tüketicisinin doğrulanmış `public` veya
`followers` gözlemler için oluşturduğu `observation` gönderileridir; takip,
fotoğraf ve not paylaşımı uç noktaları Faz 4'tedir.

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
  denetlenir: silinmiş, akışa uygun olmayan, özel veya gözlemi silinmiş,
  doğrulanmamış ya da özel olan gönderiler atılır; çağıranın göremeyeceği
  takipçilere özel içerik, etkin olmayan veya engelli yazarlar ya da
  profili görülemeyen yazarlar bu çağıran için atlanır. Atlanan öğelerin
  yerine anlık görüntüden yenileri alınır; neredeyse her şey atlanırsa sayfa
  kısa gelebilir (imleç yine doğrudur).

### 10.4 `FeedItemOut`

| Alan | Açıklama |
| --- | --- |
| `post` | `{id, kind, created_at, visibility, body, like_count, comment_count, bookmark_count, liked_by_me, bookmarked_by_me}`; sayaçlar PostgreSQL'deki güncel değerlerdir |
| `author` | Herkese açık kullanıcı nesnesi. Şema `null` kabul eder; etkin olmayan, anonimleştirilmiş veya çağıranla arasında engelleme olan yazarların gönderileri sayfa denetiminde zaten atlanır |
| `observation` | Paylaşılan doğrulanmış gözlem `{id, species, category_code, observed_at, verified_at, media, location}` veya `null` (fotoğraf ve not gönderileri). `location` herkese açık konum gösterimidir; `media` herkese açık URL ya da takipçilere özel içerikte kısa ömürlü presigned URL |

Bir sayfanın hidrasyonu sabit sayıda sorguyla yapılır (sayfa boyutundan
bağımsız, 6 SQL deyimi).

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
`awarded_at`, `contest` (`{id, slug, title, status, finalized_at}` veya
`null`: yarışmasız ödüller ve taslak yarışmalar). Geri alınmış ödüller hiçbir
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

Kimlik doğrulama istemez. Parametreler: `status` (`active` varsayılan,
`upcoming` = `scheduled`, `past` = `finished` veya `archived`), `limit`,
`cursor`. Taslaklar hiçbir zaman listelenmez. Yanıt **200**
`CursorPage[ContestOut]`.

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

### 12.6 Duyurular: `GET /announcements`

Kimlik doğrulama istemez. Yayımlanmış ve süresi dolmamış duyurular:
sabitlenmişler önce, sonra en yeni. Yanıt **200** `CursorPage[AnnouncementOut]`:
`id`, `title`, `body`, `kind` (`system`, `contest`, `event`,
`maintenance`), `is_pinned`, `published_at`, `expires_at`, `contest`
(`{id, slug, title, status}` veya `null`), `event` (`{id, slug, title}` veya
`null`).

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
(`[{media: {thumb_url, display_url}, caption, position}]`, yalnızca herkese
açık fotoğraflar), `winners_summary` (bağlı yarışmanın kazananları
`{contest_id, finalized_at, winners: [{rank, score, user}]}`, `user` çağırana
göre işlenir; özet boşsa `null`). Taslak, iptal edilmiş ve bilinmeyen
etkinlik: 404 `event_not_found`.

## 13. Moderatör uç noktaları: `/admin`

Bütün uç noktalar Bearer ve ilgili izni ister: token yoksa 401, izin yoksa
403 `permission_denied`. İzinler yalnızca `moderator` rolündedir
(`python -m app.cli grant-role --role moderator`). İstek gövdeleri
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
- `uploads/` veya `ingested/` altındaki ya da `/` ile başlayan ikon anahtarı
  422 `invalid_icon_key`; ikon URL'si yalnızca public bucket'tan üretilir.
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
| `region` | İsteğe bağlı GeoJSON `Polygon` veya `MultiPolygon` (WGS84): kapalı halkalar, sonlu koordinatlar, toplam en fazla `CIRCUIF_CONTESTS__REGION_MAX_VERTICES` (5000) köşe, PostGIS'e göre geçerli (onarılmaz), jeodezik alanı `CIRCUIF_CONTESTS__REGION_MIN_AREA_KM2` (100) ile `CIRCUIF_CONTESTS__REGION_MAX_AREA_KM2` (200 000) km² arasında; aksi halde 422 `invalid_region` (ayrıntı kuralı adlandırır, koordinat yansıtmaz) |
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
| `POST /admin/announcements/{announcement_id}/publish` | 200 `AdminAnnouncementOut` | İsteğe bağlı gövde `{published_at}`; verilmezse şimdi |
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

## 14. Celery görevleri

Görevler adlarına göre kuyruğa yönlenir (`circuif.<kuyruk>.<görev>`);
istisnalar ad bazında listelenir (`TASK_ROUTES`). `circuif.default.<görev>`
adlı görevler `default` kuyruğuna düşer. Kuyruklar ve teslim garantileri
[architecture.md, bölüm 4.1](architecture.md#41-kuyruklar) ve
[bölüm 6](architecture.md#6-olay-teslim-semantiği)'dadır.

### 14.1 Periyodik ve altyapı görevleri

| Görev | Kuyruk | Tetikleyici (beat girdisi) | Davranış |
| --- | --- | --- | --- |
| `circuif.heartbeat.record` | `heartbeat` | `worker-heartbeat`, `CIRCUIF_BROKER__HEARTBEAT_INTERVAL_SECONDS` (30 sn) | İşçi canlılık zaman damgasını Redis'e yazar |
| `circuif.outbox.relay` | `outbox_relay` | `outbox-relay`, `CIRCUIF_OUTBOX__RELAY_INTERVAL_SECONDS` (2 sn); API ve işçilerin commit sonrası tetikleri | Bekleyen outbox satırlarını aboneliklerine Celery görevi olarak yayınlar. Hiçbir zaman hata vermez (hatalar loglanır, sonraki tik yeniden dener); dead-letter'a düşmez |
| `circuif.outbox.cleanup` | `maintenance` | `outbox-cleanup`, her gün 03:17 UTC | `published_retention_days` (7) günden eski yayınlanmış outbox satırlarını ve `processed_retention_days` (30) günden eski idempotency işaretlerini sınırlı partilerle siler; `dead` satırlar korunur |
| `circuif.maintenance.purge_refresh_tokens` | `maintenance` | `refresh-token-purge`, her gün 03:47 UTC | Süresi 30 günden uzun süre önce dolmuş refresh token'ları sınırlı partilerle (`SKIP LOCKED`) siler |
| `circuif.verification.reconcile` | `maintenance` | `verification-reconcile`, 300 sn'de bir | Takılmış gözlemleri kurtarır, yanlış bucket'taki fotoğrafları onarır. Hiçbir zaman hata vermez; süre bütçesinin bitiminden 10 sn önce yeni iş başlatmaz |
| `circuif.maintenance.notifications_purge` | `maintenance` (ad bazında) | `notifications-purge`, her gün 04:17 UTC | `created_at` değeri `CIRCUIF_NOTIFICATIONS__RETENTION_DAYS` (180) günden eski okunmuş bildirimleri 1000'lik partilerle, her parti kendi işleminde siler. Hiçbir zaman hata vermez (hata türü loglanır); ertesi günün çalışması kalanı siler |
| `circuif.maintenance.contest_lifecycle` | `maintenance` (ad bazında) | `contest-lifecycle`, `CIRCUIF_CONTESTS__LIFECYCLE_INTERVAL_SECONDS` (60 sn) | Yarışmaların zaman geçişlerini (`scheduled` → `active` → `finished`) tek deyimde uygular ve ek süresi (`CIRCUIF_CONTESTS__FINALIZE_GRACE_HOURS`, 48 sa) dolan bitmiş yarışmaları yarışma başına bir işlemle sonuçlandırır (`FOR UPDATE SKIP LOCKED`); her `contest.finalized` kaydından sonra relay'i tetikler. Hiçbir zaman hata vermez; süre bütçesinin bitiminden 10 sn önce yeni sonuçlandırma başlatmaz |

### 14.2 Olay tüketicisi görevleri

Relay'in yayınladığı abone görevleri `kwargs={"envelope": {...}}` alır
([bölüm 15.1](#151-zarf)). Hepsi `ignore_result`'tır; geçici bir altyapı
hatasında (veritabanı, Redis, depolama bağlantısı veya zaman aşımı) aynı
zarfla yeniden denenir, bozuk zarf veya tüketicinin işlemediği bir olay türü
requeue edilmeden reddedilir (dead-letter).

| Görev | Kuyruk | Tüketici (`processed_events.consumer`) | Olaylar | Yeniden deneme |
| --- | --- | --- | --- | --- |
| `circuif.verification.verify_observation` | `verification` | `verification` | `observation.submitted` | Geri çekilmeli, `max_retries = verification.max_attempts` (5); süre sınırları `CIRCUIF_BROKER__TASK_*` |
| `circuif.default.agenda` | `default` | `agenda` | `observation.verified`, `observation.deleted`, `observation.verification_revoked` | `outbox.retry_base_seconds` sonra, en fazla `outbox.max_attempts` |
| `circuif.default.notifications` | `default` | `notifications` | `observation.verified`, `observation.rejected`, `observation.review_requested`, `observation.verification_revoked`, `badge.awarded`, `contest.finalized` | Aynı |
| `circuif.default.map` | `default` | `map` | `observation.verified`, `observation.deleted`, `observation.verification_revoked` | Aynı |
| `circuif.default.contests` | `default` | `contests` | `observation.verified`, `observation.deleted`, `observation.verification_revoked` | Aynı |
| `circuif.badges.award` | `badges` | `badges` | `observation.verified`, `contest.finalized` | Aynı |
| `circuif.fanout.feed` | `fanout` | `feed` | `observation.verified`, `observation.deleted`, `observation.verification_revoked` | Aynı |

Görev gövdeleri:

- Relay görevi argüman almaz. Bir olayın görev kimliği olay kimliğinden ve
  tüketici adından türetilir (`uuid5(EVENT_NAMESPACE, "<event_id>:<consumer>")`);
  yeniden yayınlanan olay aynı görev kimliğini üretir.
- Tüketici görevleri `app/workers/` altındaki ince sarmalayıcılardır
  (`projections.py`: ajanda, bildirimler ve temizlik; `heatmap.py`;
  `badge.py`; `fanout.py`; `app/workers/contests.py`: yarışma tüketicisi ve
  yaşam döngüsü); iş modülün `consumers.handle(envelope)` fonksiyonundadır.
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

## 15. Alan olayları kataloğu

Olaylar `app/events/events.py` içinde tanımlıdır (`EVENT_TYPES`); abonelikler
`app/events/subscriptions.py` içindedir. Olay, durum değişikliğiyle aynı
işlemde `outbox_events` tablosuna yazılır ve relay tarafından yayınlanır
([architecture.md, bölüm 6](architecture.md#6-olay-teslim-semantiği)). Bütün
olayların sürümü `1`'dir.

**Payload kuralı (FOG-6, KVKK):** yalnızca kimlikler ve küçük, kişisel
olmayan bilgiler. Koordinat, gizli konumun H3 hücresi, e-posta, ad, kullanıcı
adı, EXIF, IP adresi ve serbest metin (`note`, `comment`) yasaktır; kayıt
fonksiyonu bu adlarda bir alan taşıyan olay sınıfını import anında reddeder.

### 15.1 Zarf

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

### 15.2 Gözlem olayları

Bütün gözlem olayları `observation_id` ve `user_id` (gözlemin sahibi) taşır.

| Olay | Ek payload alanları | Üreten | Aboneler (tüketici → görev) |
| --- | --- | --- | --- |
| `observation.submitted` | `media_id` | `POST /observations`; outbox satırı temizlenmiş takılı gözlemler için reconcile | `verification` → `circuif.verification.verify_observation` |
| `observation.verified` | `species_id`, `category_code` (doğrulanan türün kategorisi), `verification_method` (`automatic` veya `expert`), `confidence_score` (otomatikte toplam skor; uzman onayında yalnızca onaylanan tür tahminle aynıysa, aksi halde `null`), `is_location_sensitive`, `observed_at`, `verified_at` | Doğrulama hattı, uzman kararı | `agenda`, `notifications`, `map`, `contests` → `circuif.default.*`; `badges` → `circuif.badges.award`; `feed` → `circuif.fanout.feed` |
| `observation.rejected` | `rejection_reason`, `verification_method` | Doğrulama hattı, uzman kararı (kopya sonuçlandırması dahil) | `notifications` |
| `observation.review_requested` | `category_code` (gözlemin kategorisi), `reasons` | Doğrulama hattı, reconcile (`retries_exhausted`) | `notifications` |
| `observation.deleted` | `was_verified` | `DELETE /observations/{observation_id}` | `agenda`, `map`, `feed`, `contests` |
| `observation.verification_revoked` | `species_id` (kopyanın kendi türü), `reason` (`duplicate`), `original_observation_id`, `revoked_at` | Uzman onayının kopya sonuçlandırması ([bölüm 6.3](#63-karar-post-reviewobservationsobservation_iddecision)) | `agenda`, `notifications`, `map`, `feed`, `contests` |

Projeksiyon tüketicileri `observation.verification_revoked` olayını
`observation.deleted` gibi işler: gözleme ait ne tutuyorlarsa kaldırırlar.
Silme ve geri almada `was_verified` değerine bakılmaz; kaldırılacak bir şey
yoksa (sıra dışı teslim) olay yine sahiplenilir.

### 15.3 Yarışma ve rozet olayları

| Olay | Payload | Üreten | Aboneler |
| --- | --- | --- | --- |
| `contest.finalized` | `contest_id`, `slug`, `prize_badge_id` (veya `null`), `winners` (sıra düzeninde `[{user_id, rank, score}]`, en fazla `CIRCUIF_CONTESTS__WINNERS_COUNT`), `participant_count`, `finalized_at` | Yarışma yaşam döngüsü görevi ve `contest-finalize` komutu (sonuçlandırma işlemiyle aynı işlemde) | `notifications` (her katılımcıya sonucu), `badges` (kazananlara ödül ve yarışma kuralları) |
| `badge.awarded` | `user_badge_id`, `user_id`, `badge_id`, `badge_code`, `context_key` (tekrarlanamayan rozette `''`, tekrarlanabilirde ayırıcı, ör. yarışma kimliği), `contest_id` (yarışmada kazanılan ödülde), `awarded_at` | Rozet tüketicisi (her yeni `user_badges` satırı için; `causation_id` tetikleyen olaydır) | `notifications` |

Her katılımcının sırası `contest_participants` tablosundadır; olay yalnızca
kazananları taşır.

### 15.4 Uzmana yönlendirme nedenleri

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
| `mock_classifier` | `staging`/`production` ortamında sınıflandırıcı sahte adaptör; başka neden yoksa eklenir ve otomatik doğrulamayı engeller |

## 16. Operasyon komutları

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
| `contest-finalize SLUG` | Bitmiş bir yarışmayı ek süreyi beklemeden hemen sonuçlandırır: son sıralar, kazananlar, bağlı etkinliklerin kazanan özeti ve `contest.finalized` olayı; ardından relay tetiklenir. Bitişi geçmiş `active` veya `scheduled` bir yarışma önce `finished` yapılır. İdempotenttir (sonuçlandırılmış yarışma değişmeden başarılı döner) |

Çıkış kodları:

| Komut | 0 | 1 | 2 | 3 | 4 |
| --- | --- | --- | --- | --- | --- |
| Hesap komutları (`grant-role`, `grant-specialty`, `revoke-specialty`) | Başarı (değişiklik gerekmese de) | Veritabanı veya Redis hatası | Kullanım hatası | Bilinmeyen hesap veya kategori | — |
| `outbox-requeue` | Başarı | Veritabanı hatası | Kullanım hatası | — | — |
| `heatmap-rebuild` | Başarı | Veritabanı hatası | Kullanım hatası | — | — |
| `contest-finalize` | Sonuçlandırıldı veya zaten sonuçlandırılmış | Veritabanı hatası | Kullanım hatası | Bilinmeyen slug | Yarışma henüz bitmedi veya taslak |

Hesap komutları idempotenttir. Loglar e-posta değil kullanıcı kimliği
içerir.

## 17. Hata kodları dizini

| Kod | HTTP | Nerede |
| --- | --- | --- |
| `request_validation_failed` | 422 | Her uç nokta: şema doğrulaması (`errors` alanıyla) |
| `internal_error` | 500 | Beklenmeyen hata (Redis erişilemezken doğrulanmış istekler dahil) |
| `overloaded` | 503 | Süreç başına eşzamanlı istek sınırı dolu (`Retry-After`, `retry_after`; [bölüm 1.8](#18-aşırı-yük-503)) |
| `service_unavailable` | 503 | Veritabanı havuzundan zamanında bağlantı alınamadı (`Retry-After`, `retry_after`) |
| `not_found`, `method_not_allowed` | 404, 405 | Bilinmeyen yol veya yöntem |
| `authentication_required` | 401 | Bearer gerektiren uç noktada başlık yok |
| `invalid_token` | 401 | Bozuk, geçersiz veya süresi dolmuş access token |
| `token_revoked` | 401 | İptal edilmiş access token; `GET /auth/me` için hesabı olmayan token |
| `permission_denied` | 403 | Rolün izni yok (`/review`, `/admin`) |
| `rate_limited` | 429 | [Hız sınırları](#15-hız-sınırları) |
| `invalid_cursor` | 422 | Liste uç noktaları; akışta başka bir çağırana veya diğer akışa ait imleç |
| `invalid_email` | 422 | `POST /auth/register` |
| `weak_password` | 422 | `POST /auth/register` (`issues` alanıyla) |
| `email_taken`, `username_taken` | 409 | `POST /auth/register` |
| `invalid_credentials` | 401 | `POST /auth/login` |
| `account_banned`, `account_frozen` | 403 | `POST /auth/login` |
| `invalid_refresh_token` | 401 | `POST /auth/refresh` |
| `refresh_token_reused` | 401 | `POST /auth/refresh` |
| `invalid_search_query` | 422 | `GET /species` |
| `species_not_found` | 404 | `GET /species/{species_id}` |
| `unsupported_content_type` | 422 | `POST /media/uploads` |
| `upload_too_large` | 422 | `POST /media/uploads` (`max_bytes` alanıyla) |
| `media_not_found` | 404 | `POST /observations` |
| `upload_missing`, `upload_invalid` | 422 | `POST /observations` (yükleme onayı) |
| `upload_changed` | 409 | `POST /observations` (yükleme onayı) |
| `media_already_used` | 409 | `POST /observations` |
| `invalid_observed_at`, `unknown_category`, `unknown_species`, `species_category_mismatch` | 422 | `POST /observations` |
| `observation_not_found` | 404 | `GET`/`DELETE /observations/{observation_id}`, `/review/observations/...` |
| `own_observation` | 403 | `/review/observations/...` |
| `not_reviewable`, `stale_version` | 409 | `POST /review/observations/{observation_id}/decision` |
| `species_required`, `unknown_species`, `species_outside_specialty` | 422 | `POST /review/observations/{observation_id}/decision` |
| `user_not_found` | 404 | `GET /users/{user_id}/journal`, `.../journal/summary`, `GET /users/{user_id}/badges` (kullanıcı yok veya çağıran göremiyor) |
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
| `invalid_schedule` | 422 | Yarışma, duyuru ve etkinlik oluşturma ve güncelleme; bitişi geçmiş yarışmayı yayımlama |
| `invalid_region` | 422 | `POST`/`PATCH /admin/contests` |
| `unknown_category` | 422 | `POST /observations`, `POST`/`PATCH /admin/contests` |
| `unknown_badge` | 422 | `POST`/`PATCH /admin/contests` |
| `observation_not_eligible` | 422 | Yarışma ve etkinlik kapağı, etkinlik galerisi |
| `unknown_contest`, `unknown_event` | 422 | Duyuru ve etkinlik oluşturma ve güncelleme |
| `announcement_not_found` | 404 | `/admin/announcements/{announcement_id}...` |
| `event_not_found` | 404 | `GET /events/{slug}` (taslak ve iptal dahil), `/admin/events/{event_id}...` |
| `event_status_conflict` | 409 | `POST /admin/events/{event_id}/publish`, `.../cancel`, `.../complete` |

Yalnızca servis katmanından (API dışı çağıranlar) ulaşılabilen kodlar:
`invalid_coordinates`, `purpose_not_allowed`, `media_not_ready`,
`media_changed`, `rejection_reason_required`, `category_not_found` (CLI 3 ile
çıkar), `species_exists`, `invalid_reference_image`, `reference_media_taken`,
`unknown_media`.
