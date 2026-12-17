# Circuif API Referansı

Bu doküman Faz 2'de yazılan HTTP uç noktalarını, Celery görevlerini ve alan
olayları kataloğunu anlatır. Kaynak her zaman koddur: uç noktalar
`backend/app/modules/<modül>/router.py` (inceleme için `review_router.py`),
istek ve yanıt şemaları `schemas.py` dosyalarındadır. Çalışan bir API'de aynı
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
7. [Celery görevleri](#7-celery-görevleri)
8. [Alan olayları kataloğu](#8-alan-olayları-kataloğu)
9. [Operasyon komutları](#9-operasyon-komutları)
10. [Hata kodları dizini](#10-hata-kodları-dizini)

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
- 1 KiB üstü yanıtlar istemci desteklerse GZip ile sıkıştırılır.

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

İsteğe bağlı kimlik doğrulayan uç noktada (`GET /observations/{observation_id}`)
başlığın hiç gönderilmemesi anonim istek demektir; gönderilmiş ama geçersiz bir
başlık her zaman 401'dir, sessizce anonime düşmez.

Her doğrulanmış istek hesabın güncel `{role, status, token_version}` değerini
Redis'teki `auth:state:<user_id>` önbelleğinden (en fazla
`CIRCUIF_SECURITY__AUTH_STATE_CACHE_SECONDS`, varsayılan 60 sn) okur. Redis
erişilemezse istek 500 ile başarısız olur: bir token hiçbir zaman denetlenmeden
kabul edilmez ([architecture.md, bölüm 8.3](architecture.md#83-oturum-access-ve-refresh-tokenları)).

Rol ve izinler ([architecture.md, bölüm 8.4](architecture.md#84-yetkilendirme-rbac)):
Faz 2 uç noktalarında kullanılan izinler `observation:submit` (her rol) ve
`observation:review` (yalnızca `expert`) izinleridir.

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
  yansıtılmaz), `weak_password` için `issues`, `rate_limited` için
  `retry_after`, `upload_too_large` için `max_bytes`.
- Beklenmeyen hatalar iç ayrıntı göstermeden 500 `internal_error` olur.
- Hata yanıtları hiçbir zaman ham koordinat, EXIF veya parola yansıtmaz.

Bütün kodlar [bölüm 10](#10-hata-kodları-dizini)'dadır.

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
| `reasons` | Son hatasız `aggregate` satırındaki inceleme nedenleri ([bölüm 8.3](#83-uzmana-yönlendirme-nedenleri)) |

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
`is_location_sensitive`, `version_id` (yeni değer).

Kararın etkileri (tek işlem): durum, tür, karar veren uzman ve
`verification_method = expert`; hassasiyet anlık görüntüsü (onayda türün
hassasiyeti, retta `true`, fail-closed) ve konumun ham noktadan ve istenen
görünürlükten yeniden genelleştirilmesi; `expert_decision` adımında bir
`verification_logs` satırı; `observation.verified` veya
`observation.rejected` olayı. Commit'ten sonra relay tetiklenir ve fotoğraf
taşınır: doğrulanmış `public` gözlemde public bucket'a, diğer her durumda
özele. Taşıma başarısız olursa karar yine 200 döner, reconcile görevi onarır.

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

## 7. Celery görevleri

Görevler adlarına göre kuyruğa yönlenir (`circuif.<kuyruk>.<görev>`);
istisnalar ad bazında listelenir. Kuyruklar ve teslim garantileri
[architecture.md, bölüm 4.1](architecture.md#41-kuyruklar) ve
[bölüm 6](architecture.md#6-olay-teslim-semantiği)'dadır.

| Görev | Kuyruk | Tetikleyici | Davranış |
| --- | --- | --- | --- |
| `circuif.heartbeat.record` | `heartbeat` | Beat `worker-heartbeat`, `CIRCUIF_BROKER__HEARTBEAT_INTERVAL_SECONDS` (30 sn) | İşçi canlılık zaman damgasını Redis'e yazar |
| `circuif.outbox.relay` | `outbox_relay` | Beat `outbox-relay`, `CIRCUIF_OUTBOX__RELAY_INTERVAL_SECONDS` (2 sn); API ve işçilerin commit sonrası tetikleri | Bekleyen outbox satırlarını aboneliklerine Celery görevi olarak yayınlar. Hiçbir zaman hata vermez (hatalar loglanır, sonraki tik yeniden dener); dead-letter'a düşmez |
| `circuif.outbox.cleanup` | `maintenance` | Beat `outbox-cleanup`, her gün 03:17 UTC | `published_retention_days` (7) günden eski yayınlanmış outbox satırlarını ve `processed_retention_days` (30) günden eski idempotency işaretlerini sınırlı partilerle siler; `dead` satırlar korunur |
| `circuif.maintenance.purge_refresh_tokens` | `maintenance` | Beat `refresh-token-purge`, her gün 03:47 UTC | Süresi 30 günden uzun süre önce dolmuş refresh token'ları sınırlı partilerle (`SKIP LOCKED`) siler |
| `circuif.verification.verify_observation` | `verification` | `observation.submitted` olayının `verification` aboneliği | Doğrulama hattının bir denemesi. Geçici hatada kendini aynı zarfla geri çekilmeli yeniden dener (`max_retries = verification.max_attempts`); bozuk zarf requeue edilmeden reddedilir (dead-letter). Süre sınırları `CIRCUIF_BROKER__TASK_*` ayarlarından |
| `circuif.verification.reconcile` | `maintenance` | Beat `verification-reconcile`, 300 sn'de bir | Takılmış gözlemleri kurtarır, yanlış bucket'taki fotoğrafları onarır. Hiçbir zaman hata vermez; süre bütçesinin bitiminden 10 sn önce yeni iş başlatmaz |

Görev gövdeleri:

- Relay görevi argüman almaz. Relay'in yayınladığı abone görevleri (Faz 2'de
  doğrulama görevi) `kwargs={"envelope": {...}}` alır
  ([bölüm 8.1](#81-zarf)). Bir olayın görev kimliği olay kimliğinden ve
  tüketici adından türetilir (`uuid5(EVENT_NAMESPACE, "<event_id>:<consumer>")`);
  yeniden yayınlanan olay aynı görev kimliğini üretir.
- Asenkron görev gövdeleri `prefork` veya `solo` havuzu ister; `threads`,
  `gevent` ve `eventlet` havuzları reddedilir.
- İşçi açılışında doğrulama adaptörleri (sınıflandırıcı, dış referans,
  içerik denetimi aşamaları) bir kez yüklenir; yüklenemeyen yapılandırma
  işçiyi açılışta durdurur. `staging` ve `production` ortamında sahte (mock)
  adaptör seçiliyse açılışta uyarı loglanır.

## 8. Alan olayları kataloğu

Olaylar `app/events/events.py` içinde tanımlıdır (`EVENT_TYPES`); abonelikler
`app/events/subscriptions.py` içindedir. Olay, durum değişikliğiyle aynı
işlemde `outbox_events` tablosuna yazılır ve relay tarafından yayınlanır
([architecture.md, bölüm 6](architecture.md#6-olay-teslim-semantiği)).

**Payload kuralı (FOG-6, KVKK):** yalnızca kimlikler ve küçük, kişisel
olmayan bilgiler. Koordinat, gizli konumun H3 hücresi, e-posta, ad, kullanıcı
adı, EXIF, IP adresi ve serbest metin (`note`, `comment`) yasaktır; kayıt
fonksiyonu bu adlarda bir alan taşıyan olay sınıfını import anında reddeder.

### 8.1 Zarf

Tüketici görevin aldığı JSON zarfı:

| Alan | Açıklama |
| --- | --- |
| `event_id` | Olay kimliği (UUIDv7, `outbox_events.id`) |
| `event_type`, `event_version` | Ör. `observation.submitted`, `1`; uyumsuz payload değişikliği yeni sürümdür |
| `aggregate_type`, `aggregate_id` | `observation` ve gözlem kimliği |
| `payload` | Olayın alanları |
| `headers` | `correlation_id` (olayı başlatan isteğin `X-Request-ID` değeri) ve `causation_id` (olayı tetikleyen olayın kimliği, varsa) |
| `occurred_at` | Olay zamanı |

Bilinmeyen tür veya sürüm ya da şemaya uymayan payload kalıcı hatadır:
görev mesajı requeue etmeden reddeder ve mesaj `circuif.dead_letter`
kuyruğuna düşer.

### 8.2 Olaylar

Bütün olaylar `observation_id` ve `user_id` (gözlemin sahibi) taşır.

| Olay | Ek payload alanları | Üreten | Abone (tüketici → görev) |
| --- | --- | --- | --- |
| `observation.submitted` | `media_id` | `POST /observations`; outbox satırı temizlenmiş takılı gözlemler için reconcile | `verification` → `circuif.verification.verify_observation` |
| `observation.verified` | `species_id`, `category_code` (doğrulanan türün kategorisi), `verification_method` (`automatic` veya `expert`), `confidence_score` (otomatikte toplam skor; uzman onayında yalnızca onaylanan tür tahminle aynıysa, aksi halde `null`), `is_location_sensitive`, `observed_at`, `verified_at` | Doğrulama hattı, uzman kararı | Faz 2'de yok (ajanda, harita, akış, rozet ve bildirim tüketicileri Faz 3–4) |
| `observation.rejected` | `rejection_reason`, `verification_method` | Doğrulama hattı, uzman kararı | Faz 2'de yok |
| `observation.review_requested` | `category_code` (gözlemin kategorisi), `reasons` | Doğrulama hattı, reconcile (`retries_exhausted`) | Faz 2'de yok |
| `observation.deleted` | `was_verified` | `DELETE /observations/{observation_id}` | Faz 2'de yok |

Abonesi olmayan olaylar da yayınlanmış olarak işaretlenir; sonraki fazların
tüketicileri `SUBSCRIPTIONS` tablosuna eklenir ve `processed_events` ile
idempotent çalışır.

### 8.3 Uzmana yönlendirme nedenleri

`observation.review_requested.reasons` ve `aggregate` satırının
`details.reasons` alanı, uygulanabilen bütün kodları bu sırayla listeler:

| Kod | Anlamı |
| --- | --- |
| `retries_exhausted` | Geçici hatalar deneme bütçesini (`verification.max_attempts`) tüketti |
| `media_unavailable` | Fotoğraf okunamıyor (yeniden denemeyle düzelmez) |
| `no_prediction` | Sınıflandırıcı etkin bir türe çözülen yeterince güvenli bir tahmin vermedi |
| `conflict` | Tahmin edilen tür kullanıcının önerdiği türden farklı |
| `low_confidence` | Toplam skor `verification.auto_verify_threshold` (0,80) altında |
| `duplicate_conflict` | Fotoğrafın kopyası daha sonra gönderilmiş ve zaten kabul edilmiş (doğrulanmış veya incelemede) bir gözlemde |
| `mock_classifier` | `staging`/`production` ortamında sınıflandırıcı sahte adaptör; başka neden yoksa eklenir ve otomatik doğrulamayı engeller |

## 9. Operasyon komutları

`python -m app.cli <komut>` (compose içinde
`docker compose exec api python -m app.cli <komut>`):

| Komut | Açıklama |
| --- | --- |
| `bootstrap-storage [--attempts N] [--delay S]` | Bucket'ları, erişim politikalarını ve `uploads/` yaşam döngüsü kuralını kurar (`init` servisi çalıştırır) |
| `outbox-requeue --dead [--event-type T]` | `dead` outbox satırlarını sıfır denemeyle `pending` yapar; relay sonraki çalışmada yeniden yayınlar |
| `grant-role --email E --role user\|expert\|moderator` | Rolü değiştirir. Değişiklik `token_version` değerini artırır, refresh token'ları `admin` ile iptal eder ve kimlik durumu önbelleğini geçersiz kılar: kullanıcı yeni rolle yeniden giriş yapar. Uzmanlık alanı olmayan bir uzman için uyarı loglar |
| `grant-specialty --email E --category KOD` | Hesaba bir kategoriyi inceleme yetkisi verir (hesap uzman değilse uyarır) |
| `revoke-specialty --email E --category KOD` | Yetkiyi geri alır |

Hesap komutları idempotenttir. Çıkış kodları: 0 başarı (değişiklik gerekmese
de), 1 veritabanı veya Redis hatası, 2 kullanım hatası, 3 bilinmeyen hesap veya
kategori. `outbox-requeue` 0 veya 1 ile çıkar. Loglar e-posta değil kullanıcı
kimliği içerir.

## 10. Hata kodları dizini

| Kod | HTTP | Nerede |
| --- | --- | --- |
| `request_validation_failed` | 422 | Her uç nokta: şema doğrulaması (`errors` alanıyla) |
| `internal_error` | 500 | Beklenmeyen hata (Redis erişilemezken doğrulanmış istekler dahil) |
| `not_found`, `method_not_allowed` | 404, 405 | Bilinmeyen yol veya yöntem |
| `authentication_required` | 401 | Bearer gerektiren uç noktada başlık yok |
| `invalid_token` | 401 | Bozuk, geçersiz veya süresi dolmuş access token |
| `token_revoked` | 401 | İptal edilmiş access token; `GET /auth/me` için hesabı olmayan token |
| `permission_denied` | 403 | Rolün izni yok |
| `rate_limited` | 429 | [Hız sınırları](#15-hız-sınırları) |
| `invalid_cursor` | 422 | Liste uç noktaları |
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

Yalnızca servis katmanından (API dışı çağıranlar) ulaşılabilen kodlar:
`invalid_coordinates`, `purpose_not_allowed`, `media_not_ready`,
`media_changed`, `rejection_reason_required`, `category_not_found` (CLI 3 ile
çıkar), `species_exists`, `invalid_reference_image`, `reference_media_taken`,
`unknown_media`.
