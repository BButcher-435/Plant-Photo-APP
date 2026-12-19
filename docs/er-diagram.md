# Circuif Veri Modeli ve ER Diyagramları

Bu doküman Faz 1'de oluşturulan, Faz 2, Faz 3 ve Faz 4'te genişletilen
veritabanı şemasını anlatır. Diyagramlar ve tablolar doğrudan SQLAlchemy modellerinden
(`Base.metadata`) çıkarılmıştır; şemanın kendisi `backend/alembic/versions/`
altındaki migration'larla kurulur:

| Revizyon | Dosya | İçerik |
| --- | --- | --- |
| 0001 | `20261215_0001_initial_schema.py` | Eklentiler, 38 tablo ve kategori tohumu (Faz 1) |
| 0002 | `20261216_0002_species_media_asset.py` | `species_media.media_id`: referans görselin medya kaydı, `ON DELETE SET NULL` FK ve `uq_species_media_media_id` (Faz 2) |
| 0003 | `20261216_0003_observations_updated_at_index.py` | `ix_observations_updated_at_id`: reconcile görevinin değişiklik sırası sayfaları için, `CREATE INDEX CONCURRENTLY` ile (Faz 2) |
| 0004 | `20261217_0004_phase3_projections.py` | Faz 3 projeksiyonları: `heatmap_contributions` ısı haritası katkı defteri; `journal_entries.visibility` (doğrulanma anındaki içerik görünürlüğü, mevcut kayıtlar gözlemden doldurulur) ve `ix_journal_entries_user_visibility_observed_at`; `contest_participants.last_scored_at` ve eski `(contest_id, score)` liderlik indeksinin yerine `ix_contest_participants_leaderboard`; `ix_observations_user_verified` (önce, `CREATE INDEX CONCURRENTLY` ile); `user_badges.revoked_at` ve `user_badges.revoked_by_id`; varsayılan rozet kataloğunun tohumu |
| 0005 | `20261217_0005_phase4_social_messages_settings.py` | Faz 4: gönderi ve yorumların moderasyon durumu (`posts.status`, `posts.revision`, `posts.edited_at`, `comments.status`), `uq_post_media_media_id`, takiplerin `accepted_at` tutarlılığı ve sayfa indeksleri, şikâyet kuyruğu sütunları (`source`, `priority`, `target_owner_id`, `rule_name`, `action`) ve açık şikâyet tekilliği, üç yeni bildirim türü, `user_profiles.avatar_media_id` ve sayaçların kaynak tablolardan yeniden hesaplanması, mesaj sıra numaraları (`direct_messages.seq`, `dm_conversations.last_seq`), idempotent gönderim (`client_message_id`), sıra numarasıyla okundu işareti ve "benim için temizle" noktası, `dm_sync_states` ve `dm_sync_events` senkronizasyon günlüğü, `users.erased_at`, medya yaşam döngüsü işaretleri (`attached_at`, `original_purged_at`, `objects_purged_at`) ve `support_tickets.response`. Mevcut tablolara eklenen CHECK'ler `NOT VALID` eklenip geri doldurmadan hemen sonra doğrulanır |

> Bu dosya `docs/templates/er-diagram.md.in` şablonundan `make docs` ile
> üretilir; elle düzenlemeyin. Model değiştiğinde şablondaki açıklamaları
> güncelleyip `make docs` çalıştırın, `make docs-check` belgenin modellerle
> tutarlı olduğunu doğrular.

Mimari bağlam (modül sınırları, olay akışı, konum gizliliği, KVKK) için
[architecture.md](architecture.md) dokümanına bakın.

## İçindekiler

