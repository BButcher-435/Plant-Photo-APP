# Circuif Mimari Dokümanı

Bu doküman Circuif arka ucunun mimarisini anlatır: seçilen mimari stil ve
gerekçesi, modül sınırları, çalışma zamanı görünümü, olay akışı, konum
gizliliği, güvenlik ve performans yaklaşımı ile mimari kararlar. Veri modelinin
ayrıntıları [er-diagram.md](er-diagram.md) dokümanındadır.

Durum işaretleri: **Faz 1** etiketli öğeler kodda mevcuttur ve testlerle
doğrulanmıştır; **Faz 2–5** etiketli öğeler Faz 1'de kurulan altyapı üzerine
sonraki fazlarda inşa edilecektir (bkz. [Faz yol haritası](#11-faz-yol-haritası)).
Faz etiketi olmayan akış ve kural anlatımları, ilgili özelliğin yazılacağı
fazın tasarımıdır.

## İçindekiler

1. [Amaç ve kapsam](#1-amaç-ve-kapsam)
2. [Mimari stil ve gerekçe](#2-mimari-stil-ve-gerekçe)
3. [Modül haritası ve bağımlılık kuralları](#3-modül-haritası-ve-bağımlılık-kuralları)
4. [Çalışma zamanı ve konteyner görünümü](#4-çalışma-zamanı-ve-konteyner-görünümü)
5. [Gözlem oluşturma ve doğrulama akışı](#5-gözlem-oluşturma-ve-doğrulama-akışı)
6. [Olay teslim semantiği](#6-olay-teslim-semantiği)
7. [Konum gizliliği tasarımı](#7-konum-gizliliği-tasarımı)
8. [Güvenlik](#8-güvenlik)
9. [Performans stratejisi](#9-performans-stratejisi)
10. [Mimari karar kayıtları](#10-mimari-karar-kayıtları)
11. [Faz yol haritası](#11-faz-yol-haritası)

## 1. Amaç ve kapsam

Circuif; kullanıcıların bitki, hayvan, böcek ve kayaç gözlemlerini fotoğraf,
konum ve zaman bilgisiyle kaydettiği, görsel tanıma modeli ve gerektiğinde
uzman doğrulamasıyla doğrulanmış bir doğa envanteri oluşturan, mobil öncelikli
bir keşif ve topluluk platformudur. Amaç; gözlemleri doğrulanabilir bir
envanterde toplamak, nadir ve endemik türlerin hassas konumlarını koruyarak
keşfi teşvik etmek ve kullanıcı katılımını sürdürülebilir kılmaktır.

Roller: **kullanıcı** (doğa yürüyüşçüleri, amatör fotoğrafçılar, öğrenciler),
**uzman** (tür doğrulaması) ve **moderatör** (topluluk ve içerik denetimi).

### 1.1 Fonksiyonel kapsam

| Kod | Gereksinim | Öncelik | Sorumlu modüller |
| --- | --- | --- | --- |
| FG-1 | Kayıt, giriş ve profil yönetimi | Yüksek | `auth` |
| FG-2 | Fotoğraf, GPS koordinatı ve zaman bilgisiyle gözlem oluşturma | Yüksek | `media`, `observations` |
| FG-3 | Hibrit doğrulama: görsel tanıma, dış referans karşılaştırması, bölge uyumu, tekrar tespiti; gerektiğinde uzman/topluluk onayı | Yüksek | `observations`, `media`, `species` |
| FG-4 | Doğrulanan gözlemin kişisel keşif ajandasına eklenmesi ve takipçi akışında gösterilmesi | Yüksek | `agenda`, `social` |
| FG-5 | Genel gözlemlerin haritada nokta, koruma altındaki endemik türlerin kilometre bazlı ısı haritası olarak gösterilmesi | Yüksek | `map`, `observations` |
| FG-6 | Takip, fotoğraf/yazı paylaşımı, beğeni, yorum ve kaydetme | Orta | `social` |
| FG-7 | Duyuru, yarışma ve geçmiş etkinlikler | Orta | `contests` |
| FG-8 | Tür sayısına ve yarışma sonuçlarına göre otomatik rozet | Orta | `badges` |
| FG-9 | Kullanıcılar arası mesajlaşma | Orta | `messages` |
| FG-10 | Gizlilik ve konum hassasiyeti ayarları, hesap yönetimi, yardım ve kaydedilenler | Düşük | `settings`, `auth`, `social` |

`notifications` modülü FG-4, FG-6, FG-8 ve FG-9'un bildirimlerini üretir.

### 1.2 Kapsam dışı

- Uygulama içi ticari satış,
- canlı video yayını,
- üçüncü taraf uygulamalara açık genel API.

API yalnızca Circuif'in kendi istemcilerine (mobil uygulama ve uzman onay
paneli) hizmet eder; üçüncü taraf geliştirici anahtarı veya OAuth istemci
kaydı gibi mekanizmalar tasarlanmamıştır.

## 2. Mimari stil ve gerekçe

### 2.1 Aday mimariler

Proje önerisinde iki aday mimari karşılaştırılmıştır:

- **Mimari 1 – Katmanlı mimari:** Sunum, uygulama/API, alan ve veri erişim
  katmanları; tek dağıtım birimi. Güçlü yönleri düşük gecikme, basit
  geliştirme/test/dağıtım ve beş kişilik ekip için düşük koordinasyon
  maliyetidir. Zayıf yönleri tek arıza alanı (FOG-3), yalnızca doğrulamayı
  ölçeklemek için tüm uygulamanın çoğaltılması ve katmanlar arası
  bağımlılıkların zamanla sıkılaşmasıdır.
- **Mimari 2 – Olay güdümlü mikroservis mimarisi:** API gateway arkasında
  kendi verisinin sahibi olan servisler; "GözlemOluşturuldu" ve
  "GözlemDoğrulandı" olaylarıyla iletişim. Güçlü yönleri bağımsız ölçekleme
  ve hata izolasyonudur. Zayıf yönleri dağıtık yapının karmaşıklığı, ağ
  çağrılarının ek gecikmesi (FOG-1), servis başına veri deposunun getirdiği
  operasyonel yük ve ortak bileşenlerin (konum genelleştirme) kütüphane olarak
  paylaşılma zorunluluğudur (FOG-9).

### 2.2 Seçilen stil: Modüler monolit + olay güdümlü transactional outbox

Uygulama **tek kod tabanı ve tek imajdır**; aynı imaj farklı süreç tipleri
olarak çalışır (API, Celery işçisi, Celery beat). İş mantığı 12 modüle
(bounded context) bölünmüştür; her modül kendi tablolarının sahibidir.
Modüller senkron okumalar için birbirlerinin servis arayüzlerini süreç içinde
çağırır, yan etkiler için ise **alan olayları** yayınlar. Olay, durum
değişikliğiyle **aynı veritabanı işleminde** `outbox_events` tablosuna yazılır
ve bir relay tarafından RabbitMQ'ya taşınır; tüketiciler idempotenttir.
Faz 1'de modül sınırları, tablolar, outbox/idempotency tabloları ve Celery
altyapısı hazırdır; servis arayüzleri, olay kataloğu, relay ve tüketiciler
Faz 2–4'te yazılır.

| Ölçüt | Mimari 1 (Katmanlı) | Mimari 2 (Mikroservis) | Seçilen: Modüler monolit + outbox |
| --- | --- | --- | --- |
| Dağıtım birimi | Tek | Servis başına | Tek imaj; API, işçi ve beat ayrı süreç olarak ölçeklenir |
| Modüller arası çağrı (FOG-1) | Süreç içi | Ağ çağrısı | Süreç içi |
| Ağır işlerin izolasyonu (FOG-2, FOG-3) | Celery işçileri | Servis izolasyonu | Ayrı işçi süreci ve iş türüne göre kuyruklar; API etkilenmez |
| Modül bağı | Katmanlar zamanla sıkılaşır | Servis sınırları | Modül sınırları; modüller arası ORM ilişkisi ve JOIN yasak, yan etkiler olaylarla |
| Tutarlılık | Tek işlem | Nihai tutarlılık, çift yazma (DB + kuyruk) riski | Durum ve olay aynı işlemde; yan etkiler nihai tutarlı |
| Ortak bileşenler (FOG-9) | Doğal | Kütüphane olarak paylaşım | Tek kod tabanında tek uygulama |
| Operasyonel yük (beş kişilik ekip) | Düşük | Yüksek | Düşük–orta (tek imaj + PostgreSQL, Redis, RabbitMQ, nesne depolama) |

Gerekçe: Seçilen stil Mimari 1'in tek dağıtım birimi, süreç içi düşük gecikme
ve basit işletim avantajlarını korur; Mimari 2'den olay güdümlü gevşek bağı,
modül başına veri sahipliğini ve ağır işlerin ayrı süreçlerde ölçeklenmesini
alır. Transactional outbox, Mimari 2'deki "veritabanına yaz, sonra kuyruğa
yayınla" çift yazma sorununu tek bir veritabanı işlemine indirger. Modül
sınırları baştan çizildiği ve olay sözleşmeleri (Faz 2) açık bir katalogla
tanımlanacağı için ileride bir modülün (ör. doğrulama) ayrı bir servise
taşınması mümkün kalır.

Bedeller ve önlemler:

- Tek PostgreSQL tüm modüller için ortak arıza alanıdır; veri bütünlüğü ve
  kurtarma (FOG-5) bu tek kaynağa odaklanır.
- Modül sınırları süreç sınırıyla değil kurallarla korunur
  ([bölüm 3.3](#33-bağımlılık-kuralları)); kod incelemesinde denetlenmeleri
  gerekir.
- Ajanda, akış, harita ve rozet güncellemeleri doğrulamadan kısa süre sonra
  (nihai tutarlılıkla) gerçekleşir.

### 2.3 Kalite nitelikleri eşlemesi

| Nitelik | Hedef | Mimari yanıt (Faz 1'de mevcut) | Sonraki fazlar |
| --- | --- | --- | --- |
| FOG-1 Performans | 500 eşzamanlı kullanıcıda önbellekli akış/harita ≤ 0,5 sn, ısı haritası ≤ 1,5 sn | Redis `JsonCache` (süresi dolan anahtarı yalnızca tek bir çağıranın yeniden hesapladığı "single-flight" kilidi, önbellek izdihamı koruması); bloklayan Redis bağlantı havuzu (havuz doluyken komut hata vermek yerine en fazla 2 sn bekler); `heatmap_cells` ön-toplama tablosu; kısmi ve bileşik indeksler; asyncpg bağlantı havuzu, orjson | Modüller arası süreç içi servis çağrıları (Faz 2'den itibaren); akış için Redis ZSET zaman çizelgeleri (Faz 4); yük testi (Faz 5) |
| FOG-2 Performans | Yükleme + görsel tanıma ön değerlendirmesi ≤ 5 sn | Presigned POST ile nesne depolamaya doğrudan yükleme (API dosya baytı taşımaz); ayrı `verification` kuyruğu; Celery yumuşak/sert süre sınırları (60/90 sn), `prefetch = 1`; HEIC çözücüsü bağımlılığı (`pillow-heif`) | Doğrulama hattı ve model adaptörü (Faz 2) |
| FOG-3 Erişilebilirlik | Yükleme ve harita ≥ %99,5 | Durumsuz API (yatay çoğaltılabilir); `/health/live` ve `/health/ready` (kritik bağımlılık düşerse 503, diğerlerinde `degraded`; sonuç süreç başına 3 sn paylaşılır, her kontrol 0,8 sn ile sınırlıdır); API ve işçi ayrı süreçler; servis başına sağlık kontrolleri (API canlılık yoklaması, işçi Celery ping'i) ve yeniden başlatma | Çok replikalı üretim dağıtımı (Faz 5) |
| FOG-4 Hata toleransı | Model veya dış kaynak yokken gözlem kaydedilir, doğrulama sonra tamamlanır | Outbox tablosu; `acks_late`, kalıcı mesajlar, publisher confirm; DLX (hata veren, sert süre sınırında öldürülen ve işçi süreci ölen görevler dahil); `observations.verification_attempts` ve `last_verification_error`; `verification_logs.outcome = error` | Relay ve doğrulama görevlerinin geri çekilmeli yeniden denemesi (Faz 2); dead-letter kuyruğu için sınır ve derinlik izlemesi (Faz 5) |
| FOG-5 Kurtarılabilirlik | Onaylı gözlemler ve rozet puanları 15 dk içinde, kayıpsız | PostgreSQL tek doğruluk kaynağı; Redis yalnızca yeniden kurulabilir durum; olaylar DB işleminde (kayıp olay yok); kalıcı RabbitMQ kuyrukları; bilimsel veride `RESTRICT` | Yedekleme ve geri yükleme prosedürü, tatbikat (Faz 5) |
| FOG-6 Güvenlik | TLS; kullanıcı/uzman/moderatör rolleri; endemik türlerin ham GPS'i istemciye gitmez, km bazlı genelleştirme | RBAC eşlemesi (uzman ve moderatör yetkileri ayrık); Argon2id ve NIST parola politikası; JWT ve opak refresh token primitifleri; hassas sütunlar (`raw_location`, `altitude_m`, `exif`); hassas gözlemleri kesin konumdan ve çözünürlük 6'dan ince hücreden men eden CHECK'ler; özel orijinal bucket'ı ve herkese açık olmayan içerik için özel türevler; hata ve loglarda parametre ve satır maskeleme; üretimde güvensiz varsayılanları reddeden yapılandırma ve `CIRCUIF_ENVIRONMENT=production` ile gelen üretim imajı | Kimlik uç noktaları ve şema düzeyinde yanıt koruması (Faz 2); TLS sonlandırma (Faz 5) |
| FOG-7 Kullanılabilirlik | Uzman bekleyen gözlemi tek ekranda ≤ 3 adımda onaylar | `ix_observations_review_queue` kısmi indeksi; `expert_specialties` tablosu; `verification_logs` ile kural bazında gerekçe (`(attempt, seq)` sırasıyla); iyimser kilit | Kategoriye göre inceleme yönlendirmesi ve inceleme uç noktaları (Faz 2); panel arayüzü (Faz 5) |
| FOG-8 Bakım yapılabilirlik | Model veya rozet kuralı değişince diğer modüller değişmez | Rozet kuralları veri (`rule_type` + `rule_params`); doğrulama kuralları sürümlü (`rule_name`, `rule_version`); gömmeler `model_version` anahtarlı ve sürüm başına kısmi HNSW indeksli; ML bağımlılıkları ayrı `ml` ekstrası; modül sınırları ve modüller arası import yasağı | Olay kataloğu ve olaylarla gevşek bağlı tüketiciler (Faz 2–4); model adaptörü (Faz 2); rozet kural motoru (Faz 4) |
| FOG-9 Yeniden kullanılabilirlik | Konum genelleştirme ve kopya görsel tespiti mobil uygulama ve uzman panelinde ortak | Genelleştirme parametreleri ve hassasiyet sınırı tek yerde (`GeoSettings`, `MAX_SENSITIVE_H3_RESOLUTION`); hassasiyet kuralı veritabanında hesaplanan tek sütun; kopya tespiti girdileri (`sha256`, `phash`, `dhash`, gömmeler) tek `media_assets` kaydında; tek kod tabanı | Genelleştirme ve kopya tespiti için tek paylaşılan bileşen; API, doğrulama işçisi ve uzman inceleme uç noktaları ortak kullanır (Faz 2, [bölüm 7.4](#74-genelleştirme-kuralı)) |
| FOG-10 Taşınabilirlik | Android ve iOS; sunucu ve yapay zekâ bileşenleri farklı ortamlara taşınabilir | Docker imajı (python:3.12-slim, root olmayan kullanıcı); çok mimarili (amd64/arm64) temel imajlar; tüm yapılandırma ortam değişkenlerinden (`CIRCUIF_*`); S3 uyumlu depolama soyutlaması (geliştirmede RustFS; üretimde AWS S3, R2 veya başka bir S3 uyumlu depolama); standart PostgreSQL eklentileri | Flutter mobil istemci, Android ve iOS (Faz 5, [ADR-12](#adr-12-mobil-istemci-flutter)) |

## 3. Modül haritası ve bağımlılık kuralları

### 3.1 Kod yerleşimi

| Paket | Sorumluluk |
| --- | --- |
| `app/core` | Yapılandırma, veritabanı, ORM yapı taşları, uzamsal sabitler (`geo.py`), Redis, nesne depolama, güvenlik primitifleri ve parola engel listesi (`data/`), hata yanıtları, loglama, ortak enum'lar. Hiçbir modülü import etmez |
| `app/api` | Bir modüle ait olmayan uç noktalar (sağlık yoklamaları) |
| `app/modules/<modül>` | Modülün modelleri (`models.py`) ve enum'ları (`enums.py`); Faz 2'den itibaren `router.py`, `schemas.py`, `service.py` |
| `app/events` | Outbox ve idempotency modelleri (Faz 1); olay tanımları, outbox yazımı ve yayıncı (Faz 2) |
| `app/workers` | Celery uygulaması, proje temel görev sınıfı (`CircuifTask`) ve işçi heartbeat'i (Faz 1); doğrulama, akış dağıtımı ve rozet görevleri (Faz 2–4) |
| `app/model_registry.py` | Tüm model modüllerini import eder; Alembic, testler ve uygulama açılışı tam `Base.metadata` görür |
| `app/main.py`, `app/cli.py` | ASGI uygulama fabrikası; operasyon komutları (`bootstrap-storage`) |

### 3.2 Modüller

| Modül | Tablolar | Sorumluluk | FK ile başvurduğu modüller |
| --- | --- | --- | --- |
| `auth` | `users`, `user_profiles`, `refresh_tokens`, `expert_specialties` | Hesap, oturum, rol, uzmanlık alanları | species |
| `settings` | `user_settings`, `support_tickets` | Gizlilik ve tercih ayarları, yardım talepleri | auth |
| `species` | `taxon_categories`, `species_encyclopedia`, `species_media` | Tür ansiklopedisi, kategoriler, konum hassasiyeti kuralı | auth |
| `media` | `media_assets`, `media_embeddings` | Yükleme kaydı, türevler, özetler, görsel gömmeleri | auth |
| `observations` | `observations`, `verification_logs` | Gözlem yaşam döngüsü, konum genelleştirme, doğrulama kararı ve denetim izi | auth, media, species |
| `agenda` | `journal_entries` | Kişisel keşif ajandası | auth, observations, species |
| `map` | `heatmap_cells` | Harita ve ısı haritası toplamları | species |
| `notifications` | `notifications` | Uygulama içi bildirimler | auth |
| `social` | `follows`, `posts`, `post_media`, `likes`, `comments`, `bookmarks`, `user_blocks`, `moderation_reports` | Takip, akış, etkileşim, kaydedilenler, engelleme, moderasyon | auth, media, observations, species |
| `messages` | `dm_conversations`, `dm_participants`, `direct_messages` | Bire bir mesajlaşma | auth, media, observations |
| `contests` | `contests`, `contest_categories`, `contest_participants`, `contest_entries`, `announcements`, `events`, `event_media` | Yarışmalar ve kategori kısıtları, duyurular, topluluk etkinlikleri | auth, badges, media, observations, species |
| `badges` | `badges`, `user_badges` | Rozet tanımları ve verilen rozetler | auth, contests |
| `events` (altyapı) | `outbox_events`, `processed_events` | Transactional outbox, tüketici idempotency'si | — |

Modüller arasındaki olay akışı (yayıncı ve tüketiciler Faz 2–4'te yazılacak):

```mermaid
flowchart LR
  OBS["observations"] -->|"durum + olay, aynı işlem"| OUTBOX[("outbox_events")]
  OUTBOX --> RELAY["Outbox relay"]
  RELAY --> MQ[["RabbitMQ"]]
  MQ -.->|"observation.verified"| AGENDA["agenda<br/>ajanda kaydı"]
  MQ -.->|"observation.verified"| SOCIAL["social<br/>takipçi akışı"]
  MQ -.->|"observation.verified"| MAP["map<br/>ısı haritası"]
  MQ -.->|"observation.verified"| BADGES["badges<br/>rozet kuralları"]
  MQ -.->|"observation.verified"| CONTESTS["contests<br/>yarışma girdileri"]
  MQ -.->|"doğrulama sonuçları"| NOTIF["notifications"]
```

### 3.3 Bağımlılık kuralları

1. `app/core` hiçbir modülü import etmez. Birden çok modülün paylaştığı
   değerler (`UserRole`, `ContentVisibility`, `LocationVisibility`)
   `app/core/enums.py`, uzamsal sabitler (`SRID_WGS84`,
   `MAX_SENSITIVE_H3_RESOLUTION`) `app/core/geo.py` içindedir.
2. Bir modül başka bir modülün modellerini ve tablolarını kullanmaz; okuma
   gerekiyorsa sahibi modülün servis arayüzünü çağırır. Faz 1'de hiçbir
   `models.py` başka bir modülü import etmez.
3. Modüller arası SQL JOIN ve `relationship()` yoktur. Modül içi ilişkiler
   `lazy="raise"` ile tanımlıdır; örtük (lazy) yükleme yerine sorgu açıkça
   yazılır.
4. Modüller arası yabancı anahtarlar **yalnızca referans bütünlüğü** içindir ve
   tablo adıyla (`sa.ForeignKey("users.id", ...)`) tanımlanır; Python import
   bağımlılığı doğurmaz. Her FK `ondelete` davranışını açıkça belirtir
   (bkz. [FK silme politikası](er-diagram.md#6-fk-silme-politikası)).
5. Bir modülün işleminin başka modüllerdeki yan etkileri (ajanda, akış, harita,
   rozet, bildirim) doğrudan çağrıyla değil, outbox üzerinden yayınlanan
   idempotent olaylarla tetiklenir.
6. Model içeren yeni bir modül `app/model_registry.py` dosyasına eklenir.
   Uygulama açılışta `configure_mappers()` çağırır; hatalı bir eşleme ilk
   sorguda değil açılışta hata verir.

## 4. Çalışma zamanı ve konteyner görünümü

```mermaid
flowchart LR
  subgraph CLIENTS["İstemciler (Faz 5)"]
    MOB["Flutter mobil istemci<br/>Android / iOS"]
    PANEL["Uzman onay paneli"]
  end

  subgraph BACKEND["Circuif backend (tek imaj)"]
    API["api<br/>FastAPI + uvicorn"]
    WORKER["worker<br/>Celery işçisi"]
    BEAT["beat<br/>Celery zamanlayıcı"]
    INIT["init (tek seferlik)<br/>alembic upgrade head<br/>bootstrap-storage"]
  end

  PG[("PostgreSQL 16<br/>PostGIS + pgvector")]
  REDIS[("Redis 7<br/>önbellek, hız sınırı,<br/>token denylist, görev sonuçları")]
  MQ[["RabbitMQ<br/>Celery broker + DLX"]]
  S3[("RustFS / S3<br/>originals: özel<br/>public: CDN kaynağı")]
  CDN["CDN"]
  EXT["Dış referans kaynakları<br/>(Faz 2)"]

  MOB -->|"HTTPS, JSON"| API
  PANEL -->|"HTTPS, JSON"| API
  MOB -->|"presigned POST ile yükleme,<br/>presigned GET ile özel görsel"| S3
  CDN -->|"herkese açık türevler"| MOB
  S3 --> CDN
  API --> PG
  API --> REDIS
  API -->|"görevler, olaylar"| MQ
  API -->|"presigned URL, yükleme terfisi"| S3
  BEAT -->|"periyodik görevler"| MQ
  MQ --> WORKER
  WORKER --> PG
  WORKER --> REDIS
  WORKER --> S3
  WORKER -.-> EXT
  INIT --> PG
  INIT --> S3
```

| Servis | Çalıştırılan | Görev |
| --- | --- | --- |
| `api` | `uvicorn app.main:app` | HTTP API (Faz 1: sağlık yoklamaları ve OpenAPI dokümanı). Durumsuzdur; yatay çoğaltılabilir. Sağlık kontrolü `/health/live` |
| `worker` | `celery ... worker -Q default,verification,fanout,badges,outbox,maintenance,heartbeat` | Arka plan görevleri. Görevler adlarına göre kuyruğa yönlenir (`circuif.<kuyruk>.<görev>`); kuyruklar ayrı olduğu için örneğin `verification` ayrı bir işçi havuzuna verilebilir. Sağlık kontrolü kendi düğümüne `celery inspect ping`. Durdurma süresi (`stop_grace_period`) 100 sn, sert görev süre sınırının (90 sn) üstündedir; çalışan görev Docker süreci öldürmeden biter |
| `beat` | `celery ... beat` | Periyodik görevler; Faz 1'de 30 saniyede bir işçi heartbeat'i. Sağlık kontrolü yoktur: beat yalnızca yayınlar, etkisi `/health/ready`'nin heartbeat kontrolünde görünür |
| `init` | `alembic upgrade head && python -m app.cli bootstrap-storage` | Şema migration'ları (5 sn kilit zaman aşımıyla); bucket'lar, public bucket'ın anonim okuma politikası, originals bucket'ındaki her politikanın kaldırılması ve `uploads/` yaşam döngüsü kuralı. Diğer backend servisleri bunun başarıyla bitmesini bekler |
| `postgres` | `infra/postgres`: `postgres:16-trixie` + PGDG `postgresql-16-postgis-3` ve `postgresql-16-pgvector` | İlk açılışta eklentileri ve `circuif_test` veritabanını hazırlar; `log_error_verbosity=terse` ile çalışır |
| `redis` | `redis:7.4-alpine` (AOF) | db 0: önbellek, hız sınırı, token denylist, heartbeat; db 1: Celery sonuçları; db 15: testler |
| `rabbitmq` | `rabbitmq:4.1-management-alpine` | Celery broker (`circuif` vhost; testler ayrı `circuif_test` vhost'unu kullanır), yönetim arayüzü |
| `rustfs` | `S3_IMAGE` (varsayılan `rustfs/rustfs:1.0.7`) | S3 uyumlu nesne depolama (S3 API 9000, web konsolu 9001); root olmayan `rustfs` kullanıcısıyla çalışır, veri `rustfs-data` volume'undadır ([ADR-11](#adr-11-geliştirme-s3-sunucusu-rustfs)) |

### 4.1 Kuyruklar

Tüm görev kuyrukları kalıcıdır ve `circuif` (direct) exchange'ine kuyruk
adıyla bağlıdır. Görev kuyrukları `x-dead-letter-exchange = circuif.dlx`
argümanını taşır.

| Kuyruk | İçerik | Not |
| --- | --- | --- |
| `default` | Başka bir kuyruğa yönlenmeyen görevler | DLX'e bağlı |
| `verification` | Doğrulama hattı (Faz 2) | DLX'e bağlı; ayrı işçi havuzuna verilebilir |
| `fanout` | Takipçi akışı dağıtımı (Faz 4) | DLX'e bağlı |
| `badges` | Rozet kuralları (Faz 4) | DLX'e bağlı |
| `outbox` | Outbox relay (Faz 2) | DLX'e bağlı |
| `maintenance` | Bakım işleri için ayrılmıştır; Faz 1'de görevi yoktur | DLX'e bağlı |
| `heartbeat` | `circuif.heartbeat.record` | En fazla 1 mesaj, ömrü bir heartbeat aralığı, DLX yok; her işçi tüketir ([bölüm 6.5](#65-heartbeat-kuyruğu)) |
| `circuif.dead_letter` | `circuif.dlx` (fanout) üzerinden gelen başarısız görev mesajları | Görev kuyruğu değildir; işçiler tüketmez ([bölüm 6.4](#64-yeniden-deneme-geri-çekilme-ve-dlx)) |

### 4.2 Sağlık yoklamaları

Uçtan uca canlılık zinciri Faz 1'de çalışır: beat, heartbeat görevini
RabbitMQ üzerinden `heartbeat` kuyruğuna koyar; görevi işleyen işçi Redis'e
zaman damgası yazar; `/health/ready` son heartbeat 3 aralıktan (90 sn) eskiyse
işçi kontrolünü `fail` olarak raporlar. PostgreSQL veya Redis erişilemezse
hazır olma yoklaması 503 döner (replika yük dengeleyiciden çıkarılır); nesne
depolama, broker veya işçi sorunları yalnızca ilgili özellikleri etkilediğinden
durum `degraded` (200) olur.

Yoklamanın maliyeti ve açıklığı sınırlıdır (`app/api/health.py`):

- Bir değerlendirme süreç başına 3 sn boyunca paylaşılır (`ReadinessCache`).
  Değerlendirme sürerken gelen bütün çağıranlar aynı görevi bekler; görev
  korunduğu (`asyncio.shield`) için bağlantısı kopan bir çağıran onu iptal
  edemez. Böylece yoklama veya saldırı trafiği her istekte bir veritabanı
  sorgusuna, S3 isteklerine ve yeni bir AMQP bağlantısına dönüşmez.
- Her kontrol 0,8 sn ile sınırlıdır; depolama kontrolü yeniden denemesiz, 0,5
  sn bağlantı/okuma zaman aşımlı ayrı bir istemci kullanır. Değerlendirme
  bütünüyle 1 sn'lik bir orkestratör zaman aşımına sığar; yoklamalar
  `timeoutSeconds >= 1` ile yapılandırılır.
- Hata ayrıntısı yalnızca hata sınıfı adı veya sabit bir mesajdır.
  `staging` ve `production` ortamlarında yanıt yalnızca her kontrolün durumunu
  içerir (sürüm, gecikme ve işçi ayrıntısı loglanır, döndürülmez). Yine de
  `/health/*` yalnızca yük dengeleyiciden veya orkestratörden erişilebilir
  olmalıdır.

### 4.3 Ortamlar, imajlar ve test yalıtımı

- **Backend imajı** (`backend/Dockerfile`) iki hedeflidir: `runtime` (üretim;
  yalnızca kilitli çalışma zamanı bağımlılıkları, root olmayan kullanıcı) ve
  `dev` (geliştirme araçları; compose kaynak ağacını bind mount eder).
  `runtime` hedefi `CIRCUIF_ENVIRONMENT=production` ile gelir: ortam
  değişkenini ayarlamayı unutan bir dağıtım geliştirme anahtarlarıyla sessizce
  çalışmaz, açılışta hata verir. Staging bu değeri açıkça değiştirir.
  İmajda `HEALTHCHECK` tanımlı değildir: aynı imaj API, işçi ve beat olarak
  çalışır ve yalnızca API HTTP sunar; sağlık kontrolleri servis başına
  tanımlanır.
- **PostgreSQL imajı** (`infra/postgres`) resmî, çok mimarili
  `postgres:16-trixie` imajının üzerine PGDG deposundan PostGIS 3 ve pgvector
  kurar; Apple Silicon makinelerde de yerel (arm64) olarak derlenir.
  `postgis/postgis` imajları yalnızca amd64 yayımlandığı için bırakılmıştır.
  Debian sürümü (trixie) aynı kaldığından glibc collation sürümü ve dolayısıyla
  mevcut metin indeksleri geçerliliğini korur. Tek init betiği
  (`20_circuif.sh`) bütün eklentileri `template1`, ana veritabanı ve test
  veritabanında etkinleştirir.
- **Satır sonları:** depo kökündeki `.gitattributes` metin dosyalarını her
  platformda LF olarak çıkarır (`* text=auto eol=lf`). CRLF ile çıkarılmış bir
  init betiği `/usr/bin/env: 'bash\r'` hatası verir ve yarım kurulmuş bir
  veritabanı volume'u bırakır; PostgreSQL imajı ayrıca betiklerdeki CR
  karakterlerini derlemede temizler.
- **Konteynerlere giden ayarlar:** yalnızca `docker-compose.yml` içindeki
  `x-backend-env` listesinde geçen `CIRCUIF_*` değişkenleri backend
  konteynerlerine aktarılır; `.env`'ye eklenen başka bir `CIRCUIF_*` satırı
  yalnızca host üzerindeki çalıştırmaları etkiler.
- **Test yalıtımı:** testler ayrı bir veritabanı (adı `_test` ile bitmek
  zorundadır, varsayılan `circuif_test`), ayrı Redis veritabanı (15) ve önek
  (`circuif-test`), ayrı RabbitMQ vhost'u (`circuif_test`) kullanır. İşçi
  çalıştıran testler adı `_test` ile bitmeyen bir vhost'u reddeder; böylece
  çalışan geliştirme işçisi test görevlerini, test işçisi de geliştirme
  görevlerini tüketmez. `make test` vhost'u ve izinlerini kendisi oluşturur
  (`make test-broker`). Nesne depolama testleri süreç içi S3 taklidiyle (moto)
  çalışır; `CIRCUIF_TEST_S3_ENDPOINT_URL` verildiğinde aynı testler geçici
  bucket'larda gerçek bir S3 sunucusuna karşı da koşar (compose içinde
  RustFS). moto POST politikasını, bucket politikasını ve koşullu kopyayı
  denetlemediği için bu davranışların testleri yalnızca gerçek sunucuda
  çalışır. Gerçek prefork işçi alt süreci başlatan testler `slow` olarak
  işaretlidir (`pytest -m "not slow"` atlar).

## 5. Gözlem oluşturma ve doğrulama akışı

Bu akış Faz 2–4'te uygulanacaktır; kullandığı tablolar, kuyruklar, depolama
primitifleri ve teslim garantileri Faz 1'de hazırdır. Olay adları temsilîdir
(testlerde `observation.submitted` biçimi kullanılır); kesin olay kataloğu
Faz 2'de `app/events/events.py` içinde tanımlanacaktır.

```mermaid
sequenceDiagram
  autonumber
  actor K as Kullanıcı
  participant M as Mobil istemci
  participant A as API (FastAPI)
  participant S as Nesne depolama
  participant D as PostgreSQL
  participant R as Outbox relay
  participant Q as RabbitMQ
  participant V as Doğrulama işçisi
  participant X as Dış referans
  actor U as Uzman
  participant C as Olay tüketicileri

  K->>M: Fotoğraf çek, konum ve zamanı onayla
  M->>A: Yükleme izni iste
  A->>D: media_assets (pending_upload)
  A-->>M: Presigned POST (uploads/ anahtarı, tür ve boyut imzalı, 5 dk)
  M->>S: Orijinali originals bucket'ına yükle (uploads/)
  M->>A: Gözlem oluştur (media_id, GPS, zaman, kategori, görünürlük)
  A->>S: Yüklemeyi terfi ettir (HEAD, tür ve boyut kontrolü, ETag'e bağlı kopya ingested/, uploads/ silinir)
  Note over A,D: Tek veritabanı işlemi
  A->>D: observations (pending, raw_location, istenen ve uygulanan görünürlük, H3 hücresi, hassasiyet) + outbox_events (observation.submitted)
  A-->>M: 202 Accepted (gözlem kimliği)
  R->>D: Bekleyen olayları oku (ORDER BY available_at, id)
  R->>Q: Yayınla (publisher confirm)
  R->>D: status = published
  Q->>V: observation.submitted
  V->>D: processed_events kontrolü, status = processing
  V->>S: ingested/ kopyasını oku, EXIF'siz türevleri yaz (herkese açık içerik public bucket'a, diğerleri özel derived/ önekine)
  V->>V: Kopya tespiti, görsel tanıma, bölge uyumu, içerik denetimi
  V->>X: Dış referans karşılaştırması
  opt Model veya dış kaynak erişilemiyor (FOG-4)
    V->>D: verification_logs (error), verification_attempts + 1
    V-->>Q: Geri çekilmeli yeniden deneme, gözlem kayıtlı kalır
  end
  alt Güven yüksek
    V->>D: verified + species_id + hassasiyet yeniden + verification_logs + outbox (observation.verified)
  else Güven yetersiz
    V->>D: expert_review + verification_logs
    U->>A: İnceleme kuyruğundan gözlemi aç ve karar ver
    Note over U,A: Hassas türde ham konum ve orijinal dosya yok, yalnızca H3 hücresi, bölge uyumu sonucu ve uzaklığı, EXIF'siz görüntü
    A->>D: verified veya rejected (version_id ile iyimser kilit) + outbox
  else Kopya veya uygunsuz içerik
    V->>D: rejected + rejection_reason + outbox
  end
  R->>Q: observation.verified
  par Ajanda
    Q->>C: journal_entries kaydı (observation_id benzersiz)
  and Akış
    Q->>C: Takipçi zaman çizelgelerine ekle (Redis)
  and Harita
    Q->>C: heatmap_cells upsert, harita önbelleğini geçersiz kıl
  and Rozet
    Q->>C: Rozet kurallarını değerlendir, user_badges
  and Bildirim
    Q->>C: notifications (dedupe_key)
  end
  Note over C,D: Her tüketici processed_events kaydını yan etkisiyle aynı işlemde yazar
```

Önemli noktalar:

- Kullanıcıya 202 yanıtı doğrulamayı beklemeden döner; ön değerlendirme
  `verification` kuyruğunda arka planda yürür (FOG-2). Model veya dış kaynak
  erişilemezse gözlem kaybolmaz, doğrulama servis döndüğünde tamamlanır (FOG-4).
- Yükleme formu süresi dolana kadar (varsayılan 5 dk) yeniden kullanılabilir.
  Bu yüzden hiçbir kontrol istemcinin yazabildiği `uploads/` anahtarını okumaz:
  API onaylanan yüklemeyi denetlediği ETag'e bağlı bir kopyayla `ingested/`
  anahtarına taşır ve sonraki bütün adımlar (özetler, model, türevler, uzman
  incelemesi) bu değişmez kopyayı kullanır
  ([bölüm 7.6](#76-fotoğraflar-bucketlar-ve-anahtar-alanları)).
- Hattın her adımı `verification_logs` tablosuna kural adı, sürümü, skoru,
  ağırlığı ve açıklamasıyla, deneme içindeki sırasını veren `seq` numarasıyla
  yazılır; denetim izi `(attempt, seq)` sırasıyla okunur. Uzman, kararın
  gerekçesini tek ekranda görür (FOG-7); uzman kararı `expert_decision` adımı
  olarak aynı tabloya eklenir.
- İki uzmanın aynı gözlemi eşzamanlı karara bağlaması `observations.version_id`
  iyimser kilidiyle yakalanır; ikinci karar sessizce birinciyi ezmez.
- Gözlem harita ve akış gibi herkese açık yüzeylere doğrulandıktan sonra
  çıkar; tür kesinleştiğinde konum hassasiyeti yeniden değerlendirilir
  ([bölüm 7.4](#74-genelleştirme-kuralı)).

## 6. Olay teslim semantiği

```mermaid
flowchart LR
  UC["Kullanım senaryosu<br/>(modül servisi)"] -->|"aynı işlem"| OB[("outbox_events<br/>status = pending")]
  OB --> RELAY["Outbox relay<br/>(Faz 2, outbox kuyruğu)"]
  RELAY -->|"hata: attempts + 1,<br/>available_at ileri"| OB
  RELAY -->|"publisher confirm"| EX{{"circuif exchange<br/>direct, durable"}}
  EX --> QV[["verification"]]
  EX --> QF[["fanout"]]
  EX --> QB[["badges"]]
  EX --> QD[["default"]]
  QV --> W["Celery işçisi<br/>acks_late, prefetch 1"]
  QF --> W
  QB --> W
  QD --> W
  W -->|"yan etki + processed_events,<br/>aynı işlem"| PG[("PostgreSQL")]
  W -->|"başarısız veya sert süre sınırı:<br/>reject, requeue yok"| DLX{{"circuif.dlx<br/>fanout"}}
  DLX --> DLQ[["circuif.dead_letter<br/>inceleme, elle yeniden oynatma"]]
```

### 6.1 Transactional outbox (Faz 1: tablo, Faz 2: relay)

- Bir kullanım senaryosu durum değişikliğini ve ürettiği olayları
  `outbox_events` tablosuna **aynı işlemde** yazar. Olay ancak ve ancak
  değişiklik commit edildiyse vardır; veritabanı ile kuyruk arasında çift
  yazma tutarsızlığı oluşmaz.
- Olay satırı: `id` (olay kimliği, UUIDv7), `aggregate_type` + `aggregate_id`,
  `event_type`, `event_version`, `payload`, `headers` (`correlation_id`,
  `causation_id`), `occurred_at`, `available_at`, `attempts`, `last_error`,
  `status` (`pending`, `published`, `dead`). Olay `payload`'ı kişisel veri
  (e-posta, ad, ham konum) değil yalnızca kimlikler taşır.
- Relay, `status = 'pending' AND available_at <= now()` satırlarını
  `ix_outbox_events_pending` kısmi indeksiyle bulur ve
  `ORDER BY available_at, id` sırasıyla yayınlar: bir işlemin bütün olayları
  aynı zaman damgasını taşır, aralarındaki sırayı süreç içinde kesin artan
  UUIDv7 `id` korur. Broker onayı (publisher confirm) alınca satır
  `published` olarak işaretlenir. Başarısız yayında `attempts` artırılır,
  `last_error` (maskelenmiş, bkz. [bölüm 8.6](#86-hata-ve-log-gizliliği))
  yazılır ve `available_at` ileri alınarak geri çekilme uygulanır. Yeniden
  deneme bütçesini tüketen satır `dead` olur; inceleme için saklanır ve
  kuyruğu tıkamaz.

### 6.2 En az bir kez teslim

Relay yayından sonra, satırı işaretlemeden çökebilir; işçi yan etkiyi
yazdıktan sonra, mesajı onaylamadan çökebilir. Bu yüzden teslim **en az bir
kez** (at-least-once) yapılır ve her tüketici idempotent olmak zorundadır.
Faz 1'de yapılandırılmış Celery ayarları (`app/workers/celery_app.py`,
`app/workers/base.py`):

| Ayar | Etki |
| --- | --- |
| `task_acks_late` | Mesaj görev bitince onaylanır; çöken işçinin görevi kaybolmaz |
| `task_default_delivery_mode = persistent`, `confirm_publish`, kalıcı kuyruklar | Broker yeniden başlasa da mesaj kaybolmaz; yayın broker tarafından onaylanır |
| `worker_prefetch_multiplier = 1` | Bir işçi aynı anda yalnızca işleyebileceği kadar mesaj alır |
| `task_acks_on_failure = False` | Hata veren görev (`SoftTimeLimitExceeded` dahil) yeniden kuyruğa alınmadan reddedilir ve DLX'e düşer |
| `task_retry_on_worker_lost`, `task_reject_on_worker_lost` | İşçi süreci ölen görev (`WorkerLostError`) `default_retry_delay` sonra en fazla `max_retries` kez yeniden denenir, ardından reddedilip dead-letter olur; zehirli mesaj döngüye giremez |
| `CircuifTask` + `DeadLetterOnTimeoutRequest` | Sert süre sınırında (`task_time_limit`) öldürülen `acks_late` görev requeue edilmeden reddedilir ve DLX'e düşer (`x-death` nedeni `rejected`). `CircuifTask` uygulamanın varsayılan görev sınıfıdır; heartbeat ve Celery'nin yerleşik görevleri de onu kullanır |
| `task_acks_on_timeout = True` | Yalnızca başka bir temel sınıfla tanımlanmış görevler için yedektir: Celery böyle bir görevi, büyük olasılıkla yine takılacağı için sonsuza dek yeniden kuyruğa almak yerine onaylar (mesaj düşer) |
| `worker_cancel_long_running_tasks_on_connection_loss` | Bağlantı koptuğunda yeniden teslim edilecek görev iki kez çalışmaz |

Ek kurallar:

- Başarısız görev loglanır ve sonucunu yok saymayan görevlerde `result_expires`
  (varsayılan 1 saat) boyunca sonuç deposunda `FAILURE` olarak durur
  (`TimeLimitExceeded`, `WorkerLostError` dahil).
- Sert süre sınırı öldürmesinde Celery hatayı hem `on_failure` hem
  `on_timeout` yolundan kaydeder; `task_failure` sinyali ve `Task.on_failure`
  iki kez çalışabilir. Faz 2'nin hata işleyicileri idempotent yazılır.
- Celery 5.7, yayımlayan süreçte görev kayıtlıysa o sürecin yumuşak/sert süre
  sınırlarını mesaja yazar ve işçi bunlara uyar. API, outbox relay, beat ve
  işçiler bu yüzden aynı `CIRCUIF_BROKER__TASK_SOFT_TIME_LIMIT_SECONDS` ve
  `CIRCUIF_BROKER__TASK_TIME_LIMIT_SECONDS` değerleriyle çalışır.
- Prefork havuzu ölen bir alt süreci çoğunlukla hemen fark eder; bu anlık
  bildirim kaçarsa ölümü 5 sn'de bir çalışan havuz bakımı yakalar. Sert süre
  sınırı bu aralıktan kısa olan bir görevde ölen süreç bu yüzden
  `WorkerLostError` yerine `TimeLimitExceeded` olarak raporlanabilir ve
  yeniden denenmeden dead-letter olur. Varsayılan 90 sn sınırda bu durum
  oluşmaz.
- Sert süre sınırında dead-letter ve işçi süreci ölünce yeniden deneme ve
  ardından dead-letter davranışları, gerçek bir prefork işçi alt süreci
  başlatan entegrasyon testleriyle doğrulanır.

### 6.3 İdempotent tüketiciler

- Tüketici, olayı işlemeden önce `processed_events (consumer, event_id)`
  satırını `INSERT ... ON CONFLICT DO NOTHING` ile ekler; satır eklenmediyse
  olay daha önce işlenmiştir ve atlanır. Bu ekleme yan etkiyle **aynı işlemde**
  yapılır: ya ikisi birden kalıcı olur ya hiçbiri.
- Doğal idempotency anahtarları ikinci bir koruma katmanıdır:
  `journal_entries.observation_id` benzersiz, `notifications (user_id, dedupe_key)`
  benzersiz, `user_badges (user_id, badge_id, context_key)` benzersiz.
- Sayaç artıran yan etkiler (ör. `heatmap_cells.observation_count`) doğası
  gereği idempotent değildir; bu tüketicilerde `processed_events` koruması
  zorunludur.
- Farklı işlemlerin olayları arasında genel bir sıra garantisi yoktur;
  tüketiciler olaydaki kimliklerle kaydın güncel durumunu okur.
- `processed_events.processed_at` indeksi, eski işaretlerin periyodik
  temizliği içindir.

### 6.4 Yeniden deneme, geri çekilme ve DLX

- Geçici hatalar (model, dış referans, ağ) görev düzeyinde geri çekilmeli
  yeniden denenir (Faz 2); gözlem bu sırada kayıtlı kalır, deneme sayısı
  `observations.verification_attempts`, son hata (maskelenmiş)
  `last_verification_error` sütunundadır.
- Kalıcı hatalar mesajı reddeder: görev kuyrukları `x-dead-letter-exchange`
  ile `circuif.dlx` (fanout) exchange'ine bağlıdır, mesaj `circuif.dead_letter`
  kuyruğunda inceleme ve elle yeniden oynatma için bekler. Bu kuyruk bir görev
  kuyruğu değildir, işçiler onu tüketmez (Faz 1'de bir consumer bootstep'i
  tarafından tanımlanır).
- Faz 1'de `circuif.dead_letter` kuyruğunun uzunluk sınırı ve derinlik
  izlemesi yoktur. Heartbeat'ler artık bu kuyruğa düşmediği için büyümenin tek
  kaynağı gerçek görev hatalarıdır. Mevcut kuyruğa sonradan argüman eklemek
  `PRECONDITION_FAILED` verir; sınır bu yüzden bir RabbitMQ policy'si (ör.
  `max-length` ve uzun bir `message-ttl`) olarak, derinlik izlemesiyle birlikte
  Faz 5'te eklenir. Testlerin kendi vhost'undaki ölü mektuplar
  `rabbitmqctl purge_queue -p circuif_test circuif.dead_letter` ile
  temizlenebilir.
- Loglar yapılandırılmıştır (structlog); görev kimliği ve adı her log satırına
  eklenir, `correlation_id` olay başlığıyla taşınır.

### 6.5 Heartbeat kuyruğu

- Beat, `circuif.heartbeat.record` görevini
  `CIRCUIF_BROKER__HEARTBEAT_INTERVAL_SECONDS` (varsayılan 30 sn) aralıkla
  yayınlar. Görev, ayrılmış ve kalıcı `heartbeat` kuyruğuna gider: exchange
  `circuif` (direct), yönlendirme anahtarı `heartbeat`, `x-message-ttl` =
  aralık (ms), `x-max-length = 1`, `x-overflow = drop-head`, dead-letter
  exchange yok.
- Bir heartbeat, daha yenisi geldiğinde ya da bir aralıktan eskidiğinde
  değersizdir; kuyruk yalnızca en yeni mesajı tutar. Süresi dolan, yerine
  yenisi gelen veya başarısız olan heartbeat (ör. işçiler kapalıyken veya Redis
  kesintisinde) düşürülür; `circuif.dead_letter` kuyruğunu doldurup gerçek
  hataları gömmez.
- Her işçi `-Q`/`-X` seçimlerinden bağımsız olarak heartbeat kuyruğunu tüketir
  (`ConsumeHeartbeatQueue` bootstep'i). Görevi işleyen işçi Redis'teki
  `<önek>:workers:heartbeat` hash'ine `{hostname: ISO-8601 UTC zamanı}` yazar.
- Aralığı değiştirmek: RabbitMQ kuyruk argümanlarını değiştirmeye izin vermez.
  İşçi açılışta kuyruğu mevcut argümanlarla tanımlar; TTL farklıysa kuyruğu
  silip yeniden tanımlar (`heartbeat_queue_replaced` uyarısı). İşçiler ve beat
  birlikte yeniden başlatılmalıdır: kademeli geçişte eski aralıktaki işçiler
  `PRECONDITION_FAILED` ile çıkar (onaylanmamış görevleri yeniden teslim
  edilir) ve beat, işçilerle aynı aralıkla çalışana kadar heartbeat
  yayımlayamaz. Broker o anda erişilemiyorsa işçi `heartbeat_queue_not_checked`
  uyarısını loglar ve çalışmaya devam eder.

## 7. Konum gizliliği tasarımı

Nadir ve endemik türlerin hassas konumlarının paylaşılması doğa tahribatı
riski doğurur. FOG-6 gereği ham GPS koordinatları istemciye gönderilmez;
genelleştirme sunucuda, kilometre ölçeğinde yapılır.

```mermaid
flowchart LR
  GPS["Cihaz GPS veya EXIF<br/>ham koordinat ve yükseklik"] --> API["API: gözlem oluşturma"]
  API --> RAW[("observations.raw_location, altitude_m<br/>HASSAS: deferred + raiseload")]
  API --> GEN["Konum genelleştirme<br/>H3, sunucuda, ortak bileşen"]
  SENS["species_encyclopedia<br/>is_location_sensitive"] -->|"anlık görüntü"| SNAP["observations<br/>is_location_sensitive"]
  SNAP --> GEN
  PREF["user_settings.location_precision<br/>requested_location_visibility"] --> GEN
  GEN --> PUB[("public_location, public_altitude_m<br/>kesin, H3 merkezi veya NULL")]
  GEN --> GRID[("generalized_grid_id<br/>H3 hücresi, hassasta res 6 veya kaba")]
  GRID -->|"üst hücre"| HEAT[("heatmap_cells<br/>res 4, 5, 6")]
  RAW -.->|"yalnızca undefer() ile"| SRV["Doğrulama işçisi<br/>bölge uyumu, kopya tespiti"]
  SRV -->|"bölge uyumu sonucu ve uzaklık"| PANEL["Uzman paneli<br/>hassas türde yalnızca türetilmiş bilgi"]
  GRID --> PANEL
  PUB --> CLIENT["İstemci: harita, akış"]
  HEAT --> CLIENT
  PHOTO["Orijinal fotoğraf<br/>EXIF GPS içerebilir"] --> UPL[("originals: uploads/<br/>istemci yazar, hiç sunulmaz")]
  UPL -->|"terfi, ETag'e bağlı kopya"| ING[("originals: ingested/<br/>sunucu kopyası, özel")]
  ING --> DERIV["Türev üretimi<br/>EXIF temizlenir"]
  DERIV -->|"herkese açık içerik"| PUBB[("public: derived/<br/>CDN kaynağı")]
  DERIV -->|"mesaj, takipçilere özel, gizli"| PRIV[("originals: derived/<br/>kısa ömürlü presigned GET")]
  DERIV -->|"EXIF'siz görüntü"| PANEL
  PUBB --> CLIENT
  PRIV --> CLIENT
```

### 7.1 Veri modeli

| Öğe | Rol |
| --- | --- |
| `observations.raw_location` | Ham GPS noktası. Hassas sütun: yalnızca sunucu tarafında (doğrulama işçileri) açıkça `undefer()` edilerek okunur; hiçbir herkese açık yanıta serileştirilmez ve hassas türlerde uzman paneline de gönderilmez ([bölüm 7.5](#75-uzman-paneli-ve-hassas-türler)) |
| `observations.altitude_m` | Ham GPS yüksekliği. Hassas sütun: herkese açık bir yükselti modeliyle birleştirildiğinde genelleştirilmiş hücreyi bir eş yükselti şeridine daraltır |
| `observations.public_altitude_m` | Başkalarının görebileceği yükseklik; yalnızca `exact` konumda dolu olabilir (CHECK) |
| `media_assets.exif` | Ham EXIF (GPS içerebilir); hassas sütun |
| `observations.requested_location_visibility` | Kullanıcının seçimi: `exact`, `generalized` veya `hidden` |
| `observations.location_visibility` | Uygulanan görünürlük. İstenenden hiçbir zaman daha az gizli olamaz (CHECK, sıra `exact < generalized < hidden`); platform istenenden fazlasını gizleyebilir ve seçim ayrı saklandığı için sonradan kullanıcının seçimine geri dönülebilir |
| `observations.is_location_sensitive` | Gözlemin atandığı türün hassasiyetinin anlık görüntüsü. Servisler yüklemede (önerilen türden), model tahmininden sonra ve doğrulamada yazar; tür bilinene kadar gözlem hassas sayılır (fail-closed). CHECK: hassas gözlem `exact` olamaz ve en fazla çözünürlük 6 kullanır |
| `observations.public_location` | Herkese açık nokta: kesin nokta, H3 hücre merkezi ya da (gizliyse) NULL. CHECK kısıtı `hidden` ile NULL'u birbirine bağlar |
| `observations.generalized_grid_id`, `grid_resolution` | H3 hücresi (int64) ve çözünürlüğü; bir CHECK ikisinin uyumunu korur. Konum gizli olsa bile doldurulur, böylece toplama ve bölgesel sorgular ham noktaya hiç ihtiyaç duymaz. Bu yüzden `hidden` konumlarda ne bu değer ne de ondan türetilen bir hücre hiçbir yanıta yazılır (Faz 2 serileştirici kuralı) |
| `user_settings.location_precision` | Kullanıcının yeni gözlemleri için varsayılan görünürlüğü |
| `species_encyclopedia.is_location_sensitive` | Hesaplanan sütun: endemik, koruma altında veya IUCN VU/EN/CR. Hassasiyet kuralının tek doğruluk kaynağı |
| `heatmap_cells` | Yalnızca H3 hücresi başına sayılar; ham koordinat içermez. `is_sensitive` türden kopyalanır; hassas satırlar en fazla çözünürlük 6'dadır (CHECK) |
| `moderation_reports.reason = sensitive_location` | Hassas konumu ifşa eden içerik için şikâyet nedeni |

### 7.2 Yapısal korumalar (Faz 1)

- `sensitive_column()` sütunu **deferred + raiseload** olarak eşler: nesne
  varsayılan biçimde yüklendiğinde değer gelmez ve erişim denemesi
  `InvalidRequestError` yükseltir. Ham konumu okumak için sorguda açıkça
  `undefer(Observation.raw_location)` yazmak gerekir; böylece örtük yükleme
  yoluyla yanlışlıkla serileştirme engellenir. Açık sorgular
  (`select(Observation.raw_location)`, tablo üzerinde Core `select`,
  `ST_AsGeoJSON(raw_location)` gibi projeksiyonlar, `undefer()` edilmiş bir
  nesne) bu korumanın dışındadır; bu nedenle şema düzeyinde ikinci bir koruma
  Faz 2'de eklenir (aşağıda).
- `iter_sensitive_columns()` hassas sütunları metadata'dan listeler; bir test
  hassas sütun kümesinin tam olarak `observations.raw_location`,
  `observations.altitude_m` ve `media_assets.exif` olduğunu doğrular.
- Veritabanı kısıtları kuralı servis hatalarına karşı da korur: hassas gözlem
  kesin konumla veya çözünürlük 6'dan ince hücreyle, hassas ısı haritası
  satırı çözünürlük 6'dan ince hücreyle saklanamaz; saklanan her H3 indeksi
  bildirilen çözünürlükte bir hücre olmak zorundadır; uygulanan görünürlük
  istenenden az gizli olamaz; `public_altitude_m` yalnızca kesin konumda
  doludur (bkz. [CHECK kısıtları](er-diagram.md#71-check-kısıtları)).
  Sınırın tek kaynağı `MAX_SENSITIVE_H3_RESOLUTION` (6) sabitidir.
- Harita noktaları `public_location` (GiST indeksli), ısı haritası
  `heatmap_cells` üzerinden okunur; ikisi de ham koordinat içermez.
- Veritabanı hataları ve loglar bağlı parametreleri ve başarısız satırı
  göstermez ([bölüm 8.6](#86-hata-ve-log-gizliliği)).

Faz 2'de eklenecek korumalar:

- **Şema düzeyinde koruma:** herkese açık yanıt şemaları alan izin listesiyle
  tanımlanır; `iter_sensitive_columns()` adlarını (`raw_location`,
  `altitude_m`, `exif`) yasaklayan bir temel şema ve `app.openapi()`
  bileşenlerinde bu alanların bulunmadığını doğrulayan bir test (FOG-6).
- **Serileştirici kuralı:** `location_visibility = 'hidden'` iken
  `generalized_grid_id` ve ondan türetilen hiçbir hücre çıktıya yazılmaz.

### 7.3 H3 çözünürlükleri

| Kullanım | Ayar (`CIRCUIF_GEO__...`) | H3 çözünürlüğü | Ortalama hücre alanı | Ortalama kenar |
| --- | --- | --- | --- | --- |
| Hassas tür | `sensitive_h3_resolution` | 6 (en fazla 6) | ≈ 36,1 km² | ≈ 3,7 km |
| Kullanıcının genelleştirdiği konum | `generalized_h3_resolution` | 7 | ≈ 5,2 km² | ≈ 1,4 km |
| Isı haritası | `heatmap_h3_resolutions` | 4, 5, 6 | ≈ 1770 / 253 / 36,1 km² | ≈ 26 / 9,9 / 3,7 km |

Yapılandırma doğrulaması üç değişmezi korur: hassas çözünürlük
`MAX_SENSITIVE_H3_RESOLUTION` (6) değerinden ince olamaz; hassas çözünürlük
kullanıcı genelleştirmesinden ince olamaz; ısı haritası çözünürlükleri hassas
çözünürlükten ince olamaz. Böylece ısı haritası, genelleştirilmiş noktanın
gizlediği ayrıntıyı hiçbir yakınlaştırma düzeyinde açığa çıkaramaz ve ısı
haritası hücreleri `generalized_grid_id` değerinin üst hücreleri olarak ham
noktaya dönmeden hesaplanabilir. Aynı sınır veritabanında CHECK kısıtlarıyla
da korunur; yapılandırma değişikliği hassas türler için daha ince hücre
yayımlatamaz.

### 7.4 Genelleştirme kuralı

Genelleştirme `observations` modülünde tek bir bileşende uygulanır (Faz 2;
planlanan yer `app/modules/observations/geo.py`). Gözlem oluşturan API
servisi, doğrulama anında hassasiyeti yeniden değerlendiren Celery doğrulama
görevleri, tür hassasiyeti değiştiğinde çalışan yeniden genelleştirme görevi
ve uzman inceleme uç noktaları aynı fonksiyonları çağırır; mobil uygulama ve
uzman paneli sonuca API üzerinden erişir (FOG-9). Kopya tespiti (pHash/dHash
ve gömme benzerliği) aynı şekilde `media` modülünde tek bileşendir (planlanan
yer `app/modules/media/dedup.py`) ve hem API hem doğrulama işçisi tarafından
kullanılır. İşçi içinde ikinci bir kopya yazılmaz. Paylaşılan sabitler
(`MAX_SENSITIVE_H3_RESOLUTION`, `SRID_WGS84`) zaten `app/core/geo.py`
içindedir.

1. İstenen görünürlük kullanıcının seçimidir (varsayılanı
   `user_settings.location_precision`) ve `requested_location_visibility`
   sütununa yazılır.
2. Hassasiyet gözlemin `is_location_sensitive` anlık görüntüsünden okunur;
   tür bilinene kadar gözlem hassas sayılır.
3. Hassas gözlemde uygulanan görünürlük en az `generalized` olur ve hücre
   çözünürlüğü `sensitive_h3_resolution` (6, ≈ 36 km²) olur; `hidden`
   istenmişse gizli kalır. Hassas olmayan gözlemde istenen görünürlük
   uygulanır; hücre çözünürlüğü `generalized_h3_resolution` (7, ≈ 5,2 km²)
   olur.
4. `public_location`: `exact` ise ham nokta, `generalized` ise H3 hücre
   merkezi, `hidden` ise NULL. `public_altitude_m` yalnızca `exact` iken
   doldurulur.
5. Tür doğrulamada kesinleştiği için hassasiyet model tahmininden sonra ve
   doğrulama anında yeniden değerlendirilir; gözlem herkese açık yüzeylere
   doğrulandıktan sonra çıkar. Bir türün hassasiyeti sonradan değişirse (ör.
   IUCN durumu güncellenir) `species` modülü bir alan olayı yayınlar ve bir
   işçi etkilenen gözlemleri ve ısı haritası satırlarını yeniden
   genelleştirir; modüller arası veritabanı tetikleyicisi kullanılmaz.
   Hassasiyet kalkarsa uygulanan görünürlük, ayrı saklanan kullanıcı seçimine
   geri döner.
6. CHECK kısıtları bu kuralı ihlal eden satırı veritabanında reddeder; bir
   servis hatası bile hassas bir gözlemi kesin konumla saklayamaz.

### 7.5 Uzman paneli ve hassas türler

Kullanıcı kararı gereği uzman paneli hassas türlerin ham GPS konumunu görmez.
Uzman inceleme uç noktaları (Faz 2), hassas bir gözlem için
(`is_location_sensitive`; tür belli değilse hassas sayılır) yalnızca türetilmiş
bilgi döndürür:

- H3 hücresi (`generalized_grid_id`, çözünürlük 6 veya daha kaba) ve hücre
  merkezi;
- bölge uyumu kuralının sonucu ve gözlemin türün yayılış alanına
  (`habitat_polygon`) uzaklığı. Doğrulama işçisi bunu ham noktayla sunucu
  tarafında hesaplar ve `verification_logs` satırına (`outcome`, `score`,
  `details`) yazar; `details` alanına ham koordinat yazılmaz;
- EXIF'i temizlenmiş görüntü türevi. EXIF'inde GPS bulunabilecek orijinal
  dosya (`ingested/`) ve `media_assets.exif` uzmana açılmaz.

`raw_location` ve `altitude_m` yalnızca doğrulama işçisinin sunucu tarafı
hesaplarında kullanılır. Hassas olmayan türlerin incelemesinde ekranda hangi
konum bilgisinin gösterileceği Faz 2'de inceleme uç noktalarıyla birlikte
belirlenir; hassas türler için kural bir testle korunur.

### 7.6 Fotoğraflar: bucket'lar ve anahtar alanları

İki bucket vardır. Özel `originals` bucket'ında hiçbir bucket politikası
bulunmaz ve anahtarları birbirine karışmayan üç alandadır (`KeySpace`).
`public` bucket'ı anonim `s3:GetObject` izni verir (listeleme yok) ve CDN'in
kaynağıdır.

| Bucket / önek | Kim yazar | İçerik | Nasıl sunulur |
| --- | --- | --- | --- |
| `originals` / `uploads/` | İstemci, presigned POST formuyla | Onaylanmamış orijinal yüklemeler | Hiç sunulmaz ve hiçbir kontrol okumaz; yaşam döngüsü kuralı 1 gün sonra siler |
| `originals` / `ingested/` | Yalnızca sunucu (`promote_upload()`) | Onaylanmış yüklemenin değişmez kopyası; EXIF GPS içerebilir. `media_assets.object_key` bu kopyayı gösterir | Sunucu tarafı işleme; gerektiğinde kısa ömürlü presigned GET (hassas türlerde uzmana açılmaz) |
| `originals` / `derived/` | Yalnızca sunucu | Herkese açık olmayan içeriğin EXIF'siz türevleri | Kısa ömürlü presigned GET; erişim her istekte denetlenir |
| `public` / `derived/` | Yalnızca sunucu | Herkese açık içeriğin ve sistem varlıklarının EXIF'siz türevleri | Anonim okuma, `public_url()` (üretimde CDN) |

**Yükleme ve terfi** (`app/core/storage.py`):

1. API anahtarı `build_upload_key()` ile üretir:
   `uploads/<purpose>/<yyyy>/<mm>/<owner_id|system>/<media_id>.<ext>`.
   Anahtarın hiçbir parçası kullanıcıdan gelmez.
2. `create_presigned_upload()` yalnızca bu biçimdeki anahtarlar için form
   imzalar. İmzalı politika anahtarı, uzantıyla eşleşen tam `Content-Type`
   değerini ve boyut aralığını (en fazla 15 MiB) sabitler. Form
   `CIRCUIF_STORAGE__UPLOAD_PRESIGN_TTL_SECONDS` (varsayılan 300 sn, en fazla
   3600 sn) süresince geçerlidir ve bu süre içinde yeniden kullanılabilir.
3. İstemci yüklemeyi onaylayınca API `promote_upload()` çağırır: HEAD ile tür
   ve boyutu yeniden denetler, nesneyi denetlediği ETag'e bağlı
   (`CopySourceIfMatch`) olarak `ingested/` anahtarına kopyalar ve `uploads/`
   anahtarını siler. Arada formun yeniden kullanılmasıyla değişen yükleme
   `UploadChangedError` ile reddedilir; terfiden sonra kullanılan form yalnızca
   `uploads/` altında sahipsiz bir nesne bırakır ve `ingested/` kopyaya
   dokunamaz.
4. Özetler, kopya tespiti, model değerlendirmesi, türev üretimi ve inceleme
   yalnızca `ingested/` kopyasını okur. `presigned_download_url()`, `uploads/`
   anahtarları için URL üretmeyi reddeder.

İzin verilen türler JPEG, PNG, WebP ve HEIC'tir. HEIC (iPhone kameralarının
varsayılanı) çözücüsü `pillow-heif` bağımlılığıdır; medya hattı işçi
açılışında `pillow_heif.register_heif_opener()` çağırır (Faz 2).

**Türevlerin yeri** (`derivative_bucket(purpose, visibility)`):

| Amaç (`MediaPurpose`) | Türevlerin bucket'ı |
| --- | --- |
| `message` | Her zaman özel (`originals`, `derived/`); görünürlük ne olursa olsun |
| `observation`, `post` | İçerik `public` ise `public`; `followers` ve `private` ise özel |
| `avatar`, `species_reference`, `badge_icon`, `contest_cover`, `event_gallery` | `public` |
| Bilinmeyen amaç | Hata: yeni bir amaç sessizce herkese açık olamaz |

- Türev anahtarı
  `derived/<purpose>/<yyyy>/<mm>/<owner_id|system>/<media_id>/<variant>.<ext>`
  iki bucket'ta da aynıdır; içeriğin görünürlüğü değişirse türev diğer
  bucket'a kopyalanır ve eskisi silinir.
- `media_assets.variants` her türevi
  `{"<ad>": {"bucket": "originals" | "public", "key": "derived/..."}}`
  biçiminde tutar.
- Presigned GET URL'leri `CIRCUIF_STORAGE__PRESIGN_TTL_SECONDS` (varsayılan
  300 sn, en fazla 7 gün) kadar geçerlidir.

**Sunucu adresi ve istemci adresi:**

- Sunucu S3'e `CIRCUIF_STORAGE__ENDPOINT_URL` ile erişir (compose içinde
  `http://rustfs:9000`). İstemcilere verilen URL'ler ayrı bir istemciyle
  `CIRCUIF_STORAGE__PRESIGN_ENDPOINT_URL` adresi için imzalanır (verilmemişse
  `endpoint_url` kullanılır). SigV4 host'u da imzaladığı için URL sonradan
  başka bir adrese çevrilemez. İmzalama yerel bir HMAC hesabıdır; bu adrese
  sunucudan erişilmesi gerekmez.
- Geliştirmede değer, istemcinin gerçekten ulaşabildiği adrese göre seçilir:
  bu bilgisayardaki tarayıcı için `http://localhost:9000` (compose
  varsayılanı); Android emülatörü için `http://10.0.2.2:9000` (emülatörde
  10.0.2.2 bilgisayarın 127.0.0.1 adresidir, portların loopback'e bağlı olması
  yeterlidir); aynı ağdaki fiziksel telefon için `http://<LAN-IP>:9000` ve
  `CLIENT_BIND_ADDRESS=<LAN-IP>` (yalnızca API ve S3 API portlarını taşır;
  yalnızca güvenilen ağlarda). Üretimde S3 veya CDN alan adı yazılır.
- `public_url()` `CIRCUIF_STORAGE__PUBLIC_BASE_URL` adresini (üretimde CDN)
  kullanır; compose bu değeri `<presign adresi>/circuif-public` olarak türetir,
  böylece ikisi hep tutarlıdır. Değer yoksa presign adresi kullanılır.

**Bucket hazırlığı** (`python -m app.cli bootstrap-storage`, `init`
servisi): eksik bucket'ları oluşturur; public bucket'a anonim okuma
politikasını uygular; originals bucket'ından her politikayı kaldırır (biri
elle açmış olsa bile gizliliği yeniden sağlar); originals bucket'ının yaşam
döngüsü yapılandırmasının sahibidir ve onu değiştirir: `uploads/` nesneleri ve
tamamlanmamış çok parçalı yüklemeler 1 gün sonra silinir, böylece EXIF GPS
taşıyan terk edilmiş fotoğraflar birikmez. `originals_bucket` ile
`public_bucket` aynı ad olamaz (yapılandırma doğrulaması).

Anahtardaki sahip segmenti her nesnenin kime ait olduğunu anahtardan
doğrulamayı sağlar; KVKK silmesinde nesneler `media_assets.owner_id` üzerinden
bulunur ([ADR-04](#adr-04-hesap-silme-kvkk-anonimleştirmesi)).

## 8. Güvenlik

Kimlik uç noktaları, FastAPI bağımlılıkları ve oturum yönetimi (refresh token
rotasyonu, yeniden kullanım tespiti, `token_version` karşılaştırması) Faz 2'de
`auth` modülünde yazılacaktır. Faz 1'de `app/core/security.py` ve
`app/core/redis.py` içinde hazır olan ve birim testleriyle doğrulanan
primitifler şunlardır: Argon2id özetleme ve parola politikası, JWT
kodlayıcı/çözücü, `jti` denylist'i, refresh token üreteci ve özetleyicisi,
RBAC eşlemesi ve hız sınırlayıcı.

### 8.1 İletim ve yüzey

- Üretimde TLS, API'nin önündeki ters vekilde (reverse proxy) veya yük
  dengeleyicide sonlandırılır; uvicorn güvenilen vekilleri
  `FORWARDED_ALLOW_IPS` ile tanır. Geliştirme ortamında portlar yalnızca
  `127.0.0.1` adresine bağlanır; yalnızca API ve S3 API portları fiziksel
  telefon testi için `CLIENT_BIND_ADDRESS` ile bir LAN IP'sine taşınabilir.
  Veritabanı, Redis, RabbitMQ ve RustFS konsolu her durumda loopback'te kalır.
- Her ortamda yapılandırma doğrulaması şunları reddeder: algoritmaya göre kısa
  JWT anahtarı (HS256/HS384/HS512 için en az 32/48/64 bayt,
  `HMAC_MIN_KEY_BYTES`, RFC 7518); aynı adlı `originals` ve `public`
  bucket'ları; 6'dan ince hassas H3 çözünürlüğü.
- `staging` ve `production` ortamlarında uygulama açılışta ayrıca şunları
  reddeder: geliştirme varsayılanı JWT anahtarı, refresh token pepper'ı veya
  depolama parolası; 32 karakterden kısa JWT anahtarı veya pepper; `debug`
  modu; `database.echo` (SQL'i loglar); `*` CORS kaynağı.
- Üretim imajı `CIRCUIF_ENVIRONMENT=production` ile gelir; ortam değişkeni
  unutulsa da geliştirme anahtarlarıyla çalışmaz
  ([bölüm 4.3](#43-ortamlar-imajlar-ve-test-yalıtımı)).
- OpenAPI dokümanı (`/docs`, `/redoc`, `/openapi.json`) `production`
  ortamında kapalıdır.
- Hatalar RFC 9457 `application/problem+json` biçimindedir; istemciye kararlı
  bir `code` döner, beklenmeyen hatalar iç ayrıntı göstermeden 500 olur.
  Sağlık yoklaması hata ayrıntısı olarak yalnızca hata sınıfı adı verir;
  `staging` ve `production` ortamlarında yalnızca kontrol durumlarını döndürür
  ([bölüm 4.2](#42-sağlık-yoklamaları)).
- Backend konteynerleri (api, worker, beat, init) root olmayan kullanıcıyla
  çalışır; backend imajı UID 0 ile derlenmeyi reddeder. RustFS de root olmayan
  `rustfs` kullanıcısıyla (UID 10001) çalışır; postgres, redis ve rabbitmq
  ayrıcalıklarını kendi giriş betiklerinde bırakır.

### 8.2 Parolalar

- **Argon2id** (RFC 9106 ikinci önerilen profil): `t = 3`, `m = 64 MiB`,
  `p = 4`, 32 bayt özet, 16 bayt tuz. Parametreler değişince
  `needs_rehash()` eski özetleri tespit eder.
- Parola Unicode NFKC ile normalize edilir ve özetlenir. Politika NIST SP
  800-63B'yi izler: en az 10, en fazla 256 karakter; karakter sınıfı kuralı
  yoktur. Reddetme nedenleri (`PasswordIssue`): `too_short`, `too_long`,
  `too_common`, `repetitive`, `sequential`, `contains_email`. En fazla
  uzunluğu aşan parola başka hiçbir kontrol yapılmadan `too_long` ile
  reddedilir.
- Karşılaştırmalar katlanmış bir biçimde yapılır: NFKC, Türkçe büyük İ'nin
  i'ye eşlenmesi, büyük/küçük harf katlama, aksanların atılması ve noktasız
  ı'nın i'ye eşlenmesi. "Şifre", "SIFRE" ve "sifre" aynı sayılır.
- `too_common`: engel listesi SecLists
  `Passwords/Common-Credentials/xato-net-10-million-passwords-100000.txt`
  listesinden türetilmiştir (MIT lisansı, Daniel Miessler; lisans metni
  `app/core/data/SECLISTS_LICENSE.txt`). Listenin 8 karakter ve üzeri
  girdileri katlanmış biçimde saklanır (38 451 girdi); el ile tutulan Türkçe ve
  bağlam kelimeleri (`app/core/data/context_passwords.txt`) ile birlikte
  toplam 38 513 girdidir. Liste paket verisidir ve ilk kullanımda bir kez
  yüklenir. Baştaki/sondaki rakam ve noktalama ile yaygın karakter
  ikameleri (`p@ssw0rd`, `1` hem i hem l olarak) çözülerek karşılaştırılır;
  `circuif` parolanın herhangi bir yerinde geçerse reddedilir.
- `repetitive`: en fazla iki farklı karakter (`aaaaaaaaaa`, `1212121212`) ya da
  en fazla 4 karakterlik bir bloğun tekrarı (`abcabcabcabc`).
- `sequential`: parolanın en az %75'i, rakamlar, sayı satırı, Latin ve Türk
  alfabeleri, ABD QWERTY satırları ve Türkçe Q ile F klavye satırlarında
  (iki yönde) komşu en az 3 karakterlik dizilerden oluşuyorsa.
- `contains_email`: e-postanın yerel kısmını içeren parola.
- Var olmayan hesapta `dummy_verify()` aynı süreyi harcar; yanıt süresi
  hangi e-postaların kayıtlı olduğunu ele vermez.
- İhlal edilmiş parola veritabanlarına çevrim içi sorgu (ör. k-anonimlikli
  HIBP aralık sorgusu) Faz 1'de yoktur; dış bağımlılık ve servis kesintisinde
  davranış kararı gerektirdiği için Faz 2'de kimlik servisiyle birlikte
  değerlendirilir.

### 8.3 Oturum: access ve refresh token'ları

| Öğe | Tasarım |
| --- | --- |
| Access token | HMAC JWT (varsayılan HS256), 15 dk. Talepler: `sub`, `role`, `ver`, `jti`, `iat`, `nbf`, `exp`, `iss`, `aud`, `typ`. Doğrulamada algoritma sabitlenir (`alg: none` ve algoritma karışıklığı reddedilir), tüm talepler zorunludur, 10 sn saat kayması toleransı vardır; anahtar uzunluğu algoritmaya göre hem yapılandırma yüklenirken hem kodlayıcı kurulurken denetlenir (RFC 7518) |
| `token_version` | Token'da `ver` talebi olarak taşınır (Faz 1). `users.token_version` ile karşılaştırılması Faz 2'dedir: değer artırılınca o kullanıcının tüm access token'ları geçersiz olur (tüm cihazlardan çıkış, parola veya rol değişikliği, hesap silme) |
| Denylist | Tek bir oturumu kapatmak için token'ın `jti` değeri Redis'e, token'ın süresi (+ tolerans) dolana kadar yazılır; her istekte veritabanı sorgusu gerekmez |
| Refresh token | Opak, 384 bit rastgele (64 karakter), 30 gün. Veritabanında yalnızca sunucu pepper'ı ile anahtarlanmış HMAC-SHA256 özeti (`refresh_tokens.token_hash`) saklanır; veritabanı sızıntısı kullanılabilir token vermez |
| Rotasyon ve yeniden kullanım tespiti (Faz 2) | Şeması Faz 1'de hazırdır (`family_id`, `replaced_by_id`, `revoked_reason`). Her kullanım token'ı `rotated` olarak iptal eder ve aynı `family_id` içinde halefini üretir. İptal edilmiş bir token'ın yeniden sunulması çalıntı kabul edilir ve tüm aile `reuse_detected` ile iptal edilir |

### 8.4 Yetkilendirme (RBAC)

Rol → izin eşlemesi `app/core/security.py` içinde sabittir:

| İzin | `user` | `expert` | `moderator` |
| --- | :---: | :---: | :---: |
| `observation:submit` | ✓ | ✓ | ✓ |
| `observation:review` | | ✓ | |
| `content:moderate` | | | ✓ |
| `report:handle` | | | ✓ |
| `contest:manage` | | | ✓ |
| `announcement:manage` | | | ✓ |
| `event:manage` | | | ✓ |
| `badge:manage` | | | ✓ |

Uzman ve moderatör yetkileri (temel kullanıcı yetkisi dışında) bilinçli olarak
ayrıktır: uzman tür kimliğine, moderatör topluluğa karar verir; iki rol
birbirini kapsamaz (FOG-6 görev ayrılığı). `expert_specialties` bir uzmanın
hangi kategorilerdeki gözlemleri inceleyeceğini kaydeder; inceleme kuyruğunun
bu kayda göre yönlendirilmesi Faz 2'dedir.

### 8.5 Hız sınırlama

`SlidingWindowRateLimiter`, Redis sıralı kümesi üzerinde kayan pencere günlüğü
uygular. Kontrol tek bir Lua betiğinde atomik çalışır ve Redis sunucu saatini
(`TIME`) kullanır; eşzamanlı istekler sınırı aşamaz, API replikaları arasındaki
saat farkı pencereyi bozmaz. Reddedilen istekler sayılmaz; yanıt `Retry-After`
için bekleme süresini verir. Uç noktalara uygulanması Faz 2'dedir (ör. giriş).

### 8.6 Hata ve log gizliliği

Bağlı parametreler ham GPS noktaları, EXIF verisi veya kişisel veri içerebilir;
PostgreSQL hata ayrıntıları da başarısız satırın tamamını
(`DETAIL:  Failing row contains (...)`) veya anahtar değerlerini tekrarlar.
Bunların loglara, Celery sonuçlarına ve kalıcı hata sütunlarına ulaşmaması
için (FOG-6, KVKK) Faz 1'de dört katman vardır:

1. **Motor:** `create_engine()` her zaman `hide_parameters=True` ile kurulur;
   parametreler ne istisna mesajlarına ne `echo` çıktısına yazılır.
   `database.echo` `staging` ve `production` ortamlarında reddedilir.
2. **Sürücü hataları:** bir `handle_error` kancası istisna zincirindeki
   (`__cause__`, `__context__`, `orig`) her asyncpg ve SQLAlchemy sürücü
   hatasının DETAIL ve HINT alanlarını siler; bir değeri kendisi alıntılayan
   mesajları (asyncpg'nin `invalid input for query argument $n: <değer>`
   hatası) maskeler. Kısıt, tablo ve sütun adları tanı için korunur.
3. **Log katmanı:** her kayıt (structlog, uvicorn, Celery) yazılmadan önce
   `[parameters: ...]`, DETAIL/HINT blokları ve sorgu argümanı değerleri
   `<redacted>` ile değiştirilir. İstisnalar düz metin olarak biçimlendirilir;
   yerel değişkenleri yazan zengin traceback hiç üretilmez.
4. **Veritabanı sunucusu:** compose'daki PostgreSQL
   `log_error_verbosity=terse` ile çalışır; kısıt ihlallerinin
   `Failing row contains (...)` satırı sunucu loguna yazılmaz.

Kalıcı hata metinleri (`observations.last_verification_error`,
`outbox_events.last_error`) yazılmadan önce
`app.core.logging.redact_sensitive_text()` uygulanır (Faz 2 kuralı).

## 9. Performans stratejisi

| Alan | Yaklaşım | Durum |
| --- | --- | --- |
| Önbellek | Redis `JsonCache`: süresi dolan bir anahtarı yalnızca bir çağıran yeniden hesaplar (`SET NX PX` kilidi), diğerleri yeni değeri bekler; kilit sahibi çökerse okuyucular bloke olmaz. Anahtarlar yapılandırılabilir bir önekle (`CIRCUIF_REDIS__KEY_PREFIX`, varsayılan `circuif`) ad alanlıdır; aynı Redis'i paylaşan ortamlar farklı önek kullanmalıdır | Faz 1 |
| Redis bağlantıları | Bloklayan bağlantı havuzu (en fazla 100 bağlantı): havuz doluyken bir komut hemen hata vermek yerine en fazla `CIRCUIF_REDIS__POOL_TIMEOUT_SECONDS` (2 sn) boş bağlantı bekler, sonra `ConnectionError` verir. Ani yük (FOG-1) kısa bir kuyruğa dönüşür | Faz 1 |
| Akış | Takipçi başına Redis ZSET zaman çizelgesi; `fanout` kuyruğundaki görevlerle doldurulur. Herkese açık keşfet akışı `ix_posts_public_created_at` kısmi indeksinden okunur | ZSET'ler Faz 4 |
| Isı haritası | `heatmap_cells` H3 hücresi × tür × ay için önceden toplanmış sayılar (çözünürlük 4, 5, 6). Isı haritası sorgusu ham gözlemleri toplamaz, indeks taraması + önbellektir | Tablo Faz 1, besleme Faz 3 |
| Harita noktaları | `public_location` üzerinde GiST indeksi | Faz 1 |
| İndeksler | Kısmi indeksler (inceleme kuyruğu, okunmamış bildirimler, bekleyen outbox), bileşik zaman sıralı indeksler, trigram ad araması, model sürümü başına kısmi HNSW vektör indeksi (bkz. [er-diagram.md](er-diagram.md#7-önemli-kısıtlar-ve-indeksler)) | Faz 1 |
| Denormalize sayaçlar | `user_profiles` sayaçları, `posts` beğeni/yorum/kaydetme sayıları, `contest_participants.score`, `dm_participants.unread_count`, `dm_conversations.last_message_at` | Faz 1 (şema) |
| Sayfalama | Keyset (imleç) sayfalama; UUIDv7 ve `(created_at, id)` eşitlik bozucu | Faz 1 (şema) |
| Bağlantılar | asyncpg havuzu (10 + 20 taşma, `pool_pre_ping`), `statement_timeout` 15 sn, `lock_timeout` uygulamada varsayılan 0 (sınırsız), migration'larda 5 sn; tek olay döngüsünde çalışmayan Celery görevleri için `NullPool` seçeneği (`null_pool=True`) | Faz 1 |
| Sunucu değerleri | `eager_defaults`: `updated_at`, hesaplanan sütunlar ve sunucu varsayılanları yazma sırasında `RETURNING` ile gelir; ek `SELECT` veya `refresh()` gerekmez | Faz 1 |
| Hazır olma yoklaması | Süreç başına 3 sn paylaşılan tek değerlendirme; her kontrol 0,8 sn ile sınırlı | Faz 1 |
| Yükleme | Presigned POST ile doğrudan nesne depolamaya; API dosya baytı taşımaz; doğrulama asenkron | Depolama Faz 1, akış Faz 2 |
| Serileştirme | JSONB sütunları, önbellek ve hata yanıtları için orjson; 1 KiB üstü yanıtlarda GZip | Faz 1 |
| Ölçekleme | Durumsuz API replikaları; kuyruk bazında ayrı işçi havuzları | Faz 1 (yapılandırma) |

FOG-1 ve FOG-2 hedeflerinin ölçümü (500 eşzamanlı kullanıcı) Faz 5'teki yük
testleriyle yapılacaktır.

## 10. Mimari karar kayıtları

Her kayıt kısa ADR biçimindedir. Tüm kararların durumu: **Kabul edildi**.

### ADR-01 Modüler monolit ve transactional outbox

- **Bağlam:** Katmanlı mimari basit ama sıkı bağlı; mikroservis mimarisi gevşek
  bağlı ama beş kişilik ekip için operasyonel olarak ağır ve ağ gecikmeli.
- **Karar:** Tek imajlı modüler monolit; modüller arası yan etkiler aynı
  işlemde `outbox_events` tablosuna yazılan ve RabbitMQ üzerinden dağıtılan
  idempotent olaylarla.
- **Sonuçlar:** Süreç içi düşük gecikme ve basit dağıtım; olay kaybı yok
  (en az bir kez teslim); tüketiciler idempotent yazılmak zorunda; yan etkiler
  nihai tutarlı.

### ADR-02 Konum genelleştirmesi için H3 altıgen ızgara

- **Bağlam:** Hassas türlerin konumu kilometre ölçeğinde genelleştirilmeli,
  ısı haritası farklı yakınlaştırma düzeylerinde toplanmalı.
- **Karar:** Uber H3; hassas türler çözünürlük 6 (≈ 36 km²; en fazla 6),
  kullanıcı genelleştirmesi çözünürlük 7 (≈ 5,2 km²), ısı haritası 4/5/6.
  Hücre kimlikleri `BIGINT` olarak saklanır ve bir CHECK ile bildirilen
  çözünürlüğe bağlanır.
- **Sonuçlar:** Altıgenlerin komşulara eşit uzaklığı ısı haritasında yön
  yanlılığı yaratmaz; hiyerarşi sayesinde üst çözünürlükler ham noktaya dönmeden
  türetilir; çözünürlükler yapılandırma ile değiştirilebilir, ancak hassas
  türler için sınır (6) hem yapılandırmada hem veritabanında sabittir.

### ADR-03 Celery broker olarak RabbitMQ, önbellek ve sonuç deposu olarak Redis

- **Bağlam:** Doğrulama ve olay teslimi kalıcı, onaylı mesajlaşma ve
  dead-letter desteği gerektirir.
- **Karar:** Broker RabbitMQ (kalıcı kuyruklar, publisher confirm, DLX);
  Redis önbellek, hız sınırı, token denylist ve Celery sonuç deposu.
- **Sonuçlar:** Mesaj dayanıklılığı broker düzeyinde; Redis yalnızca
  yeniden kurulabilir durum tutar. İşletilecek bir servis daha eklenir.

### ADR-04 Hesap silme: KVKK anonimleştirmesi

- **Bağlam:** Kullanıcı hesabını silebilmeli (KVKK); doğrulanmış gözlemler
  ise bilimsel envanterin parçasıdır ve `observations.user_id` `RESTRICT`
  olduğu için gözlemi olan bir kullanıcı satırı fiziksel olarak silinemez.
- **Karar:** Hesap silme anonimleştirmedir (uygulama: Faz 4, hesap yönetimi).
  Hesap servisi veritabanı değişikliklerini tek işlemde yapar ve aynı işlemde
  bir anonimleştirme olayı yazar; nesne depolamadaki silmeler ve Redis
  temizliği bu olayın idempotent tüketicisi tarafından commit'ten sonra
  yapılır. Tablo tablo eylemler:

| Veri | Eylem |
| --- | --- |
| `users` | Tombstone: `status = 'deleted'`, `email` ve `password_hash` NULL (CHECK ile zorunlu), `deleted_at` yazılır, `token_version` artırılır (bütün access token'lar geçersiz olur). Satır kişisel veri taşımayan bir kimlik olarak kalır |
| `user_profiles` | Satır silinir: kullanıcı adı, görünen ad, biyografi, avatar, konum etiketi ve sayaçlar gider. Korunan içerik istemcide "Silinmiş kullanıcı" olarak gösterilir |
| `user_settings`, `refresh_tokens`, kullanıcının kendi `expert_specialties` kayıtları, `support_tickets`, `journal_entries`, `bookmarks`, `notifications` (kullanıcıya gidenler), `follows` ve `user_blocks` (iki yönde), `likes`, `user_badges`, `contest_participants` (ve `contest_entries`) | Satırlar silinir (`refresh_tokens` IP adresi ve user agent da taşır). Etkilenen denormalize sayaçlar (başkalarının takipçi/takip sayıları, gönderi beğeni sayıları) aynı işlemde güncellenir; sonuçlanmış yarışmalarda diğer katılımcıların `final_rank` değerleri değişmez |
| `posts` | Silinir; `post_media`, gönderiye ait beğeniler, yorumlar ve kaydetmeler `CASCADE` ile gider, fotoğrafları silinir |
| `comments` | Kullanıcının yorumları silinir. Başkalarının yanıt verdiği bir yorumun ise gövdesi boşaltılır ve yorum yumuşak silinir (`deleted_at`); böylece `parent_id` üzerindeki `CASCADE` başkalarının yanıtlarını silmez |
| `direct_messages`, `dm_participants` | Kullanıcının gönderdiği mesajlar yumuşak silinir: `body`, `media_id` ve `observation_id` NULL, `deleted_at` dolu (`ck_direct_messages_text_has_body` buna izin verir); mesaj ekleri silinir. Kullanıcının `dm_participants` satırı silinir; sohbet ve karşı tarafın kendi mesajları karşı tarafta kalır |
| Doğrulanmamış gözlemler (`pending`, `processing`, `expert_review`, `rejected`) | Silinir; `verification_logs` ve gözleme bağlı gönderiler `CASCADE` ile gider, fotoğrafları (`media_assets` satırı ve nesneleri) silinir. Başka gözlemlerin `duplicate_of_id` başvurusu `SET NULL` olur |
| Doğrulanmış gözlemler (`verified`) | Anonim olarak envanterde kalır: `user_id` tombstone'u gösterir; tür, `generalized_grid_id`, `public_location`, gözlem zamanı ve doğrulama kararı korunur. `raw_location` ve `altitude_m` bilimsel kaydın parçası olarak yalnızca sunucu tarafında (hassas sütun) kalır. Serbest metin `note` ve `last_verification_error` NULL yapılır. Isı haritası sayıları değişmez |
| Medya (`media_assets` ve nesneler) | Kullanıcının bütün medyası (avatar, gönderi ve mesaj fotoğrafları, silinen gözlemlerin fotoğrafları) satırlarıyla ve iki bucket'taki bütün nesneleriyle (`uploads/`, `ingested/`, `derived/`) silinir. Korunan doğrulanmış gözlemlerin fotoğraflarında orijinal (`ingested/`; EXIF'inde kamera seri numarası, sahip adı veya GPS olabilir) silinir ve `exif` NULL yapılır; yalnızca EXIF'siz türevler kalır. Nesneler `media_assets.owner_id` üzerinden bulunur; anahtardaki sahip segmenti doğrulamaya yarar |
| Aktör ve denetim kayıtları (`verified_by_id`, `verification_logs.actor_id`, `granted_by_id`, `handled_by_id`, `moderation_reports.reporter_id`, `created_by_id`) | Değişmez: tombstone'u göstermeye devam eder ve tombstone kişisel veri taşımaz. Kullanıcının açtığı ve onun hakkındaki şikâyetler denetim izi olarak kalır |
| Başkalarının verisindeki izler | Aktörü bu kullanıcı olan bildirimlerin (`notifications.actor_id` indekslidir) `payload` alanındaki ad ve kullanıcı adı temizlenir; geçmiş etkinliklerin `events.winners_summary` anlık görüntüsünde kullanıcının adı "Silinmiş kullanıcı" ile değiştirilir. Redis'teki kişisel anahtarlar (önbellek, akış zaman çizelgesi) silinir ve gönderileri başkalarının zaman çizelgelerinden çıkarılır |
| Olaylar, loglar, yedekler | Olay `payload`'ları kişisel veri değil yalnızca kimlik taşır; loglar hassas değerleri maskeler ([bölüm 8.6](#86-hata-ve-log-gizliliği)). Yedeklerdeki kopyalar yedek saklama süresi dolunca kendiliğinden silinir (yedekleme politikası Faz 5) |

- **Sonuçlar:** `observations.user_id` `RESTRICT`; aktör/denetim sütunları
  `SET NULL`; kişisel veri `CASCADE`. `users` satırı silinmediği için bu
  `CASCADE` kuralları anonimleştirme yolunda devreye girmez; yalnızca
  yönetimsel bir kalıcı silmede güvenlik ağıdır. Bir kullanıcının doğrulanmış
  gözlemleri aynı tombstone kimliği altında kalır: bilimsel değer korunur,
  kimlik bilgisiyle bağ kopar. Ayrıntı:
  [FK silme politikası](er-diagram.md#6-fk-silme-politikası).

### ADR-05 UUIDv7 birincil anahtarlar

- **Bağlam:** Anahtarlar istemciye açılır, dağıtık üretilebilmeli ve indeks
  dostu olmalı; bir iş biriminin yazdığı satırlar (outbox olayları, denetim
  satırları) oluşturuldukları sırada okunabilmeli.
- **Karar:** Uygulamada üretilen UUIDv7 (RFC 9562). Üreteç bir süreç içinde
  kesin artandır: milisaniyenin kesri `rand_a` alanına yazılır (yöntem 3);
  saat ilerlememişse veya geri gitmişse önceki değere rastgele, pozitif bir
  adım eklenir. Celery prefork alt süreçleri fork sonrasında yeni bir dizi
  başlatır.
- **Sonuçlar:** Zaman sıralı olduğu için B-tree eklemeleri sona yığılır
  (UUIDv4'ün rastgele sayfa bölünmeleri olmaz); imleç sayfalamada eşitlik
  bozucu; ardışık tamsayıların aksine kayıt sayısını ele vermez ve rastgele
  adım sayesinde sonraki kimlik tahmin edilemez. Farklı süreçlerin kimlikleri
  yalnızca milisaniye hassasiyetinde sıralıdır; sıranın verinin parçası olduğu
  yerde açık bir sıra sütunu kullanılır (`verification_logs.seq`), outbox
  relay'i `ORDER BY available_at, id` ile yayınlar. Bedeli: kaydın
  oluşturulma zamanı (milisaniye) anahtardan okunabilir.

### ADR-06 Enum'lar VARCHAR + CHECK olarak

- **Bağlam:** Enum değerleri (durumlar, nedenler) fazlar boyunca genişleyecek.
- **Karar:** PostgreSQL native enum yerine `VARCHAR(32)` + adlandırılmış
  `CHECK` (`str_enum`).
- **Sonuçlar:** Değer eklemek migration'da bir kısıt değişimidir; `ALTER TYPE`
  kısıtları ve tip bağımlılıkları yoktur. Değer kümesi Python `StrEnum`
  sınıflarında tek yerdedir.

### ADR-07 Fotoğraf kategorileri lookup tablosunda

- **Bağlam:** Yükleme kategorileri (bitki, çiçek, ağaç, hayvan, böcek, taş ve
  kayaç, dağ) zamanla genişleyebilir.
- **Karar:** `taxon_categories` tablosu (enum değil), migration ile tohumlanır;
  `kind` alanı biyolojik/jeolojik/yer şekli ayrımını taşır. Kategori kodu
  tutan her yer gerçek bir FK'dır; yarışmaların kategori kısıtı da dizi
  sütunu değil `contest_categories` bağlantı tablosudur.
- **Sonuçlar:** Yeni kategori kod değil veri değişikliğidir (açık/kapalı
  ilkesi); FK'lar `RESTRICT` + `ON UPDATE CASCADE`, bilinmeyen kod hiçbir
  yerde saklanamaz.

### ADR-08 Merkezi medya kaydı: `media_assets`

- **Bağlam:** İlk veri modeli taslağında fotoğraf bilgisi gözlem satırında
  (`image_url` ve `phash` alanları) tutuluyordu. Oysa fotoğraf gönderilerde,
  mesajlarda, avatarlarda, tür referanslarında, rozet ikonlarında ve etkinlik
  galerilerinde de var.
- **Karar:** Her yüklenen dosya `media_assets` tablosunda tek kayıttır (bucket,
  nesne anahtarı, durum, boyutlar, `sha256`, `phash`, `dhash`, türevler,
  hassas EXIF). Gözlem fotoğrafına `observations.media_id` (benzersiz) ile
  başvurur.
- **Sonuçlar:** Kopya tespiti, EXIF temizleme ve türev üretimi `media`
  modülündeki tek bir bileşende yapılır (planlanan yer
  `app/modules/media/dedup.py`) ve API ile doğrulama işçisi dahil her özellikte
  yeniden kullanılır (FOG-9); URL saklanmaz, adres depolama ayarından (CDN veya
  presigned GET) üretilir.

### ADR-09 pgvector ile görsel gömmeleri

- **Bağlam:** Görsel benzerlik (yakın kopya, benzer tür) için vektör araması
  gerekir; ayrı bir vektör veritabanı işletim yükü getirir.
- **Karar:** `media_embeddings` tablosunda 512 boyutlu `vector`; anahtar
  `(media_id, model_version)`. Her model sürümünün kendi kısmi HNSW indeksi
  (`vector_cosine_ops`, `WHERE model_version = '<sürüm>'`) vardır; sorgular
  sürümü `embedding_version_clause()` ile literal olarak yazar. Yeni sürümün
  indeksi `CREATE INDEX CONCURRENTLY` ile ayrı bir migration'da kurulur.
- **Sonuçlar:** Gömmeler ilişkisel veriyle aynı işlemde ve yedekte; yeni model
  sürümü arka planda gömme üretirken arama eski sürümü tam sonuç sayısıyla
  kullanmaya devam eder (FOG-8). Tek ortak indeks, pgvector sürüm filtresini
  HNSW taramasından sonra uyguladığı için azınlıktaki sürümde sonuç kaybederdi.

### ADR-10 Özel orijinaller, görünürlüğe göre türevler

- **Bağlam:** Orijinal fotoğrafların EXIF'i kesin GPS içerebilir; herkese açık
  görseller CDN üzerinden hızlı dağıtılmalı; mesaj ve gizli içerik görselleri
  ise süresiz, herkese açık URL'lere dönüşmemeli.
- **Karar:** `originals` bucket'ı özeldir (bucket politikası yok;
  `uploads/`, `ingested/`, `derived/` anahtar alanları). `public` bucket
  yalnızca herkese açık içeriğin ve sistem varlıklarının EXIF'siz türevlerini
  içerir ve CDN'in kaynağıdır. Mesajların ve herkese açık olmayan
  gönderi/gözlemlerin türevleri özel bucket'ta kalır ve kısa ömürlü presigned
  GET ile sunulur (`derivative_bucket()`).
- **Sonuçlar:** Ham konum dosya yoluyla da sızmaz; herkese açık okuma için
  imzalı URL gerekmez; özel görsellerin URL'si varsayılan olarak 5 dk
  geçerlidir ve erişim her istekte denetlenir. Görünürlük değişikliği
  bucket'lar arası kopya + silmedir; her yükleme bir işleme adımı (terfi ve
  türev üretimi) gerektirir.

### ADR-11 Geliştirme S3 sunucusu: RustFS

- **Bağlam:** Uygulama S3 API'sine yazılmıştır ve geliştirme yığını yerel bir
  S3 sunucusu gerektirir. Önceki seçim MinIO'ydu; ancak MinIO topluluk
  sürümünün imajları Docker Hub'dan kaldırıldı ve `make up` ilk adımda
  duruyordu. Sunucunun uygulamanın dayandığı S3 özelliklerini desteklemesi
  gerekir: presigned POST politikası (anahtar, `Content-Type`,
  `content-length-range`), public bucket'ın anonim okuması için bucket
  politikası, koşullu kopya (`CopySourceIfMatch`) ve yaşam döngüsü kuralları.
  Ekipte Apple Silicon makineler olabileceği için imaj çok mimarili olmalıdır.
- **Değerlendirilen seçenekler:** MinIO'yu kaynak koddan derlemek (her
  makinede Go derlemesi gerektirir ve artık bakımı yapılmayan bir topluluk
  sürümüne bağlanır); Garage (reddedildi: public bucket'ın dayandığı bucket
  politikalarını desteklemez); RustFS (seçildi).
- **Karar:** Compose servisi `rustfs`, imaj `rustfs/rustfs:1.0.7` sürümüne
  sabitlenir (`S3_IMAGE` ile değiştirilebilir). RustFS kararlı 1.0 sürüm
  hattındadır, Apache-2.0 lisanslıdır, amd64 ve arm64 için yayımlanır, düşük
  kaynak tüketir, bir web konsolu içerir, root olmayan `rustfs` kullanıcısıyla
  çalışır ve imajında sağlık kontrolü için `curl` vardır (`/health/ready`).
  Uygulamanın depolama koduna karşı doğrulanmıştır: boyut sınırını aşan
  presigned POST `EntityTooLarge` ile, yanlış içerik türü ve değiştirilmiş
  anahtar alanı reddedilir; originals bucket'ına anonim GET 403 döner; public
  bucket politikası çalışır; ETag'e bağlı kopya yarışı yakalanır; yaşam
  döngüsü kuralı kabul edilip saklanır.
- **Sonuçlar:** Uygulama kodu RustFS'e bağlı değildir; üretimde AWS S3,
  Cloudflare R2 veya başka bir S3 uyumlu depolama `CIRCUIF_STORAGE__*`
  ayarlarıyla kullanılır. moto POST politikasını, bucket politikasını ve
  koşullu kopyayı denetlemediği için bu davranışların testleri yalnızca gerçek
  bir S3 sunucusunda çalışır; `make test` bunları compose içindeki RustFS'e
  karşı koşar, CI'da da bir RustFS servisi kullanılmalıdır. RustFS, MinIO'dan
  genç bir projedir; bu risk sürüm sabitlemesi ve depolama test paketiyle
  dengelenir: imaj ancak test paketi yeni sürüme karşı geçerse yükseltilir.

### ADR-12 Mobil istemci: Flutter

- **Bağlam:** FOG-10 Android ve iOS desteği ister; proje önerisi Flutter veya
  React Native seçeneğini açık bırakmıştı. Beş kişilik ekip iki ayrı yerel
  istemci yazamaz.
- **Karar:** Mobil istemci Flutter ile tek kod tabanında yazılır; görsel dil
  "Prism & Caustics" tasarım temasıdır. Uygulaması Faz 5'tedir.
- **Sonuçlar:** Android ve iOS tek kod tabanından derlenir (FOG-10). Backend
  API'si istemci teknolojisinden bağımsız kalır (HTTPS üzerinden JSON,
  presigned yükleme ve indirme).

## 11. Faz yol haritası

Faz 2–5'in kapsamı proje önerisindeki geliştirme sürecini izler ve her fazın
başında netleştirilir.

| Faz | Kapsam | Durum |
| --- | --- | --- |
| Faz 1 – Altyapı ve veri modeli | Docker Compose yığını (PostgreSQL + PostGIS + pgvector, Redis, RabbitMQ, RustFS), backend imajı, Makefile; yapılandırma ve doğrulaması, veritabanı oturumu, ORM konvansiyonları, Redis (önbellek, hız sınırlama, bloklayan havuz), nesne depolama (anahtar alanları, yükleme terfisi, türev yerleşimi, istemci adresi), güvenlik primitifleri, hata ve log altyapısı (hassas veri maskeleme), sağlık yoklamaları; Celery (kuyruklar, DLX, sert süre sınırında dead-letter, heartbeat kuyruğu); 12 modülün 38 tablosu, ilk migration ve kategori tohumu; birim ve entegrasyon testleri | **Tamamlandı** |
| Faz 2 – Kimlik ve gözlem doğrulama | Kimlik uç noktaları (FG-1), refresh token rotasyonu ve yeniden kullanım tespiti, `token_version` karşılaştırması; şema düzeyinde hassas alan koruması (izin listeli yanıt şemaları ve `app.openapi()` testi); medya yükleme ve işleme (terfi, türevler, HEIC); gözlem oluşturma ve ortak konum genelleştirme bileşeni (FG-2); olay kataloğu, outbox yazımı ve relay; hibrit doğrulama hattı, ortak kopya tespiti bileşeni ve model adaptörü; uzman inceleme akışı ve kategoriye göre yönlendirme (FG-3); tür hassasiyeti değişince yeniden genelleştirme | Planlandı |
| Faz 3 – Ajanda ve harita | Keşif ajandası (FG-4); harita noktaları ve ısı haritası (FG-5); doğrulama bildirimleri | Planlandı |
| Faz 4 – Sosyal özellikler | Takip ve takipçi akışı (FG-4, FG-6); paylaşım, beğeni, yorum, kaydetme (FG-6); duyuru, yarışma ve etkinlikler (FG-7); rozet kural motoru (FG-8); mesajlaşma (FG-9); ayarlar, hesap yönetimi ve KVKK hesap silme (ADR-04), yardım (FG-10); tohum verisi (`make seed`) | Planlandı |
| Faz 5 – İstemciler ve kalite doğrulaması | Flutter mobil istemci (Android/iOS, Prism & Caustics tasarım teması) ve uzman onay paneli; FOG hedeflerine yönelik yük ve dayanıklılık testleri; TLS, yedekleme/geri yükleme ve üretim dağıtımı; dead-letter kuyruğu sınırı ve izlemesi | Planlandı |