1. [Genel bakış](#1-genel-bakış)
2. [Şema konvansiyonları](#2-şema-konvansiyonları)
3. [Diyagram gösterimi](#3-diyagram-gösterimi)
4. [Alan diyagramları](#4-alan-diyagramları)
5. [Tablo kataloğu](#5-tablo-kataloğu)
6. [FK silme politikası](#6-fk-silme-politikası)
7. [Önemli kısıtlar ve indeksler](#7-önemli-kısıtlar-ve-indeksler)
8. [Enum değerleri](#8-enum-değerleri)
9. [Başlangıç verisi ve şema testleri](#9-başlangıç-verisi-ve-şema-testleri)

## 1. Genel bakış

| Özellik | Değer |
| --- | --- |
| Veritabanı | PostgreSQL 16 + PostGIS + pgvector |
| Eklentiler | `postgis` (geometri, GiST), `pg_trgm` (bulanık ad arama), `citext` (büyük/küçük harf duyarsız e-posta ve kullanıcı adı), `vector` (görsel gömmeleri) |
| Tablo sayısı | 41 (12 iş modülünün tabloları + olay altyapısı; 13. modül `feed` tablosuzdur, durumu Redis'tedir) |
| Yabancı anahtar sayısı | 89, hepsinde `ON DELETE` davranışı açıkça belirtilmiş |
| Erişim | SQLAlchemy 2 (async) + asyncpg, migration'lar Alembic |

Her tablo tek bir modülün sahipliğindedir (bkz. [Tablo kataloğu](#5-tablo-kataloğu)).
Modüller arası yabancı anahtarlar yalnızca referans bütünlüğü içindir; modüller
birbirinin tablolarını ORM ilişkisiyle (`relationship()`) bağlamaz ve
birbirinin tablolarıyla JOIN yapmaz.

## 2. Şema konvansiyonları

Konvansiyonlar `backend/app/core/db.py`, `backend/app/core/orm.py` ve
`backend/alembic/env.py` içinde kodlanmıştır.

| Konu | Kural | Gerekçe |
| --- | --- | --- |
| Birincil anahtar | `UUIDPrimaryKeyMixin`: uygulamada üretilen UUIDv7 (`uuid7()`). Bir süreç içinde kesin artandır (RFC 9562 yöntem 3: milisaniyenin kesri `rand_a` alanındadır; saat ilerlememişse ya da geri gitmişse önceki değere rastgele, pozitif bir adım eklenir). Bağlantı tablolarında bileşik PK (ör. `likes`, `follows`) | Zamana göre sıralı anahtar B-tree eklemelerini sona yığar ve imleç (cursor) sayfalamada eşitlik bozucudur. Farklı süreçlerin kimlikleri yalnızca milisaniye hassasiyetinde sıralıdır; sıranın verinin parçası olduğu yerde açık bir sıra sütunu kullanılır (`verification_logs.seq`) |
| Zaman | Tüm zaman damgaları `timestamptz`, oturum saat dilimi UTC. `created_at`/`updated_at` sunucu tarafında `now()` | Saat dilimi karışıklığını önler |
| Sunucu değerleri | Her eşleme `eager_defaults=True` kullanır: `updated_at`, hesaplanan sütunlar (ör. `species_encyclopedia.is_location_sensitive`) ve sunucu varsayılanları INSERT/UPDATE sırasında `RETURNING` ile geri okunur. Kendi `__mapper_args__` değerini tanımlayan model bunu `{**Base.__mapper_args__, ...}` ile birleştirir | `AsyncSession` örtük G/Ç'ye izin vermez; bu değerler `refresh()` gerekmeden okunur, `MissingGreenlet` hatası oluşmaz |
| Yumuşak silme | `SoftDeleteMixin`: `deleted_at` (gözlem, medya, gönderi, yorum, mesaj) | Moderasyon ve geçmiş görünümü için satır korunur |
| Enum | `str_enum()`: `VARCHAR(32)` + `CHECK` (`ck_<tablo>_<sütun>`) | Yeni değer eklemek bir kısıt değişimidir; PostgreSQL native enum'larının `ALTER TYPE` kısıtlarından kaçınılır |
| Geometri | SRID 4326 (WGS84); GiST indeksleri `gist_index()` ile açıkça adlandırılır | Adlandırma konvansiyonuna uyan, kararlı migration farkları |
| H3 hücreleri | Saklanan her H3 indeksi bildirilen çözünürlüğüne CHECK ile bağlıdır (`h3_cell_at_resolution_sql()`, bkz. [bölüm 7.8](#78-h3-hücre-kısıtı)). Hassas kayıtlarda çözünürlük en fazla 6'dır (`MAX_SENSITIVE_H3_RESOLUTION`) | Daha ince çözünürlükte hesaplanmış bir hücre, daha kaba bir çözünürlük adı altında saklanamaz; gizlilik sınırı yapılandırmadan bağımsız olarak veritabanında korunur |
| Hassas sütun | `sensitive_column()`: deferred + raiseload + `info["sensitive"]`. Yalnızca `observations.raw_location`, `observations.altitude_m` ve `media_assets.exif` | Varsayılan biçimde yüklenen nesnede değer bulunmaz ve erişim hata verir; değeri okumak için sorguda açıkça `undefer()` gerekir, böylece örtük yükleme yoluyla serileştirilemez (FOG-6). Açık sorgular (`select(Observation.raw_location)`, `undefer()`) bu korumanın dışındadır; ikinci koruma şema düzeyindedir: yanıt modelleri `PublicSchema`'dan türer ve bu adları taşıyamaz (bkz. [yapısal korumalar](architecture.md#72-yapısal-korumalar)) |
| JSONB ve ARRAY | NOT NULL JSONB sütunlarının varsayılanı `'{}'::jsonb`. Değerler değiştirilemez kabul edilir: değiştirmek için yeni bir değer atanır. `dict[str, Any]` JSONB sütunları ayrıca `MutableDict` ile üst düzey anahtar değişikliklerini izler; iç içe değişiklikler ve ARRAY değerlerinin yerinde değişiklikleri izlenmez (yeni değer atanır ya da `flag_modified(nesne, "sütun")` çağrılır) | Uygulama `None` kontrolü yapmak zorunda kalmaz; yerinde yapılan bir değişiklik commit sırasında sessizce kaybolmaz |
| Hata metinleri | Motor `hide_parameters=True` ile kurulur; `handle_error` kancası sürücü hatalarından PostgreSQL DETAIL/HINT alanlarını siler | Bağlı parametreler ve `Failing row contains (...)` ayrıntısı ham koordinat içerebilir; loglara, Celery sonuçlarına ve hata sütunlarına ulaşmaz (bkz. [hata ve log gizliliği](architecture.md#86-hata-ve-log-gizliliği)) |
| Adlandırma | `pk_<tablo>`, `fk_<tablo>_<sütun>_<hedef>`, `uq_<tablo>_<sütunlar>`, `ck_<tablo>_<ad>`, `ix_<tablo>_<...>`; en fazla 63 bayt | Deterministik adlar; Alembic autogenerate gereksiz fark üretmez |
| Yabancı anahtar | Her FK `ondelete` belirtir; her FK sütunu bir indeksin öncü sütunudur | Silme davranışı bilinçli seçilir; CASCADE/RESTRICT kontrolleri tam tablo taraması yapmaz |
| ORM ilişkisi | Yalnızca modül içinde ve `lazy="raise"` | N+1 sorguları ve modüller arası bağ oluşmaz |
| Eşzamanlılık | `observations.version_id` ile iyimser kilit | İki uzmanın aynı gözlemi aynı anda karara bağlaması tespit edilir |
| Migration | Alembic `lock_timeout = 5 sn` (`DEFAULT_LOCK_TIMEOUT_MS`; `-x lock_timeout_ms=N` ile değiştirilir, 0 kapatır) ile ve `statement_timeout` olmadan çalışır. Büyük, canlı tablolarda indeks `op.get_context().autocommit_block()` içinde `CREATE INDEX CONCURRENTLY` ile kurulur. Uygulama ve işçiler `DatabaseSettings.lock_timeout_ms` değerini kullanır (varsayılan 0, sınırsız) | Uzun süren bir işlemin arkasında kilit bekleyen DDL, tablodaki sonraki bütün sorguları bloke etmez; migration hızla hata verir ve engel kalkınca `make migrate` ile yeniden çalıştırılır |

## 3. Diyagram gösterimi

- `PK` birincil anahtar, `FK` yabancı anahtar, `UK` tek sütunlu benzersizlik.
  Çok sütunlu benzersizlikler [bölüm 7.2](#72-benzersizlik-ve-idempotency)'de listelenir.
- `||--o{` bire-çok, `||--o|` bire-bir (FK aynı zamanda PK ya da UK),
  `|o--o{` FK sütunu NULL olabilir. İlişki etiketi FK sütununun adıdır.
- Tür adları sadeleştirilmiştir (`varchar` uzunlukları yazılmaz). Enum sütunları
  `varchar` olarak gösterilir, açıklamada enum sınıfının adı yer alır; değerler
  [bölüm 8](#8-enum-değerleri)'dedir.
- Yer kazanmak için `created_at` ve `updated_at` sütunları gösterilmez.
- Başka bir alanda ayrıntılandırılan tablolar (ör. `users`) yalnızca adıyla görünür.

## 4. Alan diyagramları

### 4.1 Kimlik ve ayarlar (`auth`, `settings`)

```mermaid
erDiagram
  users {
    uuid id PK
    citext email UK "anonimleştirmede NULL"
    text password_hash
    varchar role "enum UserRole"
    varchar status "enum UserStatus"
    int token_version "JWT ver claim"
    timestamptz email_verified_at
    timestamptz last_login_at
    timestamptz frozen_at
    timestamptz deleted_at
    timestamptz erased_at "silinen hesabın veri temizliği tamamlandı"
  }
  user_profiles {
    uuid user_id PK, FK
    citext username UK
    varchar display_name
    varchar bio
    varchar avatar_key
    varchar location_label
    int follower_count
    int following_count
    int post_count
    int observation_count
    int species_count
    uuid avatar_media_id FK "avatarın medya kaydı, türev anahtarında sahip yok"
  }
  refresh_tokens {
    uuid id PK
    uuid user_id FK
    uuid family_id "rotasyon ailesi"
    varchar token_hash UK "HMAC-SHA256 (pepper)"
    timestamptz issued_at
    timestamptz expires_at
    timestamptz last_used_at
    timestamptz revoked_at
    varchar revoked_reason "enum RefreshTokenRevokeReason"
    uuid replaced_by_id FK
    varchar user_agent
    inet ip_address
  }
  expert_specialties {
    uuid user_id PK, FK
    varchar category_code PK, FK
    timestamptz granted_at
    uuid granted_by_id FK
  }
  user_settings {
    uuid user_id PK, FK
    varchar profile_visibility "enum ProfileVisibility"
    varchar location_precision "enum LocationVisibility"
    varchar messages_from "enum MessagePermission"
    bool show_in_leaderboards
    bool show_journal_publicly
    jsonb notification_preferences
    varchar language
    varchar theme "enum ThemePreference"
  }
  support_tickets {
    uuid id PK
    uuid user_id FK
    varchar category "enum SupportCategory"
    varchar subject
    text body
    varchar status "enum TicketStatus"
    uuid handled_by_id FK
    timestamptz resolved_at
    varchar response "moderatörün yanıtı"
    timestamptz responded_at "yanıt zamanı, response ile birlikte"
  }
  media_assets |o--o{ user_profiles : "avatar_media_id"
  users ||--o| user_profiles : "user_id"
  refresh_tokens |o--o{ refresh_tokens : "replaced_by_id"
  users ||--o{ refresh_tokens : "user_id"
  taxon_categories ||--o{ expert_specialties : "category_code"
  users |o--o{ expert_specialties : "granted_by_id"
  users ||--o{ expert_specialties : "user_id"
  users ||--o| user_settings : "user_id"
  users |o--o{ support_tickets : "handled_by_id"
  users ||--o{ support_tickets : "user_id"
```

- `users` yalnızca kimlik bilgisi ve yetki durumunu tutar; herkese açık profil
  `user_profiles`, tercihler `user_settings` tablosundadır.
- Silinen hesap bir tombstone satırıdır: `status = 'deleted'` iken `email` ve
  `password_hash` NULL olmak zorundadır (bkz. [KVKK kararı](architecture.md#adr-04-hesap-silme-kvkk-anonimleştirmesi)).
- Refresh token'lar katı rotasyonla kullanılır (Faz 2, `auth` modülü): her
  yenileme token'ı `rotated` olarak iptal eder ve aynı `family_id` içinde
  yenisini üretir (`replaced_by_id`). `rotated` bir token'ın yeniden sunulması
  ailenin bütün canlı token'larını `reuse_detected` ile iptal ettirir. Her
  giriş yeni bir aile başlatır; süresi 30 günden uzun süre önce dolmuş
  token'lar her gün silinir (bkz.
  [oturum](architecture.md#83-oturum-access-ve-refresh-tokenları)).
- `users.token_version` her doğrulanmış istekte token'ın `ver` talebiyle
  karşılaştırılır; tüm oturumlardan çıkış, rol ve hesap durumu değişikliği
  değeri artırır.
- `expert_specialties` uzmanın inceleme kapsamını belirler: uzman kategorisi
  bu tablodaki kodlardan biri olan veya kategorisi olmayan gözlemleri görür.
- Hesap silme iki aşamalıdır (Faz 4, [ADR-04](architecture.md#adr-04-hesap-silme-kvkk-anonimleştirmesi)):
  istek işlemi `users` satırını tombstone'a çevirir, verinin temizliği arka
  planda tamamlanınca `users.erased_at` yazılır. `erased_at` yalnızca
  silinmiş hesapta dolu olabilir (`ck_users_erased_only_when_deleted`);
  `ix_users_pending_erasure` saatlik süpürme görevinin temizliği bitmemiş
  hesapları bulduğu kısmi indekstir.
- `user_profiles.avatar_media_id` avatarın `media_assets` kaydıdır
  (`ON DELETE SET NULL`); `avatar_key` herkese açık küçük resim türevinin
  anahtarıdır. Avatarı değiştirmek önceki kaydı atar, nesneleri hemen silinir.
  `follower_count`, `following_count` ve `post_count` migration 0005'te
  kaynak tablolardan yeniden hesaplanır ve sosyal yazmalar tarafından aynı
  işlemde güncellenir.
- `support_tickets.response` moderatörün yanıtıdır; `responded_at` ile
  birlikte dolu ya da birlikte NULL'dur (`ck_support_tickets_response_consistent`).

### 4.2 Tür ansiklopedisi, medya, gözlem ve doğrulama (`species`, `media`, `observations`)

```mermaid
erDiagram
  taxon_categories {
    varchar code PK
    varchar name_tr
    varchar name_en
    varchar kind "enum EntityKind"
    varchar icon_key
    smallint sort_order
    bool is_active
  }
  species_encyclopedia {
    uuid id PK
    varchar scientific_name UK
    varchar common_name_tr
    varchar common_name_en
    varchar category_code FK
    varchar taxon_rank "enum TaxonRank"
    varchar kingdom
    varchar phylum
    varchar class_name
    varchar order_name
    varchar family
    varchar genus
    text description
    bool is_endemic
    bool is_protected
    varchar iucn_status "enum IucnStatus"
    varchar endemic_region
    geometry habitat_polygon "MULTIPOLYGON 4326, GiST"
    smallint[] active_months "1-12"
    float8 rarity_score "0-1"
    jsonb external_refs
    bool is_location_sensitive "GENERATED: endemik, korunan veya IUCN VU/EN/CR"
    bool is_active
    uuid created_by_id FK
  }
  species_media {
    uuid id PK
    uuid species_id FK
    varchar object_key
    varchar source_url
    varchar license
    varchar attribution
    bool is_primary
    smallint sort_order
    uuid media_id FK, UK "referans görselin medya kaydı (kopya tespiti)"
  }
  media_assets {
    uuid id PK
    uuid owner_id FK
    varchar purpose "enum MediaPurpose"
    varchar status "enum MediaStatus"
    varchar bucket
    varchar object_key "ingested/ sunucu kopyası"
    varchar content_type
    bigint byte_size
    int width
    int height
    varchar sha256 "birebir kopya tespiti"
    bigint phash "64-bit algısal özet"
    bigint dhash "64-bit fark özeti"
    jsonb variants "türev adı -> bucket ve anahtar"
    jsonb exif "HASSAS: deferred + raiseload"
    timestamptz captured_at
    timestamptz deleted_at
    timestamptz original_purged_at "orijinal silindi, yalnızca EXIF içermeyen türevler kaldı"
    timestamptz objects_purged_at "atılan kaydın nesneleri medya GC ile silindi"
    timestamptz attached_at "gönderi, mesaj veya avatara bağlandı, bağlanmayan atılır"
  }
  media_embeddings {
    uuid media_id PK, FK
    varchar model_version PK
    varchar model_name
    vector embedding "vector(512), sürüm başına kısmi HNSW"
  }
  observations {
    uuid id PK
    uuid user_id FK
    uuid media_id FK, UK
    varchar category_code FK
    uuid user_suggested_species_id FK
    uuid predicted_species_id FK
    uuid species_id FK
    varchar status "enum ObservationStatus"
    float8 confidence_score "0-1"
    varchar rejection_reason "enum RejectionReason"
    uuid duplicate_of_id FK
    geometry raw_location "HASSAS: POINT 4326, deferred + raiseload"
    float8 coordinate_uncertainty_m
    float8 altitude_m "HASSAS: GPS yüksekliği, deferred + raiseload"
    float8 public_altitude_m "yalnızca exact konumda dolu"
    varchar location_source "enum LocationSource"
    bool is_location_sensitive "türün hassasiyetinin anlık görüntüsü"
    varchar requested_location_visibility "enum LocationVisibility, kullanıcının seçimi"
    varchar location_visibility "enum LocationVisibility, uygulanan"
    bigint generalized_grid_id "H3 hücre indeksi (int64)"
    smallint grid_resolution "H3 çözünürlüğü, hassasta en fazla 6"
    geometry public_location "POINT 4326, gizliyse NULL"
    timestamptz observed_at
    varchar note
    varchar visibility "enum ContentVisibility"
    varchar verification_method "enum VerificationMethod"
    uuid verified_by_id FK
    timestamptz verified_at
    int verification_attempts
    text last_verification_error
    int version_id "iyimser kilit"
    timestamptz deleted_at
  }
  verification_logs {
    uuid id PK
    uuid observation_id FK
    smallint attempt
    smallint seq "deneme içindeki adım sırası"
    varchar step "enum VerificationStep"
    varchar rule_name
    varchar rule_version
    varchar outcome "enum StepOutcome"
    float8 score
    float8 weight
    text explanation
    jsonb details
    int duration_ms
    uuid actor_id FK
  }
  taxon_categories ||--o{ species_encyclopedia : "category_code"
  users |o--o{ species_encyclopedia : "created_by_id"
  media_assets |o--o| species_media : "media_id"
  species_encyclopedia ||--o{ species_media : "species_id"
  users |o--o{ media_assets : "owner_id"
  media_assets ||--o{ media_embeddings : "media_id"
  taxon_categories |o--o{ observations : "category_code"
  observations |o--o{ observations : "duplicate_of_id"
  media_assets ||--o| observations : "media_id"
  species_encyclopedia |o--o{ observations : "predicted_species_id"
  species_encyclopedia |o--o{ observations : "species_id"
  users ||--o{ observations : "user_id"
  species_encyclopedia |o--o{ observations : "user_suggested_species_id"
  users |o--o{ observations : "verified_by_id"
  users |o--o{ verification_logs : "actor_id"
  observations ||--o{ verification_logs : "observation_id"
```

- `observations.media_id` benzersizdir: her gözlemin tek bir birincil
  fotoğrafı vardır ve fotoğrafın dosya bilgileri, özetleri (`sha256`, `phash`,
  `dhash`) ve EXIF'i `media_assets` kaydındadır. Kısıt aynı zamanda gözlem
  gönderiminin idempotency hakemidir: aynı yüklemenin eşzamanlı ikinci
  gönderimi bu kısıtta kaybeder ve mevcut gözlemi alır.
- `species_media.media_id` (migration 0002) bir ansiklopedi referans
  görselini `species_reference` amaçlı medya kaydına bağlar; kaydın özetleri
  ve gömmesi sayesinde kopya kuralı ansiklopedi veya internet görsellerinin
  gözlem olarak gönderilmesini yakalar. Sütun NULL olabilir (medya kaydı
  olmadan derlenmiş görseller geçerlidir), FK `ON DELETE SET NULL`'dur (kaydın
  silinmesi yalnızca bağlantıyı kaldırır) ve `uq_species_media_media_id` bir
  medya kaydının en fazla bir referans görsele ait olmasını sağlar;
  benzersizlik indeksi FK'yı da kapsar (bkz.
  [ADR-17](architecture.md#adr-17-tür-referans-görselleri-medya-kaydına-bağlı-species_mediamedia_id)).
- Yükleme onaylandıktan sonra `media_assets.object_key`, orijinalin sunucunun
  yaptığı değişmez `ingested/...` kopyasını gösterir; istemcinin yazabildiği
  `uploads/...` anahtarı hiçbir kontrol veya sunumda kullanılmaz.
  `variants`, her türevi adıyla birlikte bulunduğu bucket ve anahtarla tutar:
  `{"thumb_256": {"bucket": "public", "key": "derived/..."}}`. Herkese açık
  olmayan içeriğin türevleri özel bucket'tadır (bkz.
  [fotoğraflar](architecture.md#76-fotoğraflar-bucketlar-ve-anahtar-alanları)).
- `species_id` doğrulamada kesinleşen türdür; `predicted_species_id` modelin
  ilk tahmini, `user_suggested_species_id` kullanıcının önerisidir.
- Konum sütunları: `requested_location_visibility` kullanıcının seçimi,
  `location_visibility` uygulanan değerdir; uygulanan değer istenenden hiçbir
  zaman daha az gizli olamaz (`exact < generalized < hidden`).
  `is_location_sensitive`, gözlemin atandığı türün hassasiyetinin anlık
  görüntüsüdür: gönderimde önerilen türden (öneri yoksa `true`) yazılır, kesin
  kararda yalnızca `verified` türün değerini alır, ret ve uzman incelemesi
  `true` yazar (fail-closed). `altitude_m`
  ham GPS yüksekliğidir ve hassastır (yükseklik eğrisi, genelleştirilmiş
  hücreyi daraltır); başkalarına gösterilebilen yükseklik `public_altitude_m`
  sütunudur ve yalnızca `exact` konumda doludur.
- `generalized_grid_id` gizli konumlarda da doldurulur (toplama ham noktaya
  hiç ihtiyaç duymasın diye); bu yüzden `location_visibility = 'hidden'` iken
  ne bu değer ne de ondan türetilen bir hücre herkese açık bir yanıta yazılır
  (serileştirici kuralı, tek istisna uzman panelinin çözünürlük 6 bölgesidir).
  Şema yalnızca `public_location` alanını NULL ile korur.
- `verification_logs` hiç güncellenmez; yeniden doğrulama daha yüksek
  `attempt` numarasıyla yeni satırlar ekler. Her satır kuralın adını ve
  sürümünü (`rule_name`, `rule_version`) taşır. Adımların sırası
  `(attempt, seq)`'dir ve benzersizdir: `created_at` bir çalıştırmanın bütün
  satırlarında aynı işlem zamanıdır ve farklı işçilerin kimlikleri sıralı
  değildir. Bir denemenin satırları: kural başına bir satır, `aggregate`
  adımında karar satırı ve (yalnızca fotoğraf işlenemediğinde) bir
  `media_processing` satırı; uzman kararı `expert_decision` adımında,
  denemenin en büyük `seq` değerinin bir fazlasıyla eklenir (`actor_id` =
  uzman). `weight` yalnızca skora katkı veren satırlarda doludur.
- `media_embeddings` anahtarı `(media_id, model_version)` olduğundan yeni bir
  model sürümü arka planda gömme üretirken arama eski sürümü kullanmaya devam
  edebilir. Her sürümün kendi kısmi HNSW indeksi vardır
  ([bölüm 7.4](#74-uzamsal-metin-ve-vektör-indeksleri)).
- Medya yaşam döngüsü işaretleri (migration 0005): `attached_at` gönderi,
  mesaj veya avatar fotoğrafının referans satırıyla aynı işlemde bağlandığı
  andır; bağlanmamış (`attached_at IS NULL`) gönderi, mesaj ve avatar
  medyaları `media.orphan_grace_seconds` sonra atılır
  (`ix_media_assets_unattached`). `original_purged_at` orijinal (`ingested/`)
  nesnenin ve EXIF'in silindiği, yalnızca EXIF'siz türevlerin kaldığı andır;
  bağlanmış ama orijinali henüz silinmemiş medyaları
  `ix_media_assets_original_pending` bulur. `objects_purged_at` atılmış
  (`status = 'deleted'`) bir kaydın nesnelerinin medya GC'si tarafından
  silindiği andır (`ck_media_assets_objects_purged_when_deleted`,
  `ix_media_assets_discarded`). Türev anahtarları sahip kimliği taşımaz:
  `derived/<amaç>/<yyyy>/<mm>/<medya kimliği>/<türev>.<uzantı>`.

### 4.3 Ajanda, harita, rozet ve yarışma/etkinlik

#### Ajanda ve harita (`agenda`, `map`)

```mermaid
erDiagram
  journal_entries {
    uuid id PK
    uuid user_id FK
    uuid observation_id FK, UK
    uuid species_id FK
    varchar category_code FK
    timestamptz observed_at
    bool is_first_of_species
    varchar visibility "enum ContentVisibility, doğrulandığı andaki içerik görünürlüğü"
  }
  heatmap_cells {
    smallint resolution PK
    bigint h3_index PK "H3 hücre indeksi (int64)"
    uuid species_id PK, FK
    smallint month PK "1-12"
    varchar category_code FK
    bool is_sensitive "true ise çözünürlük en fazla 6"
    int observation_count
    timestamptz last_observed_at
  }
  heatmap_contributions {
    uuid observation_id PK, FK "sayım defteri: katkı veren gözlem başına bir satır"
    uuid species_id FK
    varchar category_code FK
    smallint month "observed_at değerinin UTC ayı, 1-12"
    bigint cell_r4 "saklanan hücrenin çözünürlük 4 atası (int64)"
    bigint cell_r5 "çözünürlük 5 atası, saklanan hücre daha kabaysa NULL"
    bigint cell_r6 "çözünürlük 6 atası, saklanan hücre daha kabaysa NULL"
    bool is_sensitive "sayıldığı andaki konum hassasiyeti"
    timestamptz observed_at
  }
  taxon_categories ||--o{ journal_entries : "category_code"
  observations ||--o| journal_entries : "observation_id"
  species_encyclopedia ||--o{ journal_entries : "species_id"
  users ||--o{ journal_entries : "user_id"
  taxon_categories ||--o{ heatmap_cells : "category_code"
  species_encyclopedia ||--o{ heatmap_cells : "species_id"
  taxon_categories ||--o{ heatmap_contributions : "category_code"
  observations ||--o| heatmap_contributions : "observation_id"
  species_encyclopedia ||--o{ heatmap_contributions : "species_id"
```

- `journal_entries` doğrulanmış gözlemlerin projeksiyonudur (Faz 3, `agenda`
  tüketicisi); `observation_id` benzersiz olduğu için aynı olayın tekrar
  teslimi ikinci bir kayıt oluşturamaz. Tür ve kategori taksonomik gruplama
  için, `visibility` (migration 0004) gözlemin doğrulandığı andaki içerik
  görünürlüğü olarak kopyalanır; başka kullanıcıların ajanda görünümü buna göre
  süzülür (`ix_journal_entries_user_visibility_observed_at`).
  `is_first_of_species` kullanıcı ve tür başına en erken kaydı (`observed_at`,
  eşitlikte `observation_id`) işaretler ve her ekleme ve silmede bir danışma
  kilidi altında yeniden seçilir (`uq_journal_entries_first_species`).
- `heatmap_contributions` (migration 0004) ısı haritasının katkı defteridir:
  ısı haritasını besleyen her gözlem (doğrulanmış, silinmemiş, içerik
  görünürlüğü `public`, konumu gizli olmayan, türü bilinen) için bir satır.
  `cell_r4`, `cell_r5` ve `cell_r6` genelleştirilmiş hücrenin
  (`observations.generalized_grid_id`) atalarıdır; saklanan hücre daha kabaysa
  ince sütunlar NULL'dur ve `cell_r6` ancak `cell_r5` doluysa dolu olabilir.
  Ham koordinat içermez.
- `heatmap_cells` ham koordinat içermez ve artırılmaz: bir satır kendi
  `(species_id, month, cell_r4)` grubunun katkılarından, gruba anahtarlı bir
  danışma kilidi altında yeniden hesaplanır; birincil anahtar
  `(resolution, h3_index, species_id, month)` olduğundan yazım
  `INSERT ... ON CONFLICT DO UPDATE` ile yapılır, katkısı kalmayan satır
  silinir. Hassas türlerin satırları (`is_sensitive`) yalnızca çözünürlük 6
  veya daha kaba hücrelerde var olabilir; toplama işi nasıl yapılandırılırsa
  yapılandırılsın CHECK kısıtı daha ince hücreyi reddeder (bkz.
  [ısı haritası](architecture.md#510-harita-ve-ısı-haritası)).

#### Rozet, yarışma, duyuru ve etkinlik (`badges`, `contests`)

```mermaid
erDiagram
  badges {
    uuid id PK
    varchar code UK
    varchar name_tr
    varchar name_en
    text description_tr
    text description_en
    varchar icon_key
    varchar tier "enum BadgeTier"
    varchar rule_type "kural motoru strateji anahtarı"
    jsonb rule_params
    bool is_repeatable
    bool is_active
    smallint sort_order
  }
  user_badges {
    uuid id PK
    uuid user_id FK
    uuid badge_id FK
    varchar context_key "tekrarlanabilir rozet ayırıcı"
    uuid contest_id FK
    uuid source_event_id "tetikleyen olay, FK yok"
    timestamptz awarded_at
    timestamptz revoked_at "moderatör geri alması, satır korunur ve yeniden verilmez"
    uuid revoked_by_id FK "geri alan moderatör"
  }
  contests {
    uuid id PK
    varchar slug UK
    varchar title
    text description
    text rules_text
    varchar scoring_rule "enum ContestScoring"
    varchar region_name
    geometry region "MULTIPOLYGON 4326, GiST"
    bool endemic_only
    timestamptz starts_at
    timestamptz ends_at
    varchar status "enum ContestStatus"
    uuid prize_badge_id FK
    uuid cover_media_id FK
    int max_entries_per_user
    uuid created_by_id FK
    timestamptz finalized_at
  }
  contest_categories {
    uuid contest_id PK, FK
    varchar category_code PK, FK
  }
  contest_participants {
    uuid contest_id PK, FK
    uuid user_id PK, FK
    timestamptz joined_at
    float8 score
    int entry_count
    int final_rank
    bool is_winner
    timestamptz last_scored_at "puan getiren son katılımın zamanı, eşitlik bozucu"
  }
  contest_entries {
    uuid id PK
    uuid contest_id FK
    uuid user_id FK
    uuid observation_id FK
    uuid species_id FK
    float8 points
    varchar status "enum EntryStatus"
  }
  announcements {
    uuid id PK
    varchar title
    text body
    varchar kind "enum AnnouncementKind"
    uuid contest_id FK
    uuid event_id FK
    bool is_pinned
    timestamptz published_at
    timestamptz expires_at
    uuid created_by_id FK
  }
  events {
    uuid id PK
    varchar slug UK
    varchar title
    text description
    varchar kind "enum EventKind"
    varchar status "enum EventStatus"
    timestamptz starts_at
    timestamptz ends_at
    varchar location_name
    geometry location "POINT 4326, herkese açık buluşma noktası"
    uuid contest_id FK
    uuid cover_media_id FK
    jsonb winners_summary
    uuid created_by_id FK
  }
  event_media {
    uuid event_id PK, FK
    uuid media_id PK, FK
    smallint position
    varchar caption
  }
  badges ||--o{ user_badges : "badge_id"
  contests |o--o{ user_badges : "contest_id"
  users |o--o{ user_badges : "revoked_by_id"
  users ||--o{ user_badges : "user_id"
  media_assets |o--o{ contests : "cover_media_id"
  users |o--o{ contests : "created_by_id"
  badges |o--o{ contests : "prize_badge_id"
  taxon_categories ||--o{ contest_categories : "category_code"
  contests ||--o{ contest_categories : "contest_id"
  contests ||--o{ contest_participants : "contest_id"
  users ||--o{ contest_participants : "user_id"
  contest_participants ||--o{ contest_entries : "(contest_id, user_id)"
  observations ||--o{ contest_entries : "observation_id"
  species_encyclopedia ||--o{ contest_entries : "species_id"
  contests |o--o{ announcements : "contest_id"
  users |o--o{ announcements : "created_by_id"
  events |o--o{ announcements : "event_id"
  contests |o--o{ events : "contest_id"
  media_assets |o--o{ events : "cover_media_id"
  users |o--o{ events : "created_by_id"
  events ||--o{ event_media : "event_id"
  media_assets ||--o{ event_media : "media_id"
```

- Bir yarışmanın fotoğraf kategorisi kısıtı `contest_categories` bağlantı
  tablosundadır; satır yoksa yarışma bütün kategorilere açıktır. Dizi sütunu
  yerine tablo kullanıldığı için kodlar gerçek yabancı anahtardır: bilinmeyen
  kod reddedilir, yeniden adlandırılan kod `ON UPDATE CASCADE` ile yayılır.
- `contest_entries` katılımı bileşik FK ile `contest_participants (contest_id, user_id)`
  satırına bağlar: yarışmaya katılmamış bir kullanıcının girdisi olamaz.
  Girdi durumu (`counted`, `disqualified`) ve puanı her değişiklikte
  katılımcının bütün girdilerinden yeniden hesaplanır.
- Sıralama puanı `contest_participants.score` üzerinde tutulur;
  `contest_participants.last_scored_at` (migration 0004) puan getiren son
  girdinin zamanıdır ve eşitlik bozucudur. Liderlik tablosu
  `ix_contest_participants_leaderboard` (`contest_id, score DESC,
  last_scored_at, user_id`) üzerinde tek bir indeks taramasıdır; sonuçlandırma
  `final_rank` ve `is_winner` sütunlarını yazar (bkz.
  [yarışmalar](architecture.md#514-yarışmalar)).
- `user_badges` bir rozetin verilişidir; `context_key` tekrarlanabilir
  rozetlerin ayırıcısıdır (ör. yarışma kimliği, tek seferlik rozette `''`).
  Moderatör geri alması (migration 0004) satırı silmez, `revoked_at` ve
  `revoked_by_id` yazar (`ck_user_badges_revoker_has_revocation`): benzersizlik
  kısıtı ödülün yeniden verilmesini engellemeye devam eder.
- `badges` satırları veridir (`rule_type` + `rule_params`); varsayılan katalog
  migration 0004 ile tohumlanır ([bölüm 9](#9-başlangıç-verisi-ve-şema-testleri)).
- `events` tablosu topluluk etkinlikleridir (alan gezisi, atölye, bioblitz…);
  alan olaylarıyla (domain event) ilgisi yoktur, onlar `outbox_events` içindedir.

### 4.4 Sosyal, mesajlaşma ve bildirim (`social`, `messages`, `notifications`)

#### Sosyal

```mermaid
erDiagram
  follows {
    uuid follower_id PK, FK
    uuid followee_id PK, FK
    varchar status "enum FollowStatus"
    timestamptz accepted_at "yalnızca kabul edilmiş takipte dolu"
  }
  posts {
    uuid id PK
    uuid author_id FK
    varchar kind "enum PostKind"
    uuid observation_id FK
    varchar body
    varchar visibility "enum ContentVisibility"
    int like_count
    int comment_count
    int bookmark_count
    bool is_feed_eligible
    timestamptz deleted_at
    varchar status "enum ContentStatus, is_feed_eligible ile birlikte (CHECK)"
    varchar moderation_reason "yalnızca yayında olmayan gönderide dolu"
    bigint revision "durum, görünürlük veya silmede artar, akış özeti koruması"
    timestamptz edited_at "son metin düzenlemesi"
  }
  post_media {
    uuid post_id PK, FK
    uuid media_id PK, FK, UK
    smallint position
  }
  likes {
    uuid user_id PK, FK
    uuid post_id PK, FK
  }
  comments {
    uuid id PK
    uuid post_id FK
    uuid author_id FK
    uuid parent_id FK
    varchar body
    timestamptz deleted_at
    varchar status "enum ContentStatus"
    varchar moderation_reason "yalnızca yayında olmayan yorumda dolu"
  }
  bookmarks {
    uuid id PK
    uuid user_id FK
    uuid post_id FK
    uuid species_id FK
  }
  user_blocks {
    uuid blocker_id PK, FK
    uuid blocked_id PK, FK
  }
  moderation_reports {
    uuid id PK
    uuid reporter_id FK
    varchar target_type "enum ReportTargetType"
    uuid target_id "polimorfik, FK yok"
    varchar reason "enum ReportReason"
    varchar details
    varchar status "enum ReportStatus"
    uuid handled_by_id FK
    timestamptz handled_at
    varchar resolution_note
    varchar source "enum ReportSource, kullanıcı veya moderasyon hattı"
    smallint priority "0 en acil (hassas konum), 3 en düşük"
    uuid target_owner_id FK "bildirilen içeriğin sahibi"
    varchar rule_name "sistem bildirimini açan kural"
    varchar action "enum ModerationAction, çözüm kararı"
  }
  users ||--o{ follows : "followee_id"
  users ||--o{ follows : "follower_id"
  users ||--o{ posts : "author_id"
  observations |o--o{ posts : "observation_id"
  media_assets ||--o| post_media : "media_id"
  posts ||--o{ post_media : "post_id"
  posts ||--o{ likes : "post_id"
  users ||--o{ likes : "user_id"
  users ||--o{ comments : "author_id"
  comments |o--o{ comments : "parent_id"
  posts ||--o{ comments : "post_id"
  posts |o--o{ bookmarks : "post_id"
  species_encyclopedia |o--o{ bookmarks : "species_id"
  users ||--o{ bookmarks : "user_id"
  users ||--o{ user_blocks : "blocked_id"
  users ||--o{ user_blocks : "blocker_id"
  users |o--o{ moderation_reports : "handled_by_id"
  users |o--o{ moderation_reports : "reporter_id"
  users |o--o{ moderation_reports : "target_owner_id"
```

- `bookmarks` hem gönderi hem tür kaydedebilir; `num_nonnulls(post_id, species_id) = 1`
  kısıtı her satırda tam bir hedef olmasını sağlar. Kaydedilenler listesi
  `ix_bookmarks_user_saved_page` ile `(created_at, id)` azalan sırada sayfalanır.
- Gönderi türleri: `observation` (gözlem paylaşımı, Faz 3), `photo` (1-4
  fotoğraf, isteğe bağlı açıklama) ve `note` (yalnızca metin). Fotoğraf ve not
  gönderisi konum taşımaz. `posts.status` moderasyon durumudur (`published`,
  `held`, `removed`); `is_feed_eligible` her zaman `status = 'published'`
  değerine eşittir (`ck_posts_feed_eligible_status`) ve
  `moderation_reason` yalnızca yayımlanmamış gönderide dolu olabilir.
  `revision` durum, görünürlük veya silme değişikliğinde artar; Redis'teki
  akış hash'i bu değerle korunur, eski bir olay daha yeni bir durumu ezemez.
  `edited_at` yalnızca yazar gövdeyi değiştirdiğinde yazılır.
- `uq_post_media_media_id`: bir medya kaydı en fazla bir gönderiye aittir
  (fotoğraf gönderisinin idempotency hakemi; eşzamanlı iki gönderimden biri
  bu kısıtta kaybeder).
- Yorumlar iki seviyelidir: `parent_id` yalnızca bir üst düzey yoruma
  işaret edebilir (yanıta yanıt servis tarafından 422 ile reddedilir), yorum
  kendi üstü olamaz (`ck_comments_not_own_parent`). `comments.status` ve
  `moderation_reason` gönderilerle aynı kuralları taşır.
- `follows.accepted_at` yalnızca kabul edilmiş takipte doludur
  (`ck_follows_accepted_at_status`); takipçi, takip edilen ve istek listeleri
  kendi kısmi sayfa indeksleriyle okunur. `ix_follows_followee_status_follower`
  fan-out'un keyset taramasını, sınırlı sayımları ve toplu istek kabulünü
  karşılar.
- `moderation_reports.target_id` polimorfiktir ve bilinçli olarak FK değildir:
  hedefler farklı modüllerin tablolarındadır ve şikâyet, hedef silindikten sonra
  da denetim izi olarak kalmalıdır. `source` şikâyetin kaynağıdır (`user` veya
  moderasyon hattının dosyaladığı `system`; sistem şikâyetinde `reporter_id`
  NULL, `rule_name` dolu), `priority` 0 (en acil) ile 3 arasıdır,
  `target_owner_id` hedefin sahibidir (`ON DELETE SET NULL`), `action`
  çözüm eylemidir (`dismiss`, `remove_content`, `ban_user`) ve yalnızca
  çözülmüş şikâyette `handled_at` ile birlikte doludur
  (`ck_moderation_reports_resolution`). Bir kullanıcının bir hedef için tek
  açık şikâyeti (`uq_moderation_reports_open_user`), bir hedefin tek açık
  sistem şikâyeti (`uq_moderation_reports_open_system`) olabilir.

#### Mesajlaşma ve bildirim

```mermaid
erDiagram
  dm_conversations {
    uuid id PK
    uuid user_low_id FK
    uuid user_high_id FK
    timestamptz last_message_at
    bigint last_seq "son mesajın sıra numarası"
  }
  dm_participants {
    uuid conversation_id PK, FK
    uuid user_id PK, FK
    timestamptz last_read_at
    int unread_count
    bool is_muted
    bool is_archived
    bigint last_read_seq "okunan son mesajın sırası"
    bigint cleared_through_seq "bu sıraya kadarki mesajlar kullanıcıdan gizli"
    timestamptz accepted_at "konuşmayı açınca veya yanıtlayınca dolar, temizlemede NULL"
    timestamptz last_message_at "gelen kutusu sırası, temizlemede NULL"
  }
  direct_messages {
    uuid id PK
    uuid conversation_id FK
    uuid sender_id FK
    varchar kind "enum MessageKind"
    varchar body
    uuid media_id FK, UK
    uuid observation_id FK
    timestamptz deleted_at
    bigint seq "konuşma içindeki sıra (1, 2, ...)"
    uuid client_message_id "istemcinin verdiği kimlik, idempotent gönderim"
  }
  dm_sync_states {
    uuid user_id PK, FK
    bigint last_seq "kullanıcının senkron günlüğündeki son sıra"
    bigint purged_through_seq "silinmiş günlük öneki"
  }
  dm_sync_events {
    uuid user_id PK, FK
    bigint seq PK "kullanıcı başına boşluksuz, commit sıralı"
    varchar kind "enum SyncEventKind"
    uuid conversation_id "FK yok, yalnızca kimlik"
    uuid message_id "FK yok, yalnızca kimlik"
  }
  notifications {
    uuid id PK
    uuid user_id FK
    varchar kind "enum NotificationKind"
    uuid actor_id FK
    jsonb payload
    varchar dedupe_key "idempotent oluşturma"
    timestamptz read_at
  }
  users ||--o{ dm_conversations : "user_high_id"
  users ||--o{ dm_conversations : "user_low_id"
  dm_conversations ||--o{ dm_participants : "conversation_id"
  users ||--o{ dm_participants : "user_id"
  dm_conversations ||--o{ direct_messages : "conversation_id"
  media_assets |o--o| direct_messages : "media_id"
  observations |o--o{ direct_messages : "observation_id"
  users ||--o{ direct_messages : "sender_id"
  users ||--o| dm_sync_states : "user_id"
  users ||--o{ dm_sync_events : "user_id"
  users |o--o{ notifications : "actor_id"
  users ||--o{ notifications : "user_id"
```

- Sohbet çifti sıralı saklanır (`user_low_id < user_high_id`) ve benzersizdir;
  sohbet açmak yarış koşulu olmayan bir `INSERT ... ON CONFLICT` işlemidir.
- Her mesajın sohbet içinde boşluksuz bir sıra numarası vardır
  (`direct_messages.seq`, `uq_direct_messages_conversation_id_seq`); sohbetin
  son numarası `dm_conversations.last_seq` sütunundadır. Gönderim
  `(sender_id, client_message_id)` ile idempotenttir
  (`uq_direct_messages_sender_id_client_message_id`); bir fotoğraf tek bir
  mesaja aittir (`uq_direct_messages_media_id`, NULL'lar sınırlanmaz).
- `dm_participants` katılımcının sohbet durumunu sıra numarasıyla tutar:
  `last_read_seq` okundu işareti, `cleared_through_seq` "benim için temizle"
  noktasıdır (okundu işareti temizleme noktasının gerisinde kalamaz,
  `ck_dm_participants_read_covers_cleared`). `accepted_at` katılımcının
  sohbette mesaj almayı kabul ettiği andır (sohbeti açmak veya yanıtlamak),
  `last_message_at` gelen kutusunun sırasıdır (`ix_dm_participants_inbox`;
  temizlenmiş ve boş sohbetlerde NULL).
- `dm_sync_events` kullanıcı başına boşluksuz bir senkronizasyon günlüğüdür:
  `(user_id, seq)` anahtarlı `message`, `read` ve `conversation` girdileri.
  WebSocket ve yoklama aynı günlüğü okur. `dm_sync_states` kullanıcının son
  numarasını ve saklama süresi dolup silinen önekin sonunu tutar
  (`0 <= purged_through_seq <= last_seq`); bu önekin gerisindeki bir imleç
  410 `sync_cursor_expired` alır.
- `notifications (user_id, dedupe_key)` benzersizdir; olay tüketicisi aynı
  olayı iki kez işlese de tek bildirim oluşur (Faz 3'te anahtar
  `"<event_id>:<kind>"`; Faz 4'te aktör anahtarlı türler için
  `"<tür>:<parçalar>"`, duyuru yayınında `"announcement:<duyuru kimliği>"`).
  Okunmuş bildirimler saklama süresi dolunca her gece silinir.

### 4.5 Olaylar / outbox (`app/events`)

```mermaid
erDiagram
  outbox_events {
    uuid id PK "event_id (UUIDv7)"
    varchar aggregate_type
    varchar aggregate_id
    varchar event_type
    smallint event_version
    jsonb payload
    jsonb headers
    timestamptz occurred_at
    timestamptz available_at "yeniden deneme zamanı"
    timestamptz published_at
    int attempts
    text last_error
    varchar status "enum OutboxStatus"
  }
  processed_events {
    varchar consumer PK "tüketici adı"
    uuid event_id PK
    timestamptz processed_at
  }
```

- Bu iki tablonun diğer tablolara FK'sı yoktur: `aggregate_type` +
  `aggregate_id` (metin) herhangi bir modülün kaydını gösterebilir ve olay
  kaydı, kaynak satırdan bağımsız olarak saklanır.
- `occurred_at` ve `available_at` varsayılan olarak işlem zamanıdır, yani bir
  işlemin bütün olaylarında aynıdır; o olayları eklendikleri sırada tutan
  `id`'dir (süreç içinde kesin artan UUIDv7). Relay bu yüzden
  `ORDER BY available_at, id` ile yayınlar; farklı işlemlerin olayları
  arasında zaman damgalarının ötesinde bir sıra garantisi yoktur.
- `processed_events` PK'si `(consumer, event_id)` olduğundan bir tüketici aynı
  olayı yalnızca bir kez işlenmiş olarak kaydedebilir (bkz.
  [olay teslim semantiği](architecture.md#6-olay-teslim-semantiği)).

## 5. Tablo kataloğu

| Tablo | Modül | Amaç |
| --- | --- | --- |
| `users` | auth | Hesap: e-posta, Argon2id parola özeti, rol, durum, `token_version`. Silinen hesap tombstone olarak kalır |
| `user_profiles` | auth | Herkese açık profil (1:1): kullanıcı adı, biyografi, avatar (medya kaydı ve türev anahtarı) ve sayaçlar |
| `refresh_tokens` | auth | Opak refresh token'ların HMAC özetleri; rotasyon ailesi ve iptal nedeni |
| `expert_specialties` | auth | Uzmanın doğrulayabileceği kategoriler; inceleme kapsamını belirler |
| `user_settings` | settings | Gizlilik ve tercihler (1:1): profil görünürlüğü, varsayılan konum hassasiyeti, mesaj izni, bildirim tercihleri, dil, tema |
| `support_tickets` | settings | Destek talepleri ve moderatör yanıtı; moderatörler tarafından ele alınır |
| `taxon_categories` | species | Yüklemede seçilen fotoğraf kategorileri (lookup tablosu, migration ile tohumlanır) |
| `species_encyclopedia` | species | Tür ansiklopedisi (tür, kayaç, yer şekli): taksonomi, endemik/koruma/IUCN durumu, yayılış alanı, aktif aylar, nadirlik |
| `species_media` | species | Ansiklopedi kaydının lisans bilgili referans görselleri; isteğe bağlı medya kaydı bağlantısı (kopya tespiti) |
| `media_assets` | media | Yüklenen her ikili dosyanın tek kaydı: bucket ve nesne anahtarı (`ingested/`), durum, boyutlar, özetler, türevler (bucket + anahtar), (hassas) EXIF |
| `media_embeddings` | media | Görsel gömme vektörleri (model sürümü başına, sürüme özel kısmi HNSW indeksiyle), görsel benzerlik araması |
| `observations` | observations | Gözlem: fotoğraf, ham (hassas) ve genelleştirilmiş konum, istenen ve uygulanan konum görünürlüğü, tür hassasiyetinin anlık görüntüsü, zaman, doğrulama durumu ve kararı |
| `verification_logs` | observations | Hibrit doğrulamanın açıklanabilir denetim izi: deneme başına kural başına bir satır, `(attempt, seq)` sırasıyla |
| `journal_entries` | agenda | Kişisel keşif ajandası: doğrulanmış gözlemlerin okuma odaklı projeksiyonu, doğrulanma anındaki içerik görünürlüğüyle |
| `heatmap_cells` | map | H3 hücresi, tür ve ay başına önceden toplanmış doğrulanmış gözlem sayıları; katkı defterinden yeniden hesaplanır |
| `heatmap_contributions` | map | Isı haritası katkı defteri: katkı veren gözlem başına çözünürlük 4, 5 ve 6 hücreleri, ay ve hassasiyet |
| `notifications` | notifications | Uygulama içi bildirimler; olay tüketicileri tarafından üretilir |
| `follows` | social | Takip ilişkisi; gizli profillerde onay bekleyen istek (`pending`) |
| `posts` | social | Akış öğesi: paylaşılan gözlem, fotoğraf veya not; moderasyon durumu, akış revizyonu, beğeni/yorum/kaydetme sayaçları |
| `post_media` | social | Fotoğraf gönderisinin sıralı fotoğrafları (medya kaydı tek gönderiye aittir) |
| `likes` | social | Gönderi beğenileri (bileşik PK beğenmeyi idempotent yapar) |
| `comments` | social | İki seviyeli yorumlar (`parent_id` dolu ise yanıt) ve moderasyon durumu |
| `bookmarks` | social | Kaydedilenler: gönderi veya ansiklopedi türü |
| `user_blocks` | social | Kullanıcı engellemeleri |
| `moderation_reports` | social | Kullanıcı ve sistem şikâyetleri: öncelik, hedef sahibi, moderatör kararı ve eylemi |
| `dm_conversations` | messages | Bire bir sohbet (sıralı kullanıcı çifti) |
| `dm_participants` | messages | Katılımcının sohbet durumu: sıra numaralı okundu işareti ve temizleme noktası, okunmamış sayısı, kabul, gelen kutusu sırası, sessize alma, arşiv |
| `direct_messages` | messages | Mesajlar: metin, görsel veya gözlem kartı; sohbet içi sıra numarası ve istemci mesaj kimliği |
| `dm_sync_states` | messages | Kullanıcı başına senkronizasyon günlüğünün son numarası ve silinen öneki |
| `dm_sync_events` | messages | Kullanıcı başına boşluksuz senkronizasyon günlüğü (WebSocket ve yoklama) |
| `contests` | contests | Süreli gözlem yarışmaları: puanlama kuralı, bölge ve endemik kısıtları, ödül rozeti |
| `contest_categories` | contests | Yarışmanın sınırlı olduğu fotoğraf kategorileri (satır yoksa bütün kategoriler) |
| `contest_participants` | contests | Yarışma katılımı, sıralama puanı, eşitlik bozucu zaman ve son sıra |
| `contest_entries` | contests | Yarışmaya sunulan gözlem ve kazandığı puan |
| `announcements` | contests | Platform duyuruları (`published_at` NULL ise taslak) |
| `events` | contests | Topluluk etkinlikleri ve kazanan özetleri |
| `event_media` | contests | Etkinlik arşiv galerisi |
| `badges` | badges | Rozet tanımları; kural veri olarak tutulur (`rule_type` + `rule_params`) |
| `user_badges` | badges | Kullanıcılara verilen rozetler; moderatör geri alması satırı korur |
| `outbox_events` | events (altyapı) | Transactional outbox: durum değişikliğiyle aynı işlemde yazılan alan olayları ve yayın durumu |
| `processed_events` | events (altyapı) | Tüketici başına işlenmiş olay işaretleri (idempotency) |

## 6. FK silme politikası

Politika, kullanıcının verdiği **KVKK anonimleştirme** kararına dayanır
([ADR-04](architecture.md#adr-04-hesap-silme-kvkk-anonimleştirmesi)): hesap
silindiğinde `users` satırı fiziksel olarak silinmez, kişisel verileri
temizlenmiş bir tombstone'a (`status = 'deleted'`) dönüşür. Silme iki
aşamalıdır. İstek işlemi hesabı hemen tombstone'a çevirir (e-posta ve parola
özeti NULL, profil satırı silinir, kullanıcı adı yeniden kullanılabilir,
bütün token'lar geçersiz) ve `user.deleted` olayını yazar. `account`
tüketicisi bir bekleme süresinden sonra veriyi modül modül, kısa işlemlerde ve
yeniden başlatılabilir biçimde temizler (akış önbelleği, mesajlar, sosyal
veri, bildirimler, ajanda, rozetler, yarışma katılımları, gözlemler, medya,
destek talepleri, oturumlar) ve sonunda `users.erased_at` yazar.
Başkalarının yanıtları ve sohbet geçmişi kaybolmasın diye yorumların ve
gönderilen mesajların bir kısmı içeriksiz, yumuşak silinmiş satır olarak
kalır. Doğrulanmamış (`pending`, `processing`, `expert_review`, `rejected`)
gözlemler medyalarıyla birlikte silinir. Doğrulanmış gözlemler tombstone'a
bağlı, anonim olarak envanterde kalır; bunların orijinal fotoğrafları ve
EXIF'i silinir, yalnızca sahip kimliği taşımayan EXIF'siz türevleri korunur.
Adım adım eylemler ADR-04'teki tablodadır. `users` satırı silinmediği için
aşağıdaki `CASCADE` kuralları bu yolda devreye girmez; yalnızca yönetimsel bir
kalıcı silmede güvenlik ağıdır.

| Politika | Hedef | FK sütunları | Gerekçe |
| --- | --- | --- | --- |
| `RESTRICT` | `users` | `observations.user_id` | Bilimsel veri hesaptan uzun yaşar. Gözlemi olan bir kullanıcı fiziksel olarak silinemez; bu yüzden KVKK yolu anonimleştirmedir |
| `SET NULL` | `users` (aktör / denetim) | `observations.verified_by_id`, `verification_logs.actor_id`, `species_encyclopedia.created_by_id`, `expert_specialties.granted_by_id`, `support_tickets.handled_by_id`, `moderation_reports.reporter_id`, `moderation_reports.handled_by_id`, `moderation_reports.target_owner_id`, `notifications.actor_id`, `contests.created_by_id`, `announcements.created_by_id`, `events.created_by_id`, `user_badges.revoked_by_id` | Kayıt (doğrulama kararı, ansiklopedi girdisi, yarışma, şikâyet, rozet geri alması) kişiden bağımsız anlam taşır; yalnızca "kim" bilgisi kaybolur |
| `CASCADE` | `users` (kişisel / sosyal veri) | `user_profiles.user_id`, `user_settings.user_id`, `refresh_tokens.user_id`, `expert_specialties.user_id`, `support_tickets.user_id`, `media_assets.owner_id`, `journal_entries.user_id`, `notifications.user_id`, `follows.follower_id`, `follows.followee_id`, `posts.author_id`, `likes.user_id`, `comments.author_id`, `bookmarks.user_id`, `user_blocks.blocker_id`, `user_blocks.blocked_id`, `dm_conversations.user_low_id`, `dm_conversations.user_high_id`, `dm_participants.user_id`, `direct_messages.sender_id`, `dm_sync_states.user_id`, `dm_sync_events.user_id`, `contest_participants.user_id`, `user_badges.user_id` | Satır yalnızca o kullanıcı için anlamlıdır. Fiziksel silmede onunla birlikte gider; anonimleştirmede hesap servisi bu veriyi ADR-04'teki tabloya göre kendisi siler veya temizler |
| `RESTRICT` + `ON UPDATE CASCADE` | `taxon_categories` | `species_encyclopedia.category_code`, `observations.category_code`, `journal_entries.category_code`, `heatmap_cells.category_code`, `heatmap_contributions.category_code`, `expert_specialties.category_code`, `contest_categories.category_code` | Kullanımdaki referans verisi silinemez (pasifleştirme için `is_active` vardır); kod yeniden adlandırılırsa değişiklik yayılır (sütunlar indekslidir) |
| `RESTRICT` | Tür, fotoğraf, rozet tanımı | `observations.species_id`, `journal_entries.species_id`, `contest_entries.species_id`, `observations.media_id`, `user_badges.badge_id` | Doğrulanmış bilimsel kaydın türü ve fotoğrafı, verilmiş bir rozetin tanımı silinemez. Tür ve rozet tanımı `is_active` ile pasifleştirilir |
| `SET NULL` | İsteğe bağlı bağlantılar | `observations.predicted_species_id`, `observations.user_suggested_species_id`, `observations.duplicate_of_id`, `species_media.media_id`, `direct_messages.media_id`, `direct_messages.observation_id`, `user_profiles.avatar_media_id`, `refresh_tokens.replaced_by_id`, `contests.prize_badge_id`, `contests.cover_media_id`, `events.contest_id`, `events.cover_media_id`, `announcements.contest_id`, `announcements.event_id`, `user_badges.contest_id` | Hedef silinse de satır anlamlı kalır (ör. fotoğrafı silinen mesaj "içerik artık yok" olarak görünür; medya kaydı silinen referans görsel nesne anahtarıyla kalır, yalnızca kopya tespitine katılmaz) |
| `CASCADE` | Sahip kayıt (bileşim) | `species_media.species_id`, `media_embeddings.media_id`, `verification_logs.observation_id`, `journal_entries.observation_id`, `heatmap_cells.species_id`, `heatmap_contributions.observation_id`, `heatmap_contributions.species_id`, `posts.observation_id`, `post_media.post_id`, `post_media.media_id`, `likes.post_id`, `comments.post_id`, `comments.parent_id`, `bookmarks.post_id`, `bookmarks.species_id`, `dm_participants.conversation_id`, `direct_messages.conversation_id`, `contest_categories.contest_id`, `contest_participants.contest_id`, `contest_entries (contest_id, user_id)`, `contest_entries.observation_id`, `event_media.event_id`, `event_media.media_id` | Çocuk satır sahibi olmadan anlamsızdır |

Kuralların birlikte etkisi: `media_assets.owner_id` `CASCADE` olsa da
`observations.media_id` `RESTRICT` olduğundan bir gözlemin fotoğrafı, gözlem
var oldukça silinemez. `observations.species_id` `RESTRICT` olduğu için
doğrulanmış gözlemi olan bir tür silinemez; dolayısıyla `heatmap_cells.species_id`
ve `heatmap_contributions.species_id` üzerindeki `CASCADE` yalnızca hiç
doğrulanmış gözlemi olmayan türlerde çalışır. `heatmap_contributions.observation_id`
`CASCADE`'dir: bir gözlem fiziksel olarak silinirse katkısı da gider (yumuşak
silmede satırı `map` tüketicisi kaldırır ve sayıları yeniden hesaplar).

## 7. Önemli kısıtlar ve indeksler

### 7.1 CHECK kısıtları

| Kısıt | Kural |
| --- | --- |
| `ck_users_deleted_users_are_anonymized` | `status = 'deleted'` ise `email` ve `password_hash` NULL |
| `ck_users_live_users_have_credentials` | Silinmemiş hesapların e-postası ve parola özeti var |
| `ck_refresh_tokens_revocation_is_consistent` | `revoked_at` ve `revoked_reason` birlikte dolu ya da birlikte NULL |
| `ck_observations_verified_has_species` | `verified` durumdaki gözlemin `species_id` değeri var |
| `ck_observations_rejected_has_reason` | `rejected` durumdaki gözlemin `rejection_reason` değeri var |
| `ck_observations_public_location_matches_visibility` | `location_visibility = 'hidden'` ise ve yalnızca o zaman `public_location` NULL |
| `ck_observations_sensitive_location_generalized` | `is_location_sensitive` ise `location_visibility <> 'exact'` ve `grid_resolution <= 6`: hassas bir gözlem kesin konumla ya da daha ince bir hücreyle saklanamaz |
| `ck_observations_visibility_honours_request` | Uygulanan görünürlük istenenden daha az gizli olamaz (sıra `exact < generalized < hidden`); platform kullanıcının istediğinden fazlasını gizleyebilir, azını asla |
| `ck_observations_public_altitude_only_when_exact` | `public_altitude_m` yalnızca `location_visibility = 'exact'` iken dolu olabilir |
| `ck_observations_grid_resolution_range` | H3 çözünürlüğü 0-15 |
| `ck_observations_grid_id_matches_resolution` | `generalized_grid_id` bir H3 hücresidir ve gömülü çözünürlüğü `grid_resolution` değerine eşittir ([bölüm 7.8](#78-h3-hücre-kısıtı)) |
| `ck_heatmap_cells_h3_index_matches_resolution` | `h3_index` bir H3 hücresidir ve gömülü çözünürlüğü `resolution` değerine eşittir |
| `ck_heatmap_cells_sensitive_resolution_limit` | `is_sensitive` ise `resolution <= 6` |
| `ck_heatmap_contributions_cell_r4_resolution`, `ck_heatmap_contributions_cell_r5_resolution`, `ck_heatmap_contributions_cell_r6_resolution` | `cell_r4`, `cell_r5` ve `cell_r6` sırasıyla çözünürlük 4, 5 ve 6'da bir H3 hücresidir (NULL ince sütunlar kısıtı geçer) |
| `ck_heatmap_contributions_cells_nested` | `cell_r6` ancak `cell_r5` doluysa dolu olabilir |
| `ck_heatmap_contributions_month_range` | Ay 1-12 |
| `ck_user_badges_revoker_has_revocation` | `revoked_by_id` ancak `revoked_at` doluysa dolu olabilir |
| `ck_species_encyclopedia_active_months_valid` | `active_months` yalnızca 1-12 değerlerini içerir |
| `ck_species_encyclopedia_rarity_score_range` | `rarity_score` 0-1 |
| `ck_bookmarks_exactly_one_target` | Kaydedilen öğe ya gönderi ya tür |
| `ck_dm_conversations_ordered_pair` | `user_low_id < user_high_id` |
| `ck_follows_no_self_follow`, `ck_user_blocks_no_self_block` | Kişi kendini takip edemez veya engelleyemez |
| `ck_direct_messages_text_has_body` | Silinmemiş metin mesajının gövdesi var. Görsel/gözlem kartı mesajları bilinçli olarak kısıtlanmaz: ekleri `SET NULL` ile düşebilir |
| `ck_posts_observation_kind_has_observation`, `ck_posts_note_has_body` | Gözlem paylaşımı bir gözleme, not gönderisi bir gövdeye sahip |
| `ck_contests_ends_after_starts`, `ck_events_ends_not_before_starts`, `ck_announcements_expires_after_published` | Zaman aralıkları tutarlı |
| `ck_heatmap_cells_month_range`, `ck_heatmap_cells_resolution_range` | Ay 1-12, çözünürlük 0-15 |
| `ck_user_profiles_username_format` | Kullanıcı adı `^[A-Za-z0-9_.]{3,30}$` |
| `ck_users_erased_only_when_deleted` | `erased_at` yalnızca `status = 'deleted'` iken dolu olabilir |
| `ck_posts_status`, `ck_comments_status` | Moderasyon durumu `published`, `held` veya `removed` |
| `ck_posts_feed_eligible_status` | `is_feed_eligible = (status = 'published')`: akışa yalnızca yayımlanmış gönderi girer |
| `ck_posts_moderation_reason_state`, `ck_comments_moderation_reason_state` | `moderation_reason` yayımlanmış içerikte NULL |
| `ck_comments_not_own_parent` | Yorum kendi üstü olamaz |
| `ck_follows_accepted_at_status` | `accepted_at` tam olarak kabul edilmiş takipte dolu |
| `ck_moderation_reports_source`, `ck_moderation_reports_action` | Şikâyet kaynağı (`user`, `system`) ve çözüm eylemi (`dismiss`, `remove_content`, `ban_user`) |
| `ck_moderation_reports_priority_range` | Öncelik 0-3 |
| `ck_moderation_reports_rule_name_source` | `rule_name` tam olarak sistem şikâyetinde dolu |
| `ck_moderation_reports_system_reporter` | Sistem şikâyetinin şikâyetçisi yoktur |
| `ck_moderation_reports_resolution` | Çözülmüş (`actioned`, `dismissed`) şikâyette ve yalnızca orada `action` ve `handled_at` dolu |
| `ck_dm_participants_read_covers_cleared` | `last_read_seq >= cleared_through_seq` |
| `ck_dm_sync_states_purge_bounds` | `0 <= purged_through_seq <= last_seq` |
| `ck_dm_sync_events_kind`, `ck_dm_sync_events_message_has_id` | Günlük girdisi `message`, `read` veya `conversation`; `message` girdisinin mesaj kimliği var |
| `ck_media_assets_objects_purged_when_deleted` | `objects_purged_at` yalnızca atılmış (`deleted`) kayıtta dolu olabilir |
| `ck_support_tickets_response_consistent` | `response` ve `responded_at` birlikte dolu ya da birlikte NULL |

Hassas kayıtlar için çözünürlük sınırı (6) tek bir sabitten gelir:
`MAX_SENSITIVE_H3_RESOLUTION` (`backend/app/core/geo.py`). Aynı sabit
`CIRCUIF_GEO__SENSITIVE_H3_RESOLUTION` ayarının üst sınırıdır; yapılandırma
değişikliği hassas türler için daha ince hücre yayımlatamaz.

Sayaç ve aralık kısıtları (`*_non_negative`, `*_range`, `*_positive`; ör.
`ck_posts_revision_non_negative`, `ck_direct_messages_seq_positive`,
`ck_dm_conversations_last_seq_non_negative`,
`ck_dm_participants_seqs_non_negative`) denormalize sayaçların, puanların ve
sıra numaralarının geçersiz değere düşmesini engeller.

Migration 0005 mevcut tablolara eklediği CHECK'leri önce `NOT VALID` ekler,
geri doldurmadan hemen sonra `VALIDATE CONSTRAINT` ile doğrular; doğrulama
taraması tabloyu yalnızca `SHARE UPDATE EXCLUSIVE` kilidiyle tutar.

### 7.2 Benzersizlik ve idempotency

| Kısıt / indeks | Amaç |
| --- | --- |
| `uq_journal_entries_observation_id` | Ajanda projeksiyonu olay tekrarlarında tek kayıt üretir |
| `uq_notifications_user_id_dedupe_key` | Olaydan türetilen bildirim bir kez oluşur (NULL anahtarlar sınırlanmaz) |
| `uq_user_badges_user_id_badge_id_context_key` | Rozet bir kez verilir; `context_key` NOT NULL (varsayılan `''`) çünkü NULL'lar benzersizlikte çakışmaz. Geri alınan ödülün satırı kaldığı için kısıt yeniden verilmesini de engeller |
| `pk_processed_events` (`consumer`, `event_id`) | Tüketici başına olay bir kez işlenir |
| `uq_verification_logs_observation_id_attempt_seq` | Bir doğrulama denemesinde her adım numarası tekildir; denetim izi `(attempt, seq)` sırasıyla okunur |
| `uq_contest_entries_contest_id_observation_id` | Bir gözlem bir yarışmada bir kez sayılır |
| `pk_heatmap_contributions` (`observation_id`) | Bir gözlem ısı haritasına bir kez katkı verir; tüketici `ON CONFLICT DO NOTHING` ile ekler |
| `pk_contest_categories` (`contest_id`, `category_code`) | Bir kategori bir yarışmada bir kez listelenir |
| `uq_dm_conversations_user_low_id_user_high_id` | İki kullanıcı arasında tek sohbet |
| `uq_observations_media_id` | Bir fotoğraf tek bir gözleme aittir; gözlem gönderiminin idempotency hakemi |
| `uq_species_media_media_id` | Bir medya kaydı en fazla bir referans görsele aittir (NULL'lar sınırlanmaz); indeksi `species_media.media_id` FK'sını da kapsar |
| `uq_media_assets_bucket_object_key` | Nesne anahtarı tek kayda karşılık gelir |
| `uq_users_email`, `uq_user_profiles_username` | `citext` ile büyük/küçük harf duyarsız benzersizlik |
| `uq_refresh_tokens_token_hash` | Token özeti ile doğrudan arama |
| `uq_post_media_post_id_position` | Gönderi fotoğraflarının sırası tekil |
| `uq_post_media_media_id` | Bir medya kaydı en fazla bir gönderiye aittir; fotoğraf gönderisinin idempotency hakemi ve `post_media.media_id` FK indeksi (migration 0005) |
| `uq_direct_messages_conversation_id_seq` | Sohbet içinde boşluksuz, tekil mesaj sırası (geçmişin keyset sayfalaması da bu indeksle okunur) |
| `uq_direct_messages_sender_id_client_message_id` | Mesaj gönderimi istemci mesaj kimliğiyle idempotenttir |
| `uq_direct_messages_media_id` | Bir fotoğraf tek bir mesaja aittir (NULL'lar sınırlanmaz); medya FK'sının indeksi |
| `pk_dm_sync_events` (`user_id`, `seq`) | Kullanıcı başına boşluksuz senkronizasyon günlüğü |
| `uq_species_encyclopedia_scientific_name`, `uq_badges_code`, `uq_contests_slug`, `uq_events_slug` | Doğal anahtarlar |

Kısmi benzersiz indeksler:

| İndeks | Koşul | Amaç |
| --- | --- | --- |
| `uq_species_media_primary` | `is_primary` | Tür başına en fazla bir kapak görseli |
| `uq_journal_entries_first_species` | `is_first_of_species` | Kullanıcı ve tür başına tek "ilk gözlem" işareti |
| `uq_posts_observation_share` | `kind = 'observation' AND deleted_at IS NULL` | Bir gözlem (silinmemiş) tek bir gönderide paylaşılır |
| `uq_bookmarks_user_post`, `uq_bookmarks_user_species` | `post_id IS NOT NULL` / `species_id IS NOT NULL` | Aynı öğe iki kez kaydedilemez |
| `uq_moderation_reports_open_user` (`reporter_id, target_type, target_id`) | `source = 'user' AND status IN ('open', 'reviewing')` | Bir kullanıcının bir hedef için tek açık şikâyeti; tekrar eden şikâyet mevcut açık şikâyeti döndürür |
| `uq_moderation_reports_open_system` (`target_type, target_id`) | `source = 'system' AND status IN ('open', 'reviewing')` | Bir hedefin tek açık sistem şikâyeti (`hold_for_review` tekrarları) |

### 7.3 Kısmi indeksler

| İndeks | Koşul | Kullanım |
| --- | --- | --- |
| `ix_observations_review_queue` | `status = 'expert_review' AND deleted_at IS NULL` | Uzman inceleme kuyruğu (FOG-7) |
| `ix_observations_user_verified` (`user_id, species_id`) | `status = 'verified' AND deleted_at IS NULL` | Kullanıcının doğrulanmış türleri (rozet istatistikleri) ve yarışma katılımının geriye dönük girdileri; migration 0004, `CREATE INDEX CONCURRENTLY` |
| `ix_species_encyclopedia_sensitive` | `is_location_sensitive` | Konumu hassas türlerin listesi |
| `ix_posts_public_created_at` | `deleted_at IS NULL AND visibility = 'public' AND is_feed_eligible` | Herkese açık keşfet akışı |
| `ix_notifications_unread` | `read_at IS NULL` | Okunmamış bildirim sayısı |
| `ix_outbox_events_pending` | `status = 'pending'` | Outbox relay'inin yayınlanacak olayları bulması |
| `ix_refresh_tokens_active_expires_at` | `revoked_at IS NULL` | Etkin (iptal edilmemiş) token'ların bitiş zamanına göre sorgulanması |
| `ix_announcements_published` | `published_at IS NOT NULL` | Yayımlanmış duyurular |
| `ix_media_embeddings_v1_hnsw` | `model_version = 'v1'` | `v1` modelinin gömmelerinde benzerlik araması ([bölüm 7.4](#74-uzamsal-metin-ve-vektör-indeksleri)) |
| `ix_comments_post_top_level` (`post_id, created_at, id`) | `parent_id IS NULL AND deleted_at IS NULL` | Bir gönderinin üst düzey yorumları (eskiden yeniye) |
| `ix_follows_followers_page`, `ix_follows_following_page` | `status = 'accepted'` | Takipçi ve takip edilen listeleri, `accepted_at` azalan |
| `ix_follows_requests_page` | `status = 'pending'` | Bekleyen takip istekleri, `created_at` azalan |
| `ix_moderation_reports_handled` (`status, handled_at DESC, id DESC`) | `handled_at IS NOT NULL` | Çözülmüş şikâyetlerin geçmişi |
| `ix_dm_participants_inbox` (`user_id, is_archived, last_message_at DESC, conversation_id DESC`) | `last_message_at IS NOT NULL` | Gelen kutusu ve arşiv; temizlenmiş ve boş sohbetler indekste yoktur |
| `ix_users_pending_erasure` (`deleted_at`) | `status = 'deleted' AND erased_at IS NULL` | Temizliği tamamlanmamış silinmiş hesaplar (saatlik süpürme) |
| `ix_media_assets_unattached` (`created_at`) | `attached_at IS NULL AND status <> 'deleted' AND purpose IN ('post', 'message', 'avatar')` | Medya GC: bağlanmamış yüklemeleri atma |
| `ix_media_assets_original_pending` (`attached_at`) | `attached_at IS NOT NULL AND original_purged_at IS NULL AND purpose IN ('post', 'message', 'avatar')` | Medya GC: bağlanmış medyanın orijinalini silme |
| `ix_media_assets_discarded` (`deleted_at`) | `status = 'deleted' AND objects_purged_at IS NULL` | Medya GC: atılmış kayıtların nesnelerini silme |

Kısmi indeksler yalnızca koşulu sağlayan satırları içerdiği için küçük kalır;
örneğin yayınlanan outbox satırları `ix_outbox_events_pending` indeksinden çıkar.

### 7.4 Uzamsal, metin ve vektör indeksleri

| İndeks | Tür | Amaç |
| --- | --- | --- |
| `ix_observations_raw_location` | GiST | Yalnızca sunucu tarafı uzamsal sorgular (ör. bölge uyumu kuralı) |
| `ix_observations_public_location` | GiST | Harita nokta sorguları (yalnızca genelleştirilmiş/kesin herkese açık nokta) |
| `ix_species_encyclopedia_habitat_polygon` | GiST | Gözlemin türün yayılış alanında olup olmadığı (bölge uyumu kuralı) |
| `ix_contests_region`, `ix_events_location` | GiST | Bölgesel yarışma ve etkinlik sorguları |
| `ix_species_encyclopedia_scientific_name_trgm`, `ix_species_encyclopedia_common_name_tr_trgm` | GIN (`gin_trgm_ops`) | Yazım hatasına dayanıklı, alt dize tür adı araması |
| `ix_media_embeddings_v1_hnsw` | HNSW (`vector_cosine_ops`, `m = 16`, `ef_construction = 64`), kısmi: `model_version = 'v1'` | 512 boyutlu gömmelerde kosinüs benzerliğiyle en yakın komşu araması |

Her model sürümünün kendi kısmi HNSW indeksi vardır. Farklı modellerin
vektörleri arasındaki uzaklık anlamsızdır ve pgvector `model_version`
filtresini HNSW taramasından sonra uygular; bütün sürümleri kapsayan tek bir
indeks, azınlıktaki bir sürüm için `k`'dan çok daha az sonuç döndürür. Kurallar
(`backend/app/modules/media/models.py`):

- `EMBEDDING_MODEL_VERSION` (şu an `v1`) yazılan ve varsayılan olarak aranan
  sürümdür; `EMBEDDING_MODEL_VERSIONS` indeksi olan sürümleri listeler.
- Yeni bir sürüm, indeksini `op.get_context().autocommit_block()` içinde
  `CREATE INDEX CONCURRENTLY` ile kuran bir migration ile gelir (o noktada
  tablo büyük ve canlıdır). Emekliye ayrılan sürümün indeksi aynı yolla
  silinir.
- Benzerlik sorguları sürümü `embedding_version_clause()` ile filtreler; bu
  yardımcı sürümü SQL'e literal olarak yazar. Planlayıcı kısmi indeksi ancak
  koşulun sağlandığını kanıtlayabildiğinde kullanır; genel (prepared) bir
  plandaki bağlı parametre bunu sağlamaz.

### 7.5 Sorgu deseni indeksleri

| İndeks | Sütunlar | Sorgu |
| --- | --- | --- |
| `ix_observations_user_id_created_at` | `user_id, created_at` | Kullanıcının gözlemleri |
| `ix_observations_species_id_observed_at` | `species_id, observed_at` | Türün gözlem geçmişi |
| `ix_observations_status_created_at` | `status, created_at` | Duruma göre işlem kuyrukları |
| `ix_observations_updated_at_id` | `updated_at, id` | Reconcile görevi: takılan gözlemlerin kiralanması (en eski) ve fotoğraf görünürlüğü onarımının yakın tarihli sayfaları (en yeni); migration 0003, `CREATE INDEX CONCURRENTLY` |
| `ix_observations_generalized_grid_id` | `generalized_grid_id` | H3 hücresine göre bölgesel sorgular (ham noktaya gerek kalmadan) |
| `ix_verification_logs_observation_id_created_at` | `observation_id, created_at` | Bir gözlemin doğrulama geçmişi |
| `ix_media_assets_sha256`, `ix_media_assets_phash` | `sha256` / `phash` | Birebir aynı (`sha256`) veya aynı algısal özetli (`phash`) kopya adayları |
| `ix_journal_entries_user_id_category_code` | `user_id, category_code, observed_at` | Ajandanın taksonomik gruplaması |
| `ix_journal_entries_user_visibility_observed_at` | `user_id, visibility, observed_at DESC, id DESC` | Başka bir kullanıcının ajandası: görünür kayıtların keyset sayfalaması (migration 0004) |
| `ix_heatmap_cells_species_id_resolution`, `ix_heatmap_cells_resolution_month` | | Tür veya ay filtreli ısı haritası |
| `ix_heatmap_contributions_species_id_month_cell_r4`, `ix_heatmap_contributions_species_id_month_cell_r5`, `ix_heatmap_contributions_species_id_month_cell_r6` | `species_id, month, cell_rN` | Bir grubun ve hücrenin katkılarını yeniden hesaplama (migration 0004) |
| `ix_heatmap_contributions_category_code`, `ix_user_badges_revoked_by_id` | | Yeni FK sütunlarının indeksleri (migration 0004) |
| `ix_contest_categories_category_code` | `category_code` | Bir kategoriyle sınırlı yarışmalar; kategori kodu değişirken FK kontrolü |
| `ix_contest_participants_leaderboard` | `contest_id, score DESC, last_scored_at, user_id` | Liderlik tablosu ve sonuçlandırma: puan azalan, eşitlikte puana önce ulaşan, sonra kullanıcı kimliği (migration 0004) |
| `ix_posts_author_id_created_at`, `ix_comments_post_id_created_at`, `ix_notifications_user_id_created_at` | | Zaman sıralı listeler |
| `ix_comments_parent_id_created_at` | `parent_id, created_at, id` | Bir yorumun yanıtları, eskiden yeniye (migration 0005) |
| `ix_follows_followee_status_follower` | `followee_id, status, follower_id` | Fan-out'un takipçi keyset taraması, sınırlı sayımlar ve toplu istek kabulü; `follows.followee_id` FK'sını kapsar (migration 0005) |
| `ix_user_blocks_blocker_page` | `blocker_id, created_at DESC, blocked_id DESC` | Engellenenler listesi |
| `ix_bookmarks_user_saved_page` | `user_id, created_at DESC, id DESC` | Kaydedilenler listesi |
| `ix_support_tickets_user_page` | `user_id, created_at DESC, id DESC` | Kullanıcının destek talepleri |
| `ix_moderation_reports_queue` | `status, priority, created_at, id` | Moderasyon kuyruğu: açık şikâyetler önceliğe, sonra yaşa göre |
| `ix_user_profiles_avatar_media_id`, `ix_moderation_reports_target_owner_id` | | Yeni FK sütunlarının indeksleri (migration 0005) |
| `ix_contests_ends_at` | `ends_at` | Süresi dolan yarışmaları kapatan zamanlayıcı |
| `ix_outbox_events_aggregate` | `aggregate_type, aggregate_id` | Bir kaydın olay geçmişi |
| `ix_processed_events_processed_at` | `processed_at` | Eski idempotency işaretlerinin temizliği |

### 7.6 Hesaplanan sütun: `species_encyclopedia.is_location_sensitive`

```sql
GENERATED ALWAYS AS (
  is_endemic OR is_protected
  OR COALESCE(iucn_status = ANY (ARRAY['VU', 'EN', 'CR']), false)
) STORED
```

"Bu türün konumu genelleştirilmeli mi?" sorusunun tek doğruluk kaynağıdır
(FOG-6): kural veritabanında hesaplandığı için API, işçiler ve uzman paneli
arasında farklılaşamaz. `COALESCE`, IUCN değerlendirmesi olmayan türlerde
sonucun NULL yerine `false` olmasını sağlar. `ix_species_encyclopedia_sensitive`
kısmi indeksi bu sütunu kullanır.

Gözlemler, ısı haritası katkıları ve hücreleri bu değerin anlık görüntüsünü
taşır (`observations.is_location_sensitive`,
`heatmap_contributions.is_sensitive`, `heatmap_cells.is_sensitive`); gözlem ve
hücre CHECK ile sınırlanır ([bölüm 7.1](#71-check-kısıtları)). Bir türün
hassasiyeti değişirse etkilenen satırların bir alan olayı ve yeniden
genelleştirme işçisiyle güncellenmesi tasarlanmıştır (Faz 5, uzman ve
moderatör paneliyle; ansiklopediye yazan bir uç nokta henüz yoktur; yeniden
genelleştirme Faz 4'ün `observation.visibility_changed` olayını kullanacaktır);
modüller arası bir veritabanı tetikleyicisi kullanılmaz. Harita uç noktaları bu arada türün güncel hassasiyetini de
denetler.

### 7.7 İyimser kilit: `observations.version_id`

`Observation` eşlemesi `version_id_col` olarak `version_id` sütununu kullanır
(`__mapper_args__ = {**Base.__mapper_args__, "version_id_col": version_id}`).
SQLAlchemy her güncellemede `WHERE version_id = <okunan değer>` koşulu ekler
ve sürümü artırır. Bu sırada başka bir işlem (ör. ikinci uzman) satırı
değiştirmişse güncelleme hiçbir satırı etkilemez ve `StaleDataError`
yükseltilir; ilk karar sessizce ezilmez. Sunucu varsayılanı (`1`), ham SQL ile
eklenen satırları da kapsar. Doğrulama hattının sahiplenmesi ve reconcile
görevinin kiralaması gibi Core `UPDATE` deyimleri sürümü kendileri artırır;
yumuşak silme ORM üzerinden yapıldığı için sürümü artırır. Uzman karar
ekranı `version_id` değerini döndürür ve karar bu değeri geri gönderir
(uyuşmazlık 409 `stale_version`).

### 7.8 H3 hücre kısıtı

H3 indeksi 64 bitlik bir tamsayıdır: ayrılmış (1 bit) | mod (4) | moda bağlı
(3) | çözünürlük (4) | taban hücre (7) | 15 × basamak (3). Mod 1 bir hücredir;
köşe ve yönlü kenar indeksleri başka modlar kullanır ve hiç saklanmaz.
`h3_cell_at_resolution_sql()` şu CHECK ifadesini üretir:

```sql
((h3_index >> 52) & 15) = resolution AND ((h3_index >> 59) & 15) = 1
```

Kısıt `observations (generalized_grid_id, grid_resolution)` ve
`heatmap_cells (h3_index, resolution)` çiftlerine ve sabit çözünürlüklü
`heatmap_contributions` sütunlarına (`cell_r4` için 4, `cell_r5` için 5,
`cell_r6` için 6) uygulanır. Böylece örneğin
çözünürlük 7'de hesaplanmış bir hücre "çözünürlük 6" diye saklanamaz; hassas
türlerin çözünürlük sınırı (bölüm 7.1) gerçek hücre boyutu üzerinden korunur.

## 8. Enum değerleri

Tümü `VARCHAR(32)` + `CHECK` olarak saklanır; sınıflar
`backend/app/core/enums.py` (ortak) ve `backend/app/modules/<modül>/enums.py`
dosyalarındadır.

| Sütun | Enum sınıfı | Değerler |
| --- | --- | --- |
| `announcements.kind` | `AnnouncementKind` | `system`, `contest`, `event`, `maintenance` |
| `badges.tier` | `BadgeTier` | `bronze`, `silver`, `gold`, `platinum`, `special` |
| `comments.status` | `ContentStatus` | `published`, `held`, `removed` |
| `contest_entries.status` | `EntryStatus` | `counted`, `pending`, `disqualified` |
| `contests.scoring_rule` | `ContestScoring` | `unique_species`, `verified_count`, `rarity_weighted`, `endemic_count` |
| `contests.status` | `ContestStatus` | `draft`, `scheduled`, `active`, `finished`, `archived` |
| `direct_messages.kind` | `MessageKind` | `text`, `image`, `observation_card` |
| `dm_sync_events.kind` | `SyncEventKind` | `message`, `read`, `conversation` |
| `events.kind` | `EventKind` | `field_trip`, `workshop`, `bioblitz`, `ceremony`, `online`, `other` |
| `events.status` | `EventStatus` | `draft`, `published`, `cancelled`, `completed` |
| `follows.status` | `FollowStatus` | `accepted`, `pending` |
| `journal_entries.visibility` | `ContentVisibility` | `public`, `followers`, `private` |
| `media_assets.purpose` | `MediaPurpose` | `observation`, `post`, `message`, `avatar`, `species_reference`, `badge_icon`, `contest_cover`, `event_gallery` |
| `media_assets.status` | `MediaStatus` | `pending_upload`, `uploaded`, `processed`, `failed`, `quarantined`, `deleted` |
| `moderation_reports.action` | `ModerationAction` | `dismiss`, `remove_content`, `ban_user` |
| `moderation_reports.reason` | `ReportReason` | `spam`, `harassment`, `inappropriate`, `misinformation`, `sensitive_location`, `copyright`, `other` |
| `moderation_reports.source` | `ReportSource` | `user`, `system` |
| `moderation_reports.status` | `ReportStatus` | `open`, `reviewing`, `actioned`, `dismissed` |
| `moderation_reports.target_type` | `ReportTargetType` | `user`, `post`, `comment`, `observation`, `message` |
| `notifications.kind` | `NotificationKind` | `observation_verified`, `observation_rejected`, `observation_in_review`, `new_follower`, `follow_request`, `follow_accepted`, `post_liked`, `post_commented`, `comment_replied`, `badge_awarded`, `contest_result`, `message_received`, `announcement`, `support_ticket_answered` |
| `observations.location_source` | `LocationSource` | `exif`, `device_gps`, `manual` |
| `observations.location_visibility` | `LocationVisibility` | `exact`, `generalized`, `hidden` |
| `observations.rejection_reason` | `RejectionReason` | `duplicate`, `not_nature`, `low_quality`, `misidentified`, `out_of_range`, `inappropriate`, `other` |
| `observations.requested_location_visibility` | `LocationVisibility` | `exact`, `generalized`, `hidden` |
| `observations.status` | `ObservationStatus` | `pending`, `processing`, `verified`, `expert_review`, `rejected` |
| `observations.verification_method` | `VerificationMethod` | `automatic`, `expert`, `community` |
| `observations.visibility` | `ContentVisibility` | `public`, `followers`, `private` |
| `outbox_events.status` | `OutboxStatus` | `pending`, `published`, `dead` |
| `posts.kind` | `PostKind` | `observation`, `photo`, `note` |
| `posts.status` | `ContentStatus` | `published`, `held`, `removed` |
| `posts.visibility` | `ContentVisibility` | `public`, `followers`, `private` |
| `refresh_tokens.revoked_reason` | `RefreshTokenRevokeReason` | `rotated`, `logout`, `reuse_detected`, `password_changed`, `account_frozen`, `account_deleted`, `admin` |
| `species_encyclopedia.iucn_status` | `IucnStatus` | `NE`, `DD`, `LC`, `NT`, `VU`, `EN`, `CR`, `EW`, `EX` |
| `species_encyclopedia.taxon_rank` | `TaxonRank` | `kingdom`, `phylum`, `class`, `order`, `family`, `genus`, `species`, `subspecies`, `variety`, `form` |
| `support_tickets.category` | `SupportCategory` | `account`, `verification`, `bug`, `abuse`, `other` |
| `support_tickets.status` | `TicketStatus` | `open`, `in_progress`, `resolved`, `closed` |
| `taxon_categories.kind` | `EntityKind` | `biological`, `geological`, `landform` |
| `user_settings.location_precision` | `LocationVisibility` | `exact`, `generalized`, `hidden` |
| `user_settings.messages_from` | `MessagePermission` | `everyone`, `followers`, `nobody` |
| `user_settings.profile_visibility` | `ProfileVisibility` | `public`, `followers`, `private` |
| `user_settings.theme` | `ThemePreference` | `system`, `light`, `dark` |
| `users.role` | `UserRole` | `user`, `expert`, `moderator` |
| `users.status` | `UserStatus` | `active`, `frozen`, `banned`, `deleted` |
| `verification_logs.outcome` | `StepOutcome` | `passed`, `failed`, `inconclusive`, `error`, `skipped` |
| `verification_logs.step` | `VerificationStep` | `duplicate_check`, `visual_recognition`, `habitat_match`, `external_reference`, `content_moderation`, `aggregate`, `expert_decision` |

## 9. Başlangıç verisi ve şema testleri

İlk migration `taxon_categories` tablosunu tohumlar; bu kategoriler kullanıcı
yükleme yapmadan önce gereken referans verisidir:

| `code` | `name_tr` | `name_en` | `kind` |
| --- | --- | --- | --- |
| `plant` | Bitki | Plant | biological |
| `flower` | Çiçek | Flower | biological |
| `tree` | Ağaç | Tree | biological |
| `animal` | Hayvan | Animal | biological |
| `insect` | Böcek | Insect | biological |
| `rock` | Taş ve Kayaç | Stone and Rock | geological |
| `mountain` | Dağ | Mountain | landform |

Migration 0004 varsayılan rozet kataloğunu sabit UUIDv7 kimlikleriyle
`INSERT ... ON CONFLICT (code) DO NOTHING` olarak ekler (aynı kodlu bir rozet
varsa dokunulmaz); kaynağı `backend/app/modules/badges/catalogue.py`
dosyasıdır ve bir birim testi migration'daki dondurulmuş kopyayla eşit
kaldığını doğrular. Aşağı migration önce bu kodların ödüllerini, sonra
rozetleri siler. Entegrasyon testleri her `TRUNCATE` sonrasında kataloğu aynı
işlemde yeniden ekler.

| `code` | `tier` | `rule_type` | `rule_params` | Tekrarlanabilir |
| --- | --- | --- | --- | --- |
| `first_discovery` | bronze | `unique_species_count` | `{"threshold": 1}` | Hayır |
| `curious_explorer` | silver | `unique_species_count` | `{"threshold": 10}` | Hayır |
| `naturalist` | gold | `unique_species_count` | `{"threshold": 50}` | Hayır |
| `endemic_hunter` | gold | `endemic_species_count` | `{"threshold": 1}` | Hayır |
| `endemic_guardian` | platinum | `endemic_species_count` | `{"threshold": 10}` | Hayır |
| `expert_plant`, `expert_flower`, `expert_tree`, `expert_animal`, `expert_insect`, `expert_rock`, `expert_mountain` | gold | `unique_species_count` | `{"threshold": 10, "category_code": "<kategori>"}` | Hayır |
| `contest_champion` | special | `contest_winner` | `{"max_rank": 1}` | Evet |
| `contest_podium` | gold | `contest_winner` | `{"max_rank": 3}` | Evet |

Şemanın tutarlılığı `backend/tests/integration/db/` altındaki testlerle
korunur. Test veritabanı her oturumda gerçek migration'larla
(`downgrade base` ve ardından `upgrade head`) yeniden kurulur; testler
şunları doğrular:

- modeller ile migration arasında fark yoktur (`alembic check` bekleyen işlem
  bulmaz, migration sonrası şema modellerin DDL'iyle aynıdır; sütunlar silinmiş
  sütun yuvalarını atlayan canlı konumlarıyla karşılaştırıldığı için sonuç
  migration testlerinin sırasına bağlı değildir) ve tablo kümesi tam olarak
  beklenen 41 tablodur;
- revizyon zinciri 0001 → 0002 → 0003 → 0004 → 0005'tir ve 0005 son
  revizyondur;
  0002'nin sütunu, kısıtları ve indeks kümesi tam olarak beklenendir; dolu bir
  0001 şeması yükseltilebilir; bağlı bir referans görselle aşağı ve yukarı
  migration'da satır korunur, bağlantı sütunla birlikte kalkar; 0003'ün indeksi
  `(updated_at, id)` üzerindedir, aşağı ve yukarı migration'dan sağ çıkar ve
  başarısız bir eşzamanlı kurulumdan kalan geçersiz indeksin yerini alır;
- 0004 katkı defterini kısıtları ve indeksleriyle ekler; ajanda, yarışma,
  rozet ve gözlem tablolarındaki değişiklikler tam olarak beklenendir;
  varsayılan rozet kataloğunu tohumlar ve var olan kodları atlar; aşağı ve
  yukarı migration'da veri korunur ve `journal_entries.visibility` gözlemden
  doldurulur; aşağı ve yukarı migration'dan sonra şema yine modellerin DDL'iyle
  aynıdır;
- 0005 sütunlarını, indekslerini ve iki senkronizasyon tablosunu tam olarak
  beklenen biçimde ekler; Faz 3 verisini geri doldurur (gönderi durumları,
  `accepted_at`, profil sayaçları, mesaj sıra numaraları ve okundu
  işaretleri, `attached_at`); aşağı migration yeni bildirim türlerini siler
  ve mesaj kimliğine dayalı okundu işaretlerini geri kurar; aşağı ve yukarı
  migration'dan sonra şema modellerin DDL'iyle aynıdır; yeni kısıtlar
  tutarsız satırları reddeder, tutarlı satırları kabul eder;
- mesajlar sohbet başına numaralanır, bir istemci mesaj kimliği gönderen
  başına bir kez, bir fotoğraf tek bir mesajda kullanılabilir;
  senkronizasyon günlüğü kullanıcı başına numaralanır ve mesajlardan uzun
  yaşar;
- migration'lar 5 sn kilit zaman aşımıyla ve deyim zaman aşımı olmadan çalışır;
  `-x lock_timeout_ms` geçersiz değeri reddeder;
- her kısıt ve indeks adı açıkça tanımlıdır ve 63 bayt sınırına sığar;
- her yabancı anahtar bir indeksin öncü sütunlarıyla kapsanır;
- `downgrade` tüm tabloları siler, `upgrade` geri getirir;
- hassas sütunlar (`raw_location`, `altitude_m`, `exif`) `undefer()` edilmeden
  okunamaz ve veritabanı hataları ham koordinat, EWKB veya
  `Failing row contains` metni sızdırmaz;
- hassas gözlemler kesin konumla ya da çözünürlük 6'dan ince hücreyle
  saklanamaz; uygulanan görünürlük istenenden az gizli olamaz;
  `public_altitude_m` yalnızca kesin konumda doludur;
- H3 CHECK'leri gerçek H3 hücreleriyle sınanır: bütün çözünürlüklerdeki
  hücreler kabul edilir; yanlış çözünürlük, köşe ve yönlü kenar indeksleri
  reddedilir; hassas ısı haritası satırları çözünürlük 6 ile sınırlıdır;
- UPDATE sonrasında sunucu değerleri (`updated_at`, `version_id`, hesaplanan
  sütunlar) yenileme olmadan okunabilir; JSONB değişiklikleri belgelenen
  biçimde kalıcı olur;
- doğrulama adımları `(attempt, seq)` sırasıyla okunur; benzerlik araması
  kendi sürümünün kısmi HNSW indeksini kullanır (`EXPLAIN`);
- iyimser kilit eşzamanlı güncellemeyi yakalar, `is_location_sensitive`
  veritabanında hesaplanır, `contest_categories` kategori FK'larına uyar;
- Faz 3 model kısıtları (katkı defterinin hücre ve iç içelik CHECK'leri, rozet
  geri alma tutarlılığı, ajanda görünürlüğü) geçersiz satırları reddeder.
