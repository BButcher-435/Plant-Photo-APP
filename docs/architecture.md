# Circuif Mimari Dokümanı

Bu doküman Circuif arka ucunun mimarisini anlatır: seçilen mimari stil ve
gerekçesi, modül sınırları, çalışma zamanı görünümü, olay akışı, konum
gizliliği, güvenlik ve performans yaklaşımı ile mimari kararlar. Veri modelinin
ayrıntıları [er-diagram.md](er-diagram.md), HTTP uç noktaları, Celery görevleri
ve alan olayları kataloğu [api.md](api.md) dokümanındadır.

Durum işaretleri: **Faz 1**, **Faz 2** ve **Faz 3** etiketli öğeler kodda
mevcuttur ve testlerle doğrulanmıştır; **Faz 4–5** etiketli öğeler bu altyapı
üzerine sonraki fazlarda inşa edilecektir (bkz. [Faz yol haritası](#11-faz-yol-haritası)).
Faz etiketi olmayan akış ve kural anlatımları kodda uygulanmış davranışı
anlatır; henüz yazılmamış bir parça her zaman fazıyla işaretlenir.

## İçindekiler

1. [Amaç ve kapsam](#1-amaç-ve-kapsam)
2. [Mimari stil ve gerekçe](#2-mimari-stil-ve-gerekçe)
3. [Modül haritası ve bağımlılık kuralları](#3-modül-haritası-ve-bağımlılık-kuralları)
4. [Çalışma zamanı ve konteyner görünümü](#4-çalışma-zamanı-ve-konteyner-görünümü)
5. [Gözlem akışı ve projeksiyonlar](#5-gözlem-akışı-ve-projeksiyonlar)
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
| FG-4 | Doğrulanan gözlemin kişisel keşif ajandasına eklenmesi ve takipçi akışında gösterilmesi | Yüksek | `agenda`, `feed`, `social` |
| FG-5 | Genel gözlemlerin haritada nokta, koruma altındaki endemik türlerin kilometre bazlı ısı haritası olarak gösterilmesi | Yüksek | `map`, `observations` |
| FG-6 | Takip, fotoğraf/yazı paylaşımı, beğeni, yorum ve kaydetme | Orta | `social` |
| FG-7 | Duyuru, yarışma ve geçmiş etkinlikler | Orta | `contests` |
| FG-8 | Tür sayısına ve yarışma sonuçlarına göre otomatik rozet | Orta | `badges` |
| FG-9 | Kullanıcılar arası mesajlaşma | Orta | `messages` |
| FG-10 | Gizlilik ve konum hassasiyeti ayarları, hesap yönetimi, yardım ve kaydedilenler | Düşük | `settings`, `auth`, `social` |

`notifications` modülü FG-3, FG-4, FG-6, FG-7, FG-8 ve FG-9'un bildirimlerini
üretir.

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
olarak çalışır (API, Celery işçisi, Celery beat). İş mantığı 13 modüle
(bounded context) bölünmüştür; her modül kendi tablolarının sahibidir (Faz 3'te
eklenen `feed` modülünün tablosu yoktur: durumu Redis'tedir ve `social`
modülünün gönderilerinden yeniden kurulur).
Modüller senkron okumalar için birbirlerinin servis arayüzlerini süreç içinde
çağırır, yan etkiler için ise **alan olayları** yayınlar. Olay, durum
değişikliğiyle **aynı veritabanı işleminde** `outbox_events` tablosuna yazılır
ve bir relay tarafından RabbitMQ'ya taşınır; tüketiciler idempotenttir.
Faz 1 modül sınırlarını, tabloları, outbox/idempotency tablolarını ve Celery
altyapısını kurdu. Faz 2 `auth`, `species`, `media` ve `observations`
modüllerinin servis arayüzlerini ve uç noktalarını, olay kataloğunu, relay'i
ve ilk tüketiciyi (doğrulama hattı) ekledi. Faz 3 doğrulanan gözleme tepki
veren altı tüketiciyi (`agenda`, `notifications`, `map`, `contests`,
`badges`, `feed`), üç yeni olayı ve `agenda`, `notifications`, `map`, `feed`,
`badges` ve `contests` modüllerinin uç noktalarını ekledi
([bölüm 5.8–5.15](#58-kopyaların-sonuçlandırılması),
[bölüm 6.7](#67-faz-3-tüketicileri-sıra-toleransı-ve-sahiplenme)).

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
sınırları baştan çizildiği ve olay sözleşmeleri açık bir katalogla
(`app/events/events.py`, [api.md](api.md#15-alan-olayları-kataloğu))
tanımlandığı için ileride bir modülün (ör. doğrulama) ayrı bir servise
taşınması mümkün kalır.

Bedeller ve önlemler:

- Tek PostgreSQL tüm modüller için ortak arıza alanıdır; veri bütünlüğü ve
  kurtarma (FOG-5) bu tek kaynağa odaklanır.
- Modül sınırları süreç sınırıyla değil kurallarla korunur
  ([bölüm 3.3](#33-bağımlılık-kuralları)); kod incelemesinde denetlenmeleri
  gerekir.
- Ajanda, akış, harita, yarışma, rozet ve bildirim güncellemeleri
  doğrulamadan kısa süre sonra (nihai tutarlılıkla) gerçekleşir; gerçek
  işçiyle uçtan uca testte bütün projeksiyonlar doğrulamadan 0,25–0,41 sn
  sonra hazırdır ([bölüm 9.1](#91-gecikme-testleri-ve-ölçülen-değerler)).

### 2.3 Kalite nitelikleri eşlemesi

| Nitelik | Hedef | Mimari yanıt (Faz 1–3'te mevcut) | Sonraki fazlar |
| --- | --- | --- | --- |
| FOG-1 Performans | 500 eşzamanlı kullanıcıda önbellekli akış/harita ≤ 0,5 sn, ısı haritası ≤ 1,5 sn | Akış: Redis ZSET zaman çizelgeleri, hibrit push/pull fan-out, sıralama anlık görüntüsü ve 30 sn'lik yeniden kullanımı, toplu puanlama ve sayfa başına 6 SQL deyimi ([bölüm 5.9](#59-akış-feedscorer-ve-hibrit-fan-out)); harita: `heatmap_cells` ön-toplama tablosu, karo başına Redis önbellekleri, hücre sayısı tahmini ve süreç içi çözülmüş karo önbelleği ([bölüm 5.10](#510-harita-ve-ısı-haritası)); salt okuma uç noktalarında autocommit okuma oturumu ve tek tur gidiş-dönüşlü havuz yoklaması; API sürecinde çöp toplayıcı eşikleri; süreç başına eşzamanlı istek sınırı ve havuz zaman aşımında 503; Redis `JsonCache` (tek çağıranın yeniden hesapladığı "single-flight" kilidi), bloklayan Redis havuzu, hiredis yanıt çözücüsü; kısmi ve bileşik indeksler; asyncpg havuzu, orjson, GZip seviye 3; imzalı keyset imleçleri. Ölçüm: 500 kullanıcılı yük testinde her p95 ≤ 35 ms (tam paket çalışmasında ≤ 259 ms), 125 istek/sn ([bölüm 9.1](#91-gecikme-testleri-ve-ölçülen-değerler)) | API, PostgreSQL, Redis ve yük üreticisinin ayrı makinelerde olduğu yük testi (Faz 5) |
| FOG-2 Performans | Yükleme + görsel tanıma ön değerlendirmesi ≤ 5 sn | Presigned POST ile nesne depolamaya doğrudan yükleme (API dosya baytı taşımaz); API doğrulamayı beklemeden 202 döner ve commit'ten sonra relay'i tetikler; ayrı `verification` kuyruğu; Celery yumuşak/sert süre sınırları (60/90 sn), `prefetch = 1`; HEIC çözücüsü (`pillow-heif`); doğrulama hattı ve takılabilir model adaptörleri. Gerçek işçiyle çalışan uçtan uca testte gözlem 202 yanıtından yaklaşık 0,6–0,7 sn sonra doğrulanır | Eğitilmiş görsel tanıma modelinin adaptörü ve yük altında ölçüm (Faz 5) |
| FOG-3 Erişilebilirlik | Yükleme ve harita ≥ %99,5 | Durumsuz API (yatay çoğaltılabilir); `/health/live` ve `/health/ready` (kritik bağımlılık düşerse 503, diğerlerinde `degraded`; sonuç süreç başına 3 sn paylaşılır, her kontrol 0,8 sn ile sınırlıdır); aşırı yükte istekleri hızla reddeden süreç başına sınır (503 `overloaded`, sağlık yoklamaları muaf); API ve işçi ayrı süreçler; servis başına sağlık kontrolleri ve yeniden başlatma; relay, reconcile, bildirim temizliği ve yarışma yaşam döngüsü görevleri hiçbir zaman başarısız olmaz, sonraki tik yeniden dener | Çok replikalı üretim dağıtımı (Faz 5) |
| FOG-4 Hata toleransı | Model veya dış kaynak yokken gözlem kaydedilir, doğrulama sonra tamamlanır | Outbox tablosu ve relay (geri çekilmeli yeniden deneme, `dead` satırlar ve `outbox-requeue`; broker kesintisi deneme hakkı tüketmez); `acks_late`, kalıcı mesajlar, publisher confirm; DLX; doğrulama görevinin geçici hatalarda geri çekilmeli yeniden denemesi, deneme bütçesi tükenince uzman incelemesi; takılan gözlemleri ve yanlış bucket'ta kalan fotoğrafları kurtaran reconcile görevi ([ADR-19](#adr-19-takılan-doğrulamalar-için-reconcile-görevi)); Faz 3 tüketicilerinde geçici altyapı hatası aynı zarfla yeniden denenir (`retry_request`), olayların varış sırası sonucu değiştirmez ve kesintide yarım kalan iş idempotent olarak tekrarlanır ([bölüm 6.7](#67-faz-3-tüketicileri-sıra-toleransı-ve-sahiplenme)) | Dead-letter kuyruğu için sınır ve derinlik izlemesi (Faz 5) |
| FOG-5 Kurtarılabilirlik | Onaylı gözlemler ve rozet puanları 15 dk içinde, kayıpsız | PostgreSQL tek doğruluk kaynağı; Redis yalnızca yeniden kurulabilir durum (akış zaman çizelgeleri PostgreSQL'den yeniden kurulur, önbellekler TTL'lidir); olaylar DB işleminde (kayıp olay yok); kalıcı RabbitMQ kuyrukları; bilimsel veride `RESTRICT`; rozet ödülleri ve yarışma sonuçları PostgreSQL'de; ısı haritası sayıları katkı defterinden `heatmap-rebuild` ile birebir yeniden hesaplanır | Yedekleme ve geri yükleme prosedürü, tatbikat (Faz 5) |
| FOG-6 Güvenlik | TLS; kullanıcı/uzman/moderatör rolleri; endemik türlerin ham GPS'i istemciye gitmez, km bazlı genelleştirme | RBAC eşlemesi (uzman ve moderatör yetkileri ayrık; moderatör yarışma, duyuru, etkinlik ve rozet yönetir); Argon2id ve NIST parola politikası; katı refresh token rotasyonu; hassas sütunlar (`raw_location`, `altitude_m`, `exif`); şema düzeyinde yanıt koruması (`PublicSchema` ve OpenAPI testi); hassas gözlemleri kesin konumdan ve çözünürlük 6'dan ince hücreden men eden CHECK'ler; harita ve akışta tek gizlilik koruyucusu (`SensitiveLocationGuard`: hassas tür nokta olarak hiç görünmez, ısı haritası çözünürlük 6'dan incesini sunmaz), istemcinin kendi hesapladığı `near` hücresi (koordinat gönderilmez, sunucu saklamaz), Redis'te yalnızca herkese açık konum ve sıralama anlık görüntülerinde yalnızca sıra; yarışma bölgesi en az bir çözünürlük 6 hücresi kadar; rozetler ve yarışmalar yalnızca içerik görünürlüğü `public` gözlemleri sayar; uzman panelinde yalnızca bölge; hata ve loglarda maskeleme; üretimde güvensiz varsayılanları reddeden yapılandırma ([bölüm 7.7](#77-harita-akış-ve-topluluk-yüzeylerinde-gizlilik)) | TLS sonlandırma (Faz 5) |
| FOG-7 Kullanılabilirlik | Uzman bekleyen gözlemi tek ekranda ≤ 3 adımda onaylar | `ix_observations_review_queue` kısmi indeksi; uzmanlık alanına göre inceleme kapsamı; kuyruk, karar ekranı ve karar uç noktaları (üç çağrı); `verification_logs` ile kural bazında gerekçe; iyimser kilit; onay çakışan sonraki kopyaları aynı kararda sonuçlandırır ve yanıtta listeler (`duplicate_copies`) | Panel arayüzü (Faz 5) |
| FOG-8 Bakım yapılabilirlik | Model veya rozet kuralı değişince diğer modüller değişmez | Rozetler veri (`rule_type` + `rule_params`) ve kural motoru strateji kaydı; yeni kural türü ve yeni akış sıralama özelliği mevcut kodu değiştirmeden içe aktarma yoluyla eklenir (`CIRCUIF_BADGES__RULE_PLUGINS`, `CIRCUIF_FEED__FEATURE_PLUGINS`; açık/kapalı ilkesi, [ADR-21](#adr-21-feedscorer-eklentili-sıralama-özellikleri) ve [ADR-24](#adr-24-rozet-kural-motoru-veri-olarak-rozetler-ve-strateji-kaydı)); doğrulama kuralları sürümlü ve eklentili; olay kataloğu ve abonelik tablosu; tüketiciler yalnızca olay sözleşmesine ve servis arayüzlerine bağlı; gömmeler `model_version` anahtarlı; ML bağımlılıkları ayrı `ml` ekstrası | — |
| FOG-9 Yeniden kullanılabilirlik | Konum genelleştirme ve kopya görsel tespiti mobil uygulama ve uzman panelinde ortak | Genelleştirme (`app/modules/observations/geo.py`) ve kopya tespiti (`app/modules/media/dedup.py`) tek bileşendir; harita, akış, ajanda ve yarışma bölge denetimi genelleştirmenin sakladığı hücreyi ve herkese açık noktayı kullanır, ham noktaya hiç dokunmaz; harita gizlilik kuralları tek bileşendedir (`app/modules/map/privacy.py`); parametreler ve hassasiyet sınırı tek yerde (`GeoSettings`, `MAX_SENSITIVE_H3_RESOLUTION`) | — |
| FOG-10 Taşınabilirlik | Android ve iOS; sunucu ve yapay zekâ bileşenleri farklı ortamlara taşınabilir | Docker imajı (python:3.12-slim, root olmayan kullanıcı); çok mimarili (amd64/arm64) temel imajlar; tüm yapılandırma ortam değişkenlerinden (`CIRCUIF_*`); S3 uyumlu depolama soyutlaması; standart PostgreSQL eklentileri; model ve dış kaynak adaptörleri yapılandırmayla değiştirilir | Flutter mobil istemci, Android ve iOS (Faz 5, [ADR-12](#adr-12-mobil-istemci-flutter)) |

## 3. Modül haritası ve bağımlılık kuralları

### 3.1 Kod yerleşimi

| Paket | Sorumluluk |
| --- | --- |
| `app/core` | Yapılandırma, veritabanı, ORM yapı taşları, uzamsal sabitler ve değer türleri (`geo.py`: `PublicPoint`, `BBox`), Redis, nesne depolama, güvenlik primitifleri ve parola engel listesi (`data/`), hata yanıtları, loglama, ortak enum'lar; Faz 2'den itibaren keyset sayfalama (`pagination.py`) ve yanıt şemalarının gizlilik korumalı temel sınıfları (`schemas.py`); Faz 3'te eklenti yükleyici (`plugins.py`), harita ve akış okumalarının ortak hız sınırı ve `near`/`bbox` ayrıştırıcıları (`public_read.py`), süreç başına eşzamanlı istek sınırı (`overload.py`), çöp toplayıcı eşikleri (`gc_tuning.py`) ve süreç içi tek uçuş yardımcıları (`singleflight.py`). Hiçbir modülü import etmez; tek istisna API katmanı altyapısı olan `public_read.py`'nin `app.modules.auth.dependencies` kullanmasıdır ([bölüm 3.3](#33-bağımlılık-kuralları)) |
| `app/api` | Sürümlü API yönlendiricisi (`router.py`: her modülün router'ı `/api/v1` altına tek satırla bağlanır) ve bir modüle ait olmayan uç noktalar (sağlık yoklamaları) |
| `app/modules/<modül>` | Modülün modelleri (`models.py`), enum'ları (`enums.py`), uç noktaları (`router.py`), istek ve yanıt şemaları (`schemas.py`), diğer modüllere açık servis arayüzü (`service.py`) ve Faz 3'ten itibaren olay tüketicisi (`consumers.py`). `observations` ayrıca uzman incelemesini (`review_*.py`), konum genelleştirmesini (`geo.py`) ve doğrulama hattını (`verification/`) içerir; `media` görüntü işleme (`processing.py`), kopya tespiti (`dedup.py`) ve gömme (`embedding.py`) bileşenlerini içerir. Faz 3 modülleri: `feed` (`scorer.py`, Redis yerleşimi `timeline.py`), `map` (gizlilik koruyucusu `privacy.py`), `badges` (kural motoru `rules.py`, varsayılan katalog `catalogue.py`), `contests` (`scoring.py`, `lifecycle.py`, `regions.py`, duyuru ve etkinlikler `community.py`, `admin_router.py`). `settings` ve `social` Faz 3'te yalnızca servis arayüzü sunar |
| `app/events` | Outbox ve idempotency modelleri; olay kataloğu (`app/events/events.py`), outbox yazımı ve bakımı (`outbox.py`), relay (`publisher.py`), abonelikler (`subscriptions.py`) ve tüketici yardımcıları (`consumer.py`) |
| `app/workers` | Celery uygulaması (`celery_app.py`), proje temel görev sınıfı (`CircuifTask`), işçilerin asenkron çalışma zamanı (`runtime.py`), heartbeat, outbox relay ve temizliği (`outbox.py`), refresh token temizliği (`maintenance.py`), doğrulama ve reconcile görevleri (`verify.py`); Faz 3 tüketici görevleri: ajanda, bildirimler ve bildirim temizliği (`projections.py`), ısı haritası (`heatmap.py`), rozetler (`badge.py`), akış dağıtımı (`fanout.py`), yarışma girdileri ve yaşam döngüsü (`app/workers/contests.py`) |
| `app/model_registry.py` | Tüm model modüllerini import eder; Alembic, testler ve uygulama açılışı tam `Base.metadata` görür |
| `app/main.py`, `app/cli.py` | ASGI uygulama fabrikası (açılışta akış puanlayıcısı ve rozet kural kaydı router lifespan'leriyle kurulur ve doğrulanır); operasyon komutları (`bootstrap-storage`, `outbox-requeue`, `grant-role`, `grant-specialty`, `revoke-specialty`, `heatmap-rebuild`, `contest-finalize`; [api.md](api.md#16-operasyon-komutları)) |

### 3.2 Modüller

| Modül | Tablolar | Sorumluluk | FK ile başvurduğu modüller |
| --- | --- | --- | --- |
| `auth` | `users`, `user_profiles`, `refresh_tokens`, `expert_specialties` | Hesap, oturum, rol, uzmanlık alanları | species |
| `settings` | `user_settings`, `support_tickets` | Gizlilik ve tercih ayarları, yardım talepleri | auth |
| `species` | `taxon_categories`, `species_encyclopedia`, `species_media` | Tür ansiklopedisi, kategoriler, konum hassasiyeti kuralı | auth |
| `media` | `media_assets`, `media_embeddings` | Yükleme kaydı, türevler, özetler, görsel gömmeleri | auth |
| `observations` | `observations`, `verification_logs` | Gözlem yaşam döngüsü, konum genelleştirme, doğrulama kararı ve denetim izi | auth, media, species |
| `agenda` | `journal_entries` | Kişisel keşif ajandası ve envanter özeti | auth, observations, species |
| `map` | `heatmap_cells`, `heatmap_contributions` | Isı haritası katkı defteri ve toplamları, harita noktaları, "burada keşfedilebilir", yakındaki son gözlemler | observations, species |
| `notifications` | `notifications` | Uygulama içi bildirimler | auth |
| `feed` | — (Redis) | Akış sıralaması (`FeedScorer`), zaman çizelgeleri, hibrit fan-out | — |
| `social` | `follows`, `posts`, `post_media`, `likes`, `comments`, `bookmarks`, `user_blocks`, `moderation_reports` | Takip, gönderiler, etkileşim, kaydedilenler, engelleme, moderasyon (Faz 3'te okuma ve gözlem paylaşımı servisi; uç noktaları Faz 4) | auth, media, observations, species |
| `messages` | `dm_conversations`, `dm_participants`, `direct_messages` | Bire bir mesajlaşma | auth, media, observations |
| `contests` | `contests`, `contest_categories`, `contest_participants`, `contest_entries`, `announcements`, `events`, `event_media` | Yarışmalar, girdiler ve puanlama, yaşam döngüsü, duyurular, topluluk etkinlikleri | auth, badges, media, observations, species |
| `badges` | `badges`, `user_badges` | Rozet tanımları, kural motoru ve verilen rozetler | auth, contests |
| `events` (altyapı) | `outbox_events`, `processed_events` | Transactional outbox, tüketici idempotency'si | — |

Modüller arasındaki olay akışı (olay kataloğu:
[api.md](api.md#15-alan-olayları-kataloğu); tüketiciler ve kuyrukları:
[bölüm 6.7](#67-faz-3-tüketicileri-sıra-toleransı-ve-sahiplenme)):

```mermaid
flowchart LR
  OBS["observations"] -->|"durum + olay, aynı işlem"| OUTBOX[("outbox_events")]
  OUTBOX --> RELAY["Outbox relay"]
  RELAY --> MQ[["RabbitMQ"]]
  MQ -->|"observation.submitted"| VER["observations<br/>doğrulama işçisi"]
  VER -->|"karar + olay, aynı işlem"| OUTBOX
  MQ -->|"verified, deleted, revoked"| AGENDA["agenda<br/>ajanda kaydı"]
  MQ -->|"verified, deleted, revoked"| FEED["feed<br/>gönderi ve fan-out"]
  MQ -->|"verified, deleted, revoked"| MAP["map<br/>ısı haritası defteri"]
  MQ -->|"verified, deleted, revoked"| CONTESTS["contests<br/>yarışma girdileri"]
  MQ -->|"verified, contest.finalized"| BADGES["badges<br/>rozet kuralları"]
  MQ -->|"doğrulama sonuçları, rozet, yarışma"| NOTIF["notifications"]
  CONTESTS -->|"contest.finalized"| OUTBOX
  BADGES -->|"badge.awarded"| OUTBOX
```

### 3.3 Bağımlılık kuralları

1. `app/core` hiçbir modülü import etmez. Birden çok modülün paylaştığı
   değerler (`UserRole`, `ContentVisibility`, `LocationVisibility`)
   `app/core/enums.py`, uzamsal sabitler ve değer türleri (`SRID_WGS84`,
   `MAX_SENSITIVE_H3_RESOLUTION`, `HEATMAP_H3_RESOLUTIONS`, `PublicPoint`,
   `BBox`) `app/core/geo.py` içindedir. Tek istisna `app/core/public_read.py`
   dosyasıdır: harita ve akış router'larının ortak bağımlılığıdır ve router'lar
   gibi `app.modules.auth.dependencies` kullanır; API katmanının altındaki
   hiçbir kod onu import etmez.
2. Bir modül başka bir modülün modellerini ve tablolarını kullanmaz; okuma
   gerekiyorsa sahibi modülün servis arayüzünü (`service.py`) çağırır. Hiçbir
   `models.py` başka bir modülü import etmez. Tek istisna kimlik
   doğrulamadır: her modülün API katmanı `app.modules.auth.dependencies`
   (`CurrentPrincipal`, `OptionalPrincipal`, `require_permission`) kullanır.
3. Modüller arası SQL JOIN ve `relationship()` yoktur. Modül içi ilişkiler
   `lazy="raise"` ile tanımlıdır; örtük (lazy) yükleme yerine sorgu açıkça
   yazılır.
4. Modüller arası yabancı anahtarlar **yalnızca referans bütünlüğü** içindir ve
   tablo adıyla (`sa.ForeignKey("users.id", ...)`) tanımlanır; Python import
   bağımlılığı doğurmaz. Her FK `ondelete` davranışını açıkça belirtir
   (bkz. [FK silme politikası](er-diagram.md#6-fk-silme-politikası)).
5. Bir modülün işleminin başka modüllerdeki yan etkileri (ajanda, akış, harita,
   yarışma, rozet, bildirim) doğrudan çağrıyla değil, outbox üzerinden
   yayınlanan idempotent olaylarla tetiklenir. Tüketiciler başka modüllerin
   verisini olaydaki kimliklerle servis arayüzünden okur (ör.
   `observations.service.lock_projection_facts`,
   `social.service.ensure_observation_post`,
   `contests.service.participants_of`).
6. Model içeren yeni bir modül `app/model_registry.py` dosyasına eklenir.
   Uygulama açılışta `configure_mappers()` çağırır; hatalı bir eşleme ilk
   sorguda değil açılışta hata verir.
7. Servis fonksiyonları oturum alır ve commit etmez; işlem sınırlarının sahibi
   router (veya CLI ve işçi görevi) olur. Depolama yan etkisi taşıyan iki medya
   servisi istisnadır ve kendi işlemlerini yönetir: `confirm_upload` ve
   `set_visibility`; ikisi de depolama G/Ç'si sırasında veritabanı işlemi açık
   tutmaz. Parola özetleme hiçbir zaman bir veritabanı işlemi içinde çalışmaz.
8. Yeni bir uç noktanın yanıt modeli `PublicSchema`'dan türer ve router'ı
   `app/api/router.py` dosyasına tek satırla eklenir
   ([bölüm 7.2](#72-yapısal-korumalar)). Açılışta doğrulanması gereken bir
   bileşen (akış puanlayıcısı, rozet kural kaydı) router'ın `lifespan`'inde
   kurulur; FastAPI bunu `include_router` ile uygulamanın lifespan'ine
   katar ve geçersiz yapılandırma API'nin açılmasını engeller.
9. Eklentiler (`paket.modul:Sinif`) tek yükleyiciyle yüklenir
   (`app/core/plugins.py`: sınıfın `from_settings(settings)` metodu varsa o,
   yoksa argümansız yapıcı); doğrulama aşamaları, rozet kuralları ve akış
   özellikleri aynı yolu kullanır.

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
  REDIS[("Redis 7<br/>önbellek, akış zaman çizelgeleri,<br/>hız sınırı, token denylist, görev sonuçları")]
  MQ[["RabbitMQ<br/>Celery broker + DLX"]]
  S3[("RustFS / S3<br/>originals: özel<br/>public: CDN kaynağı")]
  CDN["CDN"]
  EXT["Dış referans kaynağı<br/>GBIF, isteğe bağlı"]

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
| `api` | `uvicorn app.main:app` | HTTP API: sağlık yoklamaları, OpenAPI dokümanı ve `/api/v1` altında kimlik, tür ansiklopedisi, medya yükleme, gözlem, uzman inceleme, ajanda, bildirim, harita, akış, rozet, yarışma, duyuru, etkinlik ve moderatör uç noktaları ([api.md](api.md)). Durumsuzdur; yatay çoğaltılabilir. Süreç başına en fazla `CIRCUIF_HTTP__MAX_IN_FLIGHT_REQUESTS` (256) eşzamanlı istek işler, fazlasını 503 `overloaded` ile reddeder. Sağlık kontrolü `/health/live` |
| `worker` | `celery ... worker -Q default,verification,fanout,badges,outbox,maintenance,outbox_relay,heartbeat` | Arka plan görevleri. Görevler adlarına göre kuyruğa yönlenir (`circuif.<kuyruk>.<görev>`); kuyruklar ayrı olduğu için örneğin `verification` ayrı bir işçi havuzuna verilebilir. Sağlık kontrolü kendi düğümüne `celery inspect ping`. Durdurma süresi (`stop_grace_period`) 100 sn, sert görev süre sınırının (90 sn) üstündedir; çalışan görev Docker süreci öldürmeden biter |
| `beat` | `celery ... beat` | Periyodik görevler: işçi heartbeat'i (30 sn), outbox relay (2 sn), yarışma yaşam döngüsü (60 sn), doğrulama reconcile'ı (300 sn), outbox temizliği (her gün 03:17 UTC), refresh token temizliği (her gün 03:47 UTC) ve okunmuş bildirim temizliği (her gün 04:17 UTC); bkz. [api.md](api.md#14-celery-görevleri). Sağlık kontrolü yoktur: beat yalnızca yayınlar, etkisi `/health/ready`'nin heartbeat kontrolünde görünür |
| `init` | `alembic upgrade head && python -m app.cli bootstrap-storage` | Şema migration'ları (5 sn kilit zaman aşımıyla); bucket'lar, public bucket'ın anonim okuma politikası, originals bucket'ındaki her politikanın kaldırılması ve `uploads/` yaşam döngüsü kuralı. Diğer backend servisleri bunun başarıyla bitmesini bekler |
| `postgres` | `infra/postgres`: `postgres:16-trixie` + PGDG `postgresql-16-postgis-3` ve `postgresql-16-pgvector` | İlk açılışta eklentileri ve `circuif_test` veritabanını hazırlar; `log_error_verbosity=terse` ile çalışır |
| `redis` | `redis:7.4-alpine` (AOF) | db 0: önbellek (kategoriler, harita karoları, yakındaki son gözlemler, liderlik tabloları), akış anahtarları (`feed:*`, [bölüm 5.9](#59-akış-feedscorer-ve-hibrit-fan-out)), hız sınırı, token denylist, kimlik durumu önbelleği, heartbeat, reconcile tarama konumu; db 1: Celery sonuçları; db 15: testler |
| `rabbitmq` | `rabbitmq:4.1-management-alpine` | Celery broker (`circuif` vhost; testler ayrı `circuif_test` vhost'unu kullanır), yönetim arayüzü |
| `rustfs` | `S3_IMAGE` (varsayılan `rustfs/rustfs:1.0.7`) | S3 uyumlu nesne depolama (S3 API 9000, web konsolu 9001); root olmayan `rustfs` kullanıcısıyla çalışır, veri `rustfs-data` volume'undadır ([ADR-11](#adr-11-geliştirme-s3-sunucusu-rustfs)) |

### 4.1 Kuyruklar

Tüm görev kuyrukları kalıcıdır ve `circuif` (direct) exchange'ine kuyruk
adıyla bağlıdır. Görev kuyrukları `x-dead-letter-exchange = circuif.dlx`
argümanını taşır. Görevler adlarına göre yönlenir (`circuif.<kuyruk>.<görev>`;
`circuif.default.<görev>` adlı tüketiciler `default` kuyruğuna düşer);
istisnalar `TASK_ROUTES` içinde tam adla listelenir (`circuif.outbox.relay` →
`outbox_relay`; `circuif.outbox.cleanup`, `circuif.verification.reconcile`,
`circuif.maintenance.notifications_purge` ve
`circuif.maintenance.contest_lifecycle` → `maintenance`). Bütün kuyrukları
tüketen bir işçinin `-Q` listesi `WORKER_QUEUE_NAMES` değeridir (Faz 3'te
yeni kuyruk eklenmedi):
`-Q default,verification,fanout,badges,outbox,maintenance,outbox_relay,heartbeat`.

| Kuyruk | İçerik | Not |
| --- | --- | --- |
| `default` | Projeksiyon tüketicileri: `circuif.default.agenda`, `circuif.default.notifications`, `circuif.default.map`, `circuif.default.contests` | DLX'e bağlı |
| `verification` | `circuif.verification.verify_observation` (doğrulama hattı) | DLX'e bağlı; ayrı işçi havuzuna verilebilir |
| `fanout` | `circuif.fanout.feed` (akış gönderisi ve takipçi zaman çizelgelerine dağıtım) | DLX'e bağlı; ayrı işçi havuzuna verilebilir |
| `badges` | `circuif.badges.award` (rozet kural motoru) | DLX'e bağlı |
| `outbox` | Ayrılmıştır, görevi yoktur: relay `outbox_relay`, temizlik `maintenance` kuyruğunda çalışır | DLX'e bağlı |
| `maintenance` | `circuif.outbox.cleanup`, `circuif.maintenance.purge_refresh_tokens`, `circuif.verification.reconcile`, `circuif.maintenance.notifications_purge`, `circuif.maintenance.contest_lifecycle` | DLX'e bağlı; reconcile, bildirim temizliği ve yaşam döngüsü hiçbir zaman başarısız olmadığından dead-letter üretmez |
| `outbox_relay` | `circuif.outbox.relay` (beat tetiği, API ve işçilerin commit sonrası tetikleri) | En fazla 1 bekleyen mesaj (`x-max-length = 1`, `x-overflow = drop-head`), TTL yok, DLX yok; her işçi `-Q` listesinden bağımsız tüketir ([bölüm 6.1](#61-transactional-outbox-ve-relay)) |
| `heartbeat` | `circuif.heartbeat.record` | En fazla 1 mesaj, ömrü bir heartbeat aralığı, DLX yok; her işçi tüketir ([bölüm 6.5](#65-heartbeat-kuyruğu)) |
| `circuif.dead_letter` | `circuif.dlx` (fanout) üzerinden gelen başarısız görev mesajları | Görev kuyruğu değildir; işçiler tüketmez ([bölüm 6.4](#64-yeniden-deneme-geri-çekilme-ve-dlx)) |

Beat takvimi (`beat_schedule()`, `app/workers/celery_app.py`):

| Girdi | Görev | Zamanlama |
| --- | --- | --- |
| `worker-heartbeat` | `circuif.heartbeat.record` | `CIRCUIF_BROKER__HEARTBEAT_INTERVAL_SECONDS` (30 sn) |
| `outbox-relay` | `circuif.outbox.relay` | `CIRCUIF_OUTBOX__RELAY_INTERVAL_SECONDS` (2 sn) |
| `verification-reconcile` | `circuif.verification.reconcile` | 300 sn |
| `contest-lifecycle` | `circuif.maintenance.contest_lifecycle` | `CIRCUIF_CONTESTS__LIFECYCLE_INTERVAL_SECONDS` (60 sn) |
| `outbox-cleanup` | `circuif.outbox.cleanup` | Her gün 03:17 UTC |
| `refresh-token-purge` | `circuif.maintenance.purge_refresh_tokens` | Her gün 03:47 UTC |
| `notifications-purge` | `circuif.maintenance.notifications_purge` | Her gün 04:17 UTC |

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
- **Uçtan uca testler** (`backend/tests/integration/e2e/`): bir kullanıcının
  yaptığı her şey HTTP API üzerinden yürür (kayıt ve giriş, tür arama,
  yükleme izni ve EXIF GPS'li JPEG'in presigned forma gönderilmesi, gözlem,
  görüntüleme, silme, uzmanın kuyruk-ayrıntı-karar akışı). Arka plan işi gerçek
  relay ve `CeleryDispatcher` ile test vhost'una yayınlanır ve broker'ın
  teslim ettiği zarf doğrulama hattına verilir. Senaryolar: mutlu yol (hassas
  tür, çözünürlük 6, fotoğrafın public bucket'a taşınması, silmede özele dönüş),
  birebir ve yeniden kodlanmış kopya, yayılış alanı dışında uzman onayı,
  geçici sınıflandırıcı hatasından sonra yeniden deneme (FOG-4). `slow` olarak
  işaretli iki test gerçek bir `celery worker` alt süreci başlatır: biri FOG-2
  gecikmesini ölçer (doğrulama 202 yanıtından yaklaşık 0,6–0,7 sn sonra), diğeri
  yeniden denemenin broker üzerinden aynı görev kimliğiyle yürüdüğünü doğrular.
  Bu testler bir `_test` vhost'u ve S3 uç noktasına loopback erişimi ister.
- **Faz 3 uçtan uca testleri** (`backend/tests/integration/e2e/test_phase3_flow.py`):
  Manisa "Anemon lalesi" senaryosunun devamı. `slow` işaretli iki test,
  `WORKER_QUEUE_NAMES` kuyruklarının hepsini tüketen gerçek bir işçi süreci
  (solo havuz, beat yok) başlatır: doğrulanan hassas ve endemik gözlem 10 sn
  içinde ajandaya (türün ilk gözlemi), takipçinin akışına (konumu çözünürlük
  6 hücre merkezi), ısı haritasına (yalnızca çözünürlük 4–6, harita noktası
  yok), etkin yarışmaya (sayılan girdi, puan 1), rozetlere (`first_discovery`,
  `endemic_hunter`) ve bildirimlere ulaşır; silme bunların hepsini geri alır,
  rozetler ve bildirimler kalır. İkinci test yaşam döngüsünün yarışmayı
  sonuçlandırdığını, kazananın ödül ve yarışma rozetlerini aldığını ve her
  katılımcıya sonucunun bildirildiğini doğrular. Üçüncü test bütün işçileri
  süreç içinde çalıştırır: uzman özgün gözlemi onaylayınca doğrulanmış kopyanın
  `observation.verification_revoked` olayı kopyanın bütün projeksiyonlarını
  geri alır. Senaryoların her Faz 3 yanıtı ve Redis'teki her anahtar ve değer
  ham koordinata karşı taranır.
- **Gecikme ve yük testleri** (`backend/tests/integration/perf/`, `slow`):
  süreç içi gecikme testi, 500 kullanıcılı yük testi ve ortak okuma hız
  sınırının 429 testi. Hedefler ve ölçülen değerler
  [bölüm 9.1](#91-gecikme-testleri-ve-ölçülen-değerler)'dedir.
- **Gizlilik testleri:** `tests/privacy.py` (`assert_no_raw_location`) her
  yanıtta, olay payload'ında, yakalanan log kayıtlarında ve denetim izinde ham
  koordinatın 0,0005 derece yakınında bir sayı, ham yükseklik, hassas sütun
  adlı bir anahtar veya orijinal yükleme anahtarı bulunmadığını doğrular;
  `assert_no_raw_location_in_redis` aynı denetimi Redis'teki bütün anahtarlara
  ve her türden değere (metin, hash, sıralı küme üyeleri ve skorları, küme,
  liste, akış) uygular. OpenAPI testi `app.openapi()` bileşenlerinin
  hiçbirinde hassas alan bulunmadığını doğrular.
- **Test olay zarfları:** tüketici testlerinin tek zarf üreticisi
  `tests/factories/events.py` dosyasıdır; relay'in gönderdiği zarfla aynı
  biçimi (UUIDv7 olay kimliği, `correlation_id`/`causation_id` başlıkları)
  üretir. Bir koruma testi başka bir test modülünün zarf kurmasını reddeder.

## 5. Gözlem akışı ve projeksiyonlar

Bu bölüm gözlem oluşturmadan doğrulama kararına (otomatik veya uzman) kadar
olan akışı (Faz 2, [bölüm 5.1–5.7](#51-gözlem-gönderme)), uzman onayının
kopyaları sonuçlandırmasını ([bölüm 5.8](#58-kopyaların-sonuçlandırılması)) ve
doğrulanan gözleme tepki veren Faz 3 bileşenlerini anlatır: akış, harita,
ajanda, bildirimler, rozetler, yarışmalar ve topluluk etkinlikleri
([bölüm 5.9–5.15](#59-akış-feedscorer-ve-hibrit-fan-out)). Tüketicilerin
teslim kuralları [bölüm 6.7](#67-faz-3-tüketicileri-sıra-toleransı-ve-sahiplenme)'dedir.
Uç noktaların ayrıntıları [api.md](api.md) dokümanındadır. Olay adları
kesindir ve `app/events/events.py` içindeki katalogdan gelir.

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
  M->>A: POST /media/uploads (amaç, içerik türü, boyut)
  A->>D: media_assets (pending_upload)
  A-->>M: 201 Presigned POST (uploads/ anahtarı, tür ve boyut imzalı, 5 dk)
  M->>S: Orijinali originals bucket'ına yükle (uploads/)
  M->>A: POST /observations (media_id, GPS, zaman, kategori, görünürlük)
  A->>S: Yüklemeyi terfi ettir (HEAD, ETag'e bağlı kopya ingested/, uploads/ silinir)
  Note over A,D: Tek veritabanı işlemi
  A->>D: observations (pending, ham ve genelleştirilmiş konum, hassas) + outbox_events (observation.submitted)
  A-->>M: 202 Accepted (gözlem ve Location başlığı)
  A->>Q: Relay tetiği (yanıttan sonra, en iyi çaba)
  Q->>R: circuif.outbox.relay
  R->>D: Vadesi gelen satırlar (FOR UPDATE SKIP LOCKED)
  R->>Q: verify_observation görevi (olaydan türetilen görev kimliği, publisher confirm)
  R->>D: status = published
  Q->>V: verify_observation (zarf)
  V->>D: Sahiplen (status = processing, verification_attempts + 1)
  V->>S: ingested/ kopyasını oku, EXIF'siz türevleri özel bucket'a yaz
  V->>D: Özetler, gömme ve türevler (commit)
  V->>V: İçerik denetimi, kopya tespiti, görsel tanıma, bölge uyumu
  V->>X: Dış referans (yalnızca tür anahtarı ve res 6 hücre poligonu)
  opt Model veya dış kaynak erişilemiyor (FOG-4)
    V->>D: verification_logs (error), status = pending, last_verification_error
    V-->>Q: Geri çekilmeli yeniden deneme (aynı zarf)
  end
  alt Tür kesin ve toplam skor eşikte
    V->>D: verified + species_id + hassasiyet + yeniden genelleştirme + verification_logs + outbox (observation.verified)
    V->>S: Herkese açık içerikte türevleri public bucket'a taşı
  else Karar verilemedi
    V->>D: expert_review + verification_logs + outbox (observation.review_requested)
    U->>A: Kuyruk, karar ekranı ve karar (üç çağrı)
    Note over U,A: Ham konum ve orijinal yok, yalnızca res 6 bölge, bölge uyumu sonucu ve uzaklık, EXIF'siz görüntü
    A->>D: verified veya rejected (FOR UPDATE + version_id) + expert_decision + outbox
    A->>S: Türevleri yeni duruma göre taşı
  else Kopya, düşük kalite veya uygunsuz içerik
    V->>D: rejected + rejection_reason + outbox (observation.rejected)
  end
  R->>Q: observation.verified
  par Ajanda
    Q->>C: journal_entries kaydı, ilk gözlemin yeniden seçimi
  and Akış
    Q->>C: Gözlem gönderisi, Redis zaman çizelgelerine fan-out
  and Harita
    Q->>C: heatmap_contributions satırı, grubun heatmap_cells yeniden hesabı
  and Yarışma
    Q->>C: Katıldığı açık yarışmalara girdi, katılımcının yeniden puanlanması
  and Rozet
    Q->>C: Rozet kurallarını değerlendir, user_badges ve badge.awarded
  and Bildirim
    Q->>C: notifications (dedupe_key)
  end
  Note over C,D: processed_events kaydı yan etkiyle aynı işlemde, akışta Redis yazımlarından sonra
```

### 5.1 Gözlem gönderme

- İstemci önce `POST /media/uploads` ile bir yükleme izni alır ve dosyayı
  doğrudan nesne depolamaya yükler; API dosya baytı taşımaz. Form süresi
  dolana kadar (varsayılan 5 dk) yeniden kullanılabildiği için hiçbir kontrol
  istemcinin yazabildiği `uploads/` anahtarını okumaz: gözlem oluşturulurken
  API yüklemeyi denetlediği ETag'e bağlı bir kopyayla `ingested/` anahtarına
  taşır (`confirm_upload`) ve sonraki bütün adımlar (özetler, model, türevler,
  uzman incelemesi) bu değişmez kopyayı kullanır
  ([bölüm 7.6](#76-fotoğraflar-bucketlar-ve-anahtar-alanları)).
- `POST /observations` `media_id` başına idempotenttir: aynı yüklemenin
  tekrarlanan veya eşzamanlı gönderimi mevcut gözlemi döndürür ve yeni olay
  yazmaz (`uq_observations_media_id` yarışın hakemidir).
- Konum gönderimde genelleştirilir. Önerilen tür yoksa ya da tür hassassa
  gözlem hassas sayılır (fail-closed): uygulanan görünürlük en az
  `generalized`, hücre çözünürlüğü 6 olur ([bölüm 7.4](#74-genelleştirme-kuralı)).
- Gözlem `pending` durumunda ve `observation.submitted` olayı tek işlemde
  yazılır; kullanıcıya 202 doğrulamayı beklemeden döner (FOG-2). Yanıttan
  sonra API relay'i tetikler; tetik kaybolsa da 2 sn'lik beat tiki olayı
  yayınlar.
- Sahibi gözlemi istediği anda yumuşak siler: satır kilitlenir, `deleted_at`
  yazılır, `observation.deleted` kaydedilir ve commit'ten sonra fotoğrafın
  türevleri özel bucket'a taşınır. Tekrarlanan silme taşımayı yeniden dener.

### 5.2 Doğrulama denemesi

`circuif.verification.verify_observation` görevi
(`app/modules/observations/verification/pipeline.py`) her teslimde bir
**deneme** yürütür:

1. **Sahiplenme** (ayrı işlem): `pending` veya `processing` durumundaki,
   silinmemiş gözlem `processing` yapılır, `verification_attempts` ve
   `version_id` artırılır. Satır yoksa gözlem bu sırada karara bağlanmış veya
   silinmiştir; olay `processed_events` tablosuna kaydedilir ve başka bir şey
   yapılmaz. Daha önce kaydedilmiş bir olay hemen atlanır (idempotent yeniden
   teslim). Sahiplenilen deneme `verification.max_attempts` (5) değerini
   aşıyorsa (karar yazamadan çöken veya zaman aşımına uğrayan teslimler)
   gözlem fotoğrafa dokunulmadan `expert_review` (`retries_exhausted`) olur.
2. **Fotoğraf:** `process_media` özetleri, EXIF izin listesini, gömmeyi ve
   EXIF'siz türevleri üretir ve kurallar çalışmadan önce kendi işleminde
   commit eder. Türevler **özel** bucket'a yazılır: gözlem fotoğrafı ancak
   doğrulanmış ve herkese açık olduğunda public bucket'a taşınır. Çözülemeyen
   veya kalite sınırını geçemeyen görüntü gözlemi `low_quality` ile reddeder;
   okunamayan fotoğraf (`media_not_found`, eksik nesne) gözlemi
   `media_unavailable` nedeniyle uzmana gönderir; depolama ve veritabanı
   kesintileri yeniden denenir.
3. **Kurallar:** kural kaydındaki kurallar sırayla, her biri kendi oturumuyla
   çalışır; kurallar arasında açık işlem kalmaz. İlk kesin başarısızlık
   (`hard_failure`) çalışmayı durdurur. Bir kural erişilemez olursa
   (`RuleUnavailableError`) ya da geçici bir altyapı hatası olursa (veritabanı,
   depolama, Redis bağlantısı veya zaman aşımı, S3 5xx ve yavaşlatma
   yanıtları) bir `error` satırı yazılır ve kuralın `on_error` politikası
   uygulanır: `skip` kuralsız devam eder, `retry` denemeyi durdurur (son
   denemede kalan kurallar uzmanlar için yine çalışır).
4. **Karar:** [bölüm 5.4](#54-karar-kuralları).
5. **Sonuçlandırma** (tek işlem): gözlem `FOR UPDATE` ile yeniden okunur. Artık
   bu denemeyle `processing` değilse daha yeni bir deneme sahiplenmiştir ve bu
   deneme atılır. Gözlem bu sırada silinmişse kural satırları ve
   `{"discarded": "deleted"}` ayrıntılı bir `aggregate` satırı yazılır, olay
   sahiplenilir, başka bir şey değişmez. Aksi halde her kural için bir
   `verification_logs` satırı (`attempt`, yürütme sırasıyla `seq`), `aggregate`
   satırı, yeni durum, alan olayı ve kesin kararlarda `processed_events`
   kaydı yazılır. Konum hassasiyeti fail-closed'dur: yalnızca `verified`
   kararı türün hassasiyetini alır, diğer her sonuç hassas kalır; konum sonra
   ham noktadan ve istenen görünürlükten yeniden genelleştirilir.
6. **Commit'ten sonra:** relay tetiklenir ve fotoğrafın türevleri yeni duruma
   göre taşınır (`sync_media_visibility`: doğrulanmış herkese açık içerik
   public bucket'a, reddedilen içerik özele; public'e taşımadan sonra durum
   yeniden okunur ve bu sırada silinmiş veya özel olmuşsa geri taşınır).
   Hatalar loglanır ve reconcile görevi onarır.

Yeniden deneme: `retry` politikalı bir hata gözlemi `pending` durumuna
döndürür ve görev kendini aynı zarfla
`min(retry_max_seconds, retry_base_seconds · 2^(deneme − 1))` saniye sonra
(varsayılan 10, 20, 40 ... en fazla 600 sn) yeniden kuyruğa koyar
(`RetryRequested` → `self.retry`). Bozuk zarf kalıcı hatadır ve requeue
edilmeden dead-letter olur.

### 5.3 Yerleşik kurallar ve skor

| Sıra | Kural | Rol | Ağırlık | `on_error` | Davranış |
| --- | --- | --- | --- | --- | --- |
| 1 | `content_moderation` | Kesin kapı | — | `skip` | İçerik denetimi aşamaları sırayla: `integrity` (izinli biçim, kayıtlı boyutların çözülen görüntüyle uyumu, piksel verisi, özet biçimleri) ve `quality` (kısa kenar en az `media.min_image_side_px`, 320 px; en fazla 512 px'e küçültülmüş gri kopyada standart sapma en az 5,0). İlk başarısız aşama gözlemi o aşamanın nedeniyle (`low_quality`) reddeder |
| 2 | `duplicate_check` | Kesin kapı | — | `retry` | `sha256` eşleşmesi, sürümün kısmi HNSW indeksinde yaklaşık en yakın gömmeler ve `phash` eşleşmesi aday toplar; her yakın aday iki Hamming uzaklığıyla doğrulanır (pHash ≤ 6, dHash ≤ 8). Bir tür referans görseli ya da `(created_at, id)` sırasında önce gelen silinmemiş bir gözlemin fotoğrafı reddeder (`duplicate`, `duplicate_of_id`). Sonra gelen bir kopya o gözlemin durumuna göre sayılır: reddedilmişse yok sayılır; doğrulanmış veya incelemedeyse uzman incelemesi (`duplicate_conflict`); hâlâ bekliyorsa deneme yeniden denenir. Böylece iki canlı kopyadan en fazla biri otomatik doğrulanır |
| 3 | `visual_recognition` | Skor | 0,5 | `retry` | Sınıflandırıcının ilk 5 tahmini. İlk tahmin etkin bir ansiklopedi kaydına çözülüyor ve güveni `min_prediction_confidence` (0,30) değerine ulaşıyorsa tür kesinleşir ve skor o güvendir; tahmin yoksa veya çözülemiyorsa `inconclusive`, skor 0 |
| 4 | `habitat_match` | Skor | 0,3 | `retry` | Ham nokta ile kesinleşen türün yayılış alanı (PostGIS, jeodezik): içeride 1,0; dışarıda `max(0, 1 − km / habitat_max_distance_km)` (50 km); gözlem ayı (UTC) `active_months` dışındaysa yarıya iner. Tür veya yayılış alanı yoksa `skipped` |
| 5 | `external_reference` | Skor | 0,2 | `retry` | Yapılandırılan dış kaynak (`mock`, `gbif`, `disabled` veya bir eklenti) kesinleşen tür ve saklanan H3 hücresi için. Tür yoksa `skipped`; konum `hidden` ise kaynak hiç çağrılmadan `skipped` |

- Toplam skor `passed`, `failed` ve `inconclusive` sonuçlu kural skorlarının
  `verification.weights` ile ağırlıklı ortalamasıdır; `skipped` ve `error`
  satırları ve ağırlığı olmayan kurallar ortalamaya girmez.
- GBIF adaptörü yalnızca tür anahtarını (`external_refs["gbif_key"]`) ve
  çözünürlük 6'ya (veya daha kabasına) kabalaştırılmış hücrenin poligonunu
  gönderir; ham nokta hiçbir zaman gitmez. Antimeridyeni kesen hücre
  `MULTIPOLYGON`'a bölünür, kutbu içeren hücre kutup başlığı olur. Kayıt sayısı
  skora çevrilir: 0 kayıt `inconclusive` 0,3; n ≥ 1 kayıt
  `min(1, 0,7 + 0,1 · log2 n)`. Zaman aşımı, ağ hatası, 429 ve 5xx
  "erişilemez" sayılır (yeniden deneme); diğer 4xx, 3xx ve 204 yanıtları
  kuralı atlar. Her sorgu kendi HTTP istemcisini ve toplam süre sınırını
  (`verification.external_timeout_seconds`, 3 sn) kullanır, yanıt 64 KiB ile
  sınırlıdır.
- `verification_logs.details` her kural için düz JSON'dur ve hiçbir zaman
  koordinat içermez; biçimler `builtin_rules.py` modül belgesindedir.

### 5.4 Karar kuralları

`decide()` saf bir fonksiyondur ve şu sırayla uygulanır:

1. Kesin başarısızlık (içerik denetimi, kopya veya çözülemeyen fotoğraf) →
   `rejected` ve nedeni.
2. `retry` politikalı bir hata → son deneme değilse yeniden deneme (gözlem
   `pending`), son denemeyse `expert_review` (`retries_exhausted`).
3. Okunamayan fotoğraf → `expert_review` (`media_unavailable`).
4. Aksi halde uygulanabilen bütün nedenler toplanır: kesinleşen tür yok →
   `no_prediction`; kesinleşen tür kullanıcının önerdiği türden farklı →
   `conflict`; toplam skor yok veya `verification.auto_verify_threshold`
   (0,80) altında → `low_confidence`; ardından kuralların istediği nedenler
   (ör. `duplicate_conflict`).
5. Hiç neden yoksa ve `staging`/`production` ortamında sınıflandırıcı sahte
   adaptörse → `mock_classifier`.
6. Neden varsa `expert_review` ve `observation.review_requested`; yoksa
   `verified` (`verification_method = automatic`, `confidence_score` = toplam
   skor) ve `observation.verified`.

Sahte sınıflandırıcı (`verification.classifier = mock`) kullanıcının önerdiği
türü `mock_classifier_confidence` (0,9) güvenle tahmin eder, öneri yoksa tahmin
vermez. Geliştirmede önerilen türü yayılış alanında ve mevsiminde olan bir
gözlem bu yüzden otomatik doğrulanır (ör. skor 0,95); önerisiz bir gözlem
`no_prediction` ile uzmana gider. Ayrıntılar
[ADR-15](#adr-15-doğrulama-hattı-eklenti-mimarisi-ve-karar-kuralları) ve
[ADR-18](#adr-18-model-adaptörleri-deterministik-sahte-sınıflandırıcı-ve-küçük-resim-gömücü).

### 5.5 Uzman kararı

`expert_review` durumundaki gözlem, kategorisi uzmanın uzmanlık alanlarından
biri olan (veya kategorisi olmayan) uzmanların kuyruğuna düşer; uzman kuyruk,
karar ekranı ve karar olmak üzere üç çağrıda karar verir (FOG-7,
[api.md](api.md#6-uzman-incelemesi-review)). Karar, kapsam kontrolünden sonra
satırı `FOR UPDATE` ile kilitler ve taze satırda sırasıyla durumu (başka bir
uzman karar verdiyse 409 `not_reviewable`) ve `version_id` değerini (ör.
sahibi bu sırada sildiyse 409 `stale_version`) denetler; ikinci karar
birinciyi sessizce ezemez. Aynı işlemde durum, tür, karar veren uzman,
hassasiyet (onayda türünki, retta `true`), yeniden genelleştirilmiş konum,
`expert_decision` adımında bir `verification_logs` satırı
(`attempt = max(verification_attempts, 1)`, `seq` = denemedeki en büyük değer
+ 1, `actor_id` = uzman) ve alan olayı yazılır. Commit'ten sonra fotoğraf
yeni duruma göre taşınır. Onay, gözlemin çakışan sonraki kopyalarını da aynı
işlemde sonuçlandırır ([bölüm 5.8](#58-kopyaların-sonuçlandırılması)). Konum
görünümü [bölüm 7.5](#75-uzman-paneli-ve-hassas-türler), karar gerekçesi
[ADR-16](#adr-16-uzman-inceleme-kapsamı-ve-konum-görünümü)'dadır.

### 5.6 Kurtarma: reconcile görevi

`circuif.verification.reconcile` (`maintenance` kuyruğu, 300 sn'de bir) iki
işi yapar ([ADR-19](#adr-19-takılan-doğrulamalar-için-reconcile-görevi)):

- **Takılan gözlemler:** `pending` veya `processing` durumunda, silinmemiş ve
  `updated_at` değeri `task_time_limit + retry_max_seconds + 60 sn`
  (varsayılan 750 sn) önce kalmış gözlemler 100'lük partilerle
  `FOR UPDATE SKIP LOCKED` ile seçilir ve `updated_at` dokunularak kiralanır
  (eşzamanlı veya sonraki çalışmalar aynı gözlemi bir takılma süresi boyunca
  atlar). Sonra: deneme bütçesi tükenmişse `expert_review`
  (`retries_exhausted`); `observation.submitted` satırı `dead` ise `pending`
  yapılır; satır hiç yoksa (temizlenmişse) yeni bir `observation.submitted`
  yazılır; aksi halde doğrulama görevi
  `uuid5(EVENT_NAMESPACE, "<event_id>:verification:reconcile:<deneme>")`
  kimliğiyle yeniden gönderilir.
- **Fotoğraf görünürlüğü onarımı:** karara bağlanmış veya silinmiş ve son
  60 sn içinde değişmemiş gözlemlerin türevleri olması gereken bucket'ta
  değilse `set_visibility` ile taşınır. İki geçiş yapılır: son 7 günde
  değişenler yeniden eskiye en fazla 10 × 200 satır
  (`ix_observations_updated_at_id` indeksiyle), ardından bütün karara
  bağlanmış/silinmiş gözlemler birincil anahtar sırasıyla çalışma başına
  25 × 200 satır; ikinci geçiş Redis'te sakladığı konumdan
  (`<önek>:verification:visibility_sweep`, süresiz) devam eder ve sona gelince
  baştan başlar. Böylece yanlış yerde kalan hiçbir fotoğraf terk edilmez;
  anahtarın kaybolması yalnızca taramayı baştan başlatır.

Görev hiçbir zaman başarısız olmaz (her hata loglanır, sonraki tik yeniden
dener) ve süre bütçesinin bitiminden 10 sn önce yeni iş başlatmaz.

### 5.7 Önemli noktalar

- Hattın her adımı `verification_logs` tablosuna kural adı, sürümü, skoru,
  ağırlığı ve açıklamasıyla, deneme içindeki sırasını veren `seq` numarasıyla
  yazılır; denetim izi `(attempt, seq)` sırasıyla okunur. Uzman kararın
  gerekçesini tek ekranda görür (FOG-7).
- Kalıcı ve loglanan hata metinleri `"<İstisnaSınıfı>: <sabit mesaj>"`
  biçimindedir; istisna metni (`str(exc)`) hiçbir zaman yazılmaz
  ([bölüm 8.6](#86-hata-ve-log-gizliliği)).
- Gözlem harita ve akış gibi herkese açık yüzeylere doğrulandıktan sonra
  çıkar; fotoğrafı da ancak o zaman herkese açık olur.
- Fotoğrafın özetleri kurallardan önce commit edildiği için aynı fotoğrafın
  iki kopyasından en az biri diğerini görür; kopya kuralının sıra
  bağımsızlığıyla birlikte iki canlı kopyadan en fazla biri otomatik
  doğrulanır.

### 5.8 Kopyaların sonuçlandırılması

Kopya kuralı ([bölüm 5.3](#53-yerleşik-kurallar-ve-skor)) bir fotoğrafın
sonra gönderilmiş ve o sırada zaten doğrulanmış veya incelemede olan bir
kopyasını bulursa özgün gözlemi `duplicate_conflict` nedeniyle uzmana
gönderir. Uzman özgünü onaylarsa iki canlı kopya kalmamalıdır. Bu yüzden
`approve` ve `correct_and_approve` (`review_service.settle_duplicate_copies`)
kararla aynı işlemde şunları yapar:

1. Özgünün en son hatasız `duplicate_check` satırından, `conflict: true` olan,
   sayılmamış ve yok sayma nedeni olmayan eşleşmelerin gözlem kimlikleri
   okunur. Kural, aggregate satırının nedenlerine değil eşleşmelere bakar;
   böylece son denemede başka bir kural hata verip neden listesi
   `retries_exhausted` olsa bile kopyalar sonuçlanır.
2. Kopyalar tek deyimde, yalnızca `(created_at, id)` sırasında özgünden sonra
   gelenler, `ORDER BY created_at, id FOR UPDATE` ile kilitlenir; silinmiş
   kopyalar atlanır.
3. `verified` bir kopyanın doğrulaması geri alınır: `rejected`,
   `rejection_reason = duplicate`, `duplicate_of_id` = özgün, `species_id` ve
   `verified_at` temizlenir, `verification_method = expert`,
   `verified_by_id` = uzman, konum fail-closed yeniden genelleştirilir ve
   `observation.verification_revoked` (kopyanın kendi türü, `reason =
   duplicate`, `original_observation_id`, `revoked_at`) yazılır.
   `expert_review` durumundaki bir kopya aynı biçimde reddedilir ve
   `observation.rejected` yazılır. Başka durumdaki kopyaya dokunulmaz.
4. Her kopyaya `expert_decision` adımında `duplicate_revocation` kuralıyla
   (sürüm `1`) bir denetim satırı yazılır; kopyaların olayları özgünün
   `observation.verified` olayını `causation_id` olarak taşır.

Commit'ten sonra önce özgünün, sonra her kopyanın fotoğrafı taşınır
(kopyalarınki özele döner); karar yanıtı sonuçlanan kopyaları
`duplicate_copies` alanında listeler ([api.md](api.md#63-karar-post-reviewobservationsobservation_iddecision)).
Projeksiyon tüketicileri geri alma olayını silme gibi işler: ajanda kaydı,
akış gönderisi, ısı haritası katkısı ve yarışma girdisi kalkar; kopyanın
sahibine `observation_rejected` bildirimi gider. Rozetler geri alınmaz
([bölüm 5.13](#513-rozet-kural-motoru)).

Kilit sırası `(created_at, id)`'dir, yalın `id` değildir: kopya kuralı
"sonra gelen"i bu sırayla tanımlar ve her karar önce kendi satırını kilitler.
Kimlikler uygulamada, `created_at` işlem başında üretildiği için iki sıra
eşzamanlılıkta ayrışabilir; `id` sırasıyla kilitleyen iki karar birbirini
bekleyip kilitlenebilirdi (bir test bunu `deadlock detected` ile gösterir).
Geri alma zincirleme değildir: geri alınan bir kopyanın kendi çakışmaları
ancak onun onayıyla sonuçlanırdı ([ADR-27](#adr-27-kopyaların-uzman-onayında-sonuçlandırılması)).

### 5.9 Akış: FeedScorer ve hibrit fan-out

**Gönderiler.** `feed` tüketicisi (`circuif.fanout.feed`) doğrulanan bir
gözlem için `social.service.ensure_observation_post` ile bir `observation`
gönderisi oluşturur: içerik görünürlüğü `public` veya `followers` olan
gözlemler paylaşılır, `private` gözlemler hiç paylaşılmaz. Bir gözlemin
yalnızca bir paylaşımı olabilir (`uq_posts_observation_share`); silinmiş bir
paylaşım yeniden oluşturulmaz. Fotoğraf ve not gönderileri Faz 4'tedir.

**Sıralama.** `FeedScorer` (`app/modules/feed/scorer.py`) her adayın skorunu
özelliklerin ağırlıklı toplamı olarak hesaplar:

`skor = Σ wᵢ · clamp(fᵢ)`; her özellik değeri [0, 1] aralığına sıkıştırılır,
`NaN` 0 sayılır, ağırlığı olmayan özellik hesaplanmaz.

| Özellik | Değer | Varsayılan ağırlık |
| --- | --- | --- |
| `recency_decay` | `0,5 ^ (yaş_saat / recency_half_life_hours)`; yarı ömür 18 sa | 0,35 |
| `affinity` | Yazar okuyucunun kendisi 1,0; karşılıklı takip 0,85; okuyucu yazarı takip ediyor 0,7; aksi halde 0 (yalnızca kabul edilmiş takipler) | 0,25 |
| `species_rarity_bonus` | Türün nadirliği (`species.service.rarity_of`: endemik 1,0, koruma altında 0,8, aksi halde `rarity_score`); türsüz gönderide 0 | 0,15 |
| `verification_confidence` | Otomatik doğrulamanın toplam skoru, uzman kararında 1,0; bilinmiyorsa 0,5 | 0,10 |
| `engagement_velocity` | `1 − exp(−v / engagement_scale)`, `v = (beğeni + 2·yorum + kaydetme) / (yaş_saat + 2)^1,5`; ölçek 0,5 | 0,10 |
| `geo_proximity` | `exp(−d / proximity_scale_km)`, `d` = `near` hücre merkezi ile gönderinin herkese açık konumu arasındaki büyük daire uzaklığı (km); ölçek 50 km; `near` veya konum yoksa 0 | 0,05 |

Ağırlıklar `CIRCUIF_FEED__WEIGHTS` ile değiştirilir (sonlu, negatif olmayan,
toplamı pozitif). Yeni bir özellik mevcut kodu değiştirmeden eklenir: `name`
ve `value(candidate, viewer)` taşıyan bir sınıf
`CIRCUIF_FEED__FEATURE_PLUGINS` içinde içe aktarma yoluyla adlandırılır ve
ağırlıklara eklenir. Kayıtlı bir özelliği adlandırmayan ağırlık veya
yüklenemeyen eklenti API'nin açılmasını engeller (router lifespan'i).
Özellikler saftır ve yalnızca herkese açık veriyi görür; bir özellik
`values(candidates, viewer)` sunarsa yüzlerce aday tek çağrıda puanlanır
(`score_many`). Gerekçe: [ADR-21](#adr-21-feedscorer-eklentili-sıralama-özellikleri).

**Redis yerleşimi** (`app/modules/feed/timeline.py`, anahtarlar
`CIRCUIF_REDIS__KEY_PREFIX` altında):

| Anahtar | Tür | İçerik |
| --- | --- | --- |
| `feed:post:{post_id}` | HASH | Yazar, tür, gözlem, oluşturma zamanı, görünürlük, tür, nadirlik, güven, herkese açık konum (`lat`/`lon`, gizli konumda yok), sayaçlar, `deleted`, `eligible`; TTL `post_meta_ttl_seconds` (30 gün) |
| `feed:home:{user_id}` | ZSET | Okuyucunun ana zaman çizelgesi, skor oluşturma zamanı (ms), en fazla `home_timeline_max` (800) |
| `feed:author:{user_id}` | ZSET | Yazarın son canlı gönderileri, en fazla `author_timeline_max` (200) |
| `feed:explore` | ZSET | Herkese açık, akışa uygun gönderiler, en fazla `explore_max` (5000) |
| `feed:snap:{snapshot_id}` | ZSET | Bir ilk sayfanın sıralaması; skor **sıra numarasıdır** (0 en iyi), `FeedScorer` skoru değildir; TTL `snapshot_ttl_seconds` (900 sn) |
| `feed:snapmeta:{snapshot_id}` | HASH | Sahibi (`viewer`: kullanıcı kimliği veya `anon`) ve tür (`home`/`explore`); aynı TTL |
| `feed:explore:shared:{near_r4 veya none}` | STRING | Anonim okuyucuların paylaştığı keşfet anlık görüntüsünün kimliği; TTL `explore_snapshot_ttl_seconds` (30 sn) |
| `feed:snapreuse:{user_id}:{home veya explore}` | STRING | Okuyucunun yeniden kullanılabilir ilk sayfa sıralaması: anlık görüntü kimliği, kaynak zaman çizelgeleri ve parmak izi (`near` hiçbir zaman); TTL `snapshot_reuse_seconds` (30 sn) |
| `feed:rebuild:{timeline}` | STRING | Yeniden kurma kilidi (`SET NX PX 10000`) |
| `feed:celeb:{author_id}` | STRING | `1`/`0`: yazarın kabul edilmiş takipçisi `celebrity_follower_threshold` (10 000) veya fazla mı; TTL 600 sn |

Üç zaman çizelgesi `home_timeline_ttl_seconds` (7 gün) TTL taşır ve her
okumada yenilenir: kimsenin okumadığı bir zaman çizelgesi süresi dolunca
sonraki okumada PostgreSQL'den yeniden kurulur.

**Hibrit push/pull fan-out.** Tüketici gönderiyi yazarın zaman çizelgesine,
herkese açıksa keşfete ve yazarın kendi ana zaman çizelgesine ekler, sonra
yazarın ünlü bayrağını yeniler (takipçi sayısı eşikte kesilerek sayılır).
Eşiğin altındaki yazarın gönderisi kabul edilmiş takipçilerin **var olan**
ana zaman çizelgelerine `fanout_batch_size` (500) kişilik partilerle itilir
(push); takipçilere özel gönderiler yalnızca takipçilere ve yazara gider,
keşfete hiç girmez. Ünlü yazarların gönderileri itilmez: okuyucu ilk sayfada
takip ettiği her ünlünün yazar zaman çizelgesinden en yeni
`celebrity_candidates` (50) gönderiyi çeker (pull). Böylece 10 000 takipçili
bir yazarın gönderisi 10 000 yazım değil tek yazımdır.

**Tutarlılık kuralları.** `feed:post` anahtarına her yazım tek bir Lua
betiğinden geçer (kipler: `live`, `fill`, `push`, `tombstone`).
`deleted=1` yapışkan bir mezar taşıdır: yazıldıktan sonra betik o gönderi için
ne hash'e ne bir zaman çizelgesine bir şey yazar. Zaman çizelgelerine yalnızca
varsa yazılır (fan-out zaman çizelgesi oluşturmaz) ve her ekleme aynı çağrıda
sınıra kırpılır. Silme ve geri alma: tüketici paylaşımı yumuşak siler,
eksiksiz mezar taşını yazar ve kimliği keşfet, yazar ve yazarın ana zaman
çizelgelerinden aynı betik çağrısında, eşiğin altındaki takipçilerin ana
zaman çizelgelerinden partilerle çıkarır.

**Soğuk yeniden kurma.** Eksik bir zaman çizelgesi okunurken PostgreSQL'den
(son `rebuild_lookback_days`, 30 gün) yeniden kurulur. Kilidi alan okuyucu
önce `"_"` işaretini ekler (anahtar artık vardır, eşzamanlı fan-out içine
yazar), satırları ekler (mezar taşlı gönderileri atlayarak; hiçbir zaman
`DEL`/`RENAME` yapmaz), işareti çıkarır ve kırpar. Kilidi alamayan okuyucu en
fazla 2 sn bekler, sonra kendi veritabanı satırlarını yazmadan kullanır; aynı
süreçteki eşzamanlı okuyucular tek bir yeniden kurmayı paylaşır. Okuyucular
`"_"` işaretini yok sayar.

**Okuma yolu.** İlk sayfa: (1) adaylar (ana akışta ana zaman çizelgesinin en
yeni `candidate_limit` (300) kimliği, ünlülerden çekilenler, aday sayısı
`explore_fill_min` (100) altındaysa keşfetten tamamlananlar; keşfette
keşfetin en yenileri); (2) `feed:post` hash'leri, eksikler PostgreSQL'den
kurulup yalnızca oluşturma kipinde geri yazılır; (3) süzme (silinmiş veya
akışa uygun olmayanlar kaynak zaman çizelgesinden de çıkarılır; engelli,
etkin olmayan veya profili görülemeyen yazarlar; okuyucunun göremeyeceği
takipçilere özel gönderiler; özel gönderiler; keşfette herkese açık
olmayanlar); (4) `FeedScorer` ile toplu sıralama ve anlık görüntü. Her sayfa
(ilk ve imleçli, yeniden kullanılan dahil) döndürülmeden önce PostgreSQL'e
karşı denetlenir: hiçbir yerde görünmemesi gereken gönderi mezar taşı alır ve
zaman çizelgelerinden çıkarılır; yalnızca bu okuyucu için görünmez olan öğe
Redis'e dokunmadan atlanır. Atlananların yerine anlık görüntüden yenileri
alınır (en fazla 4 tur). Hidrasyon toplu yapılır: sayfa boyutundan bağımsız
6 SQL deyimi.

**Anlık görüntü ve 410.** İmleç `[snapshot_id, offset]` taşır. Anlık
görüntünün süresi dolmuşsa 410 `feed_expired` döner ve istemci ilk sayfayı
yeniden ister; başka bir okuyucunun veya diğer akışın anlık görüntüsü 422
`invalid_cursor`'dır. Anonim keşfet okuyucuları `near` hücresinin
çözünürlük 4 atası başına tek bir sıralamayı 30 sn paylaşır. `near`
göndermeyen kimliği doğrulanmış bir ilk sayfa, girdilerinin parmak izi
(takipler, karşılıklı takipler, engellemeler, her kaynak zaman çizelgesinin
boyutu ile en yeni ve en eski girdisi, puanlayıcı ve aday ayarları)
değişmediyse önceki sıralamayı 30 sn yeniden kullanır; bu sürede yalnızca
sıra ve sıralama süzgecinden geçen adaylar eskiyebilir, sayfa denetimi her
seferinde çalışır. `near` ile yapılan sıralamalar hiç yeniden kullanılmaz
(işaretçi `near`'a bağlı olmak zorunda kalırdı). Boş (Redis'te var olmayan)
bir zaman çizelgesinden okunan sıralama da yeniden kullanılmaz: fan-out var
olmayan zaman çizelgesine yazmadığı için yeni bir gönderi onun durumunu
değiştirmez. Gerekçe:
[ADR-22](#adr-22-akış-redis-zaman-çizelgeleri-hibrit-fan-out-ve-sıralama-anlık-görüntüsü).

### 5.10 Harita ve ısı haritası

**Kilometre ızgarası.** Isı haritası H3 altıgen hücreleriyle toplanır; "km
bazlı ızgara" bu çözünürlüklerdir:

| Çözünürlük | Ortalama hücre alanı | Ortalama kenar | Yakınlaştırma (`zoom`) |
| --- | --- | --- | --- |
| 4 | ≈ 1770 km² | ≈ 26 km | ≤ 6 |
| 5 | ≈ 253 km² | ≈ 9,9 km | 7–8 |
| 6 | ≈ 36,1 km² | ≈ 3,7 km | ≥ 9 |

Sunulan çözünürlükler `CIRCUIF_GEO__HEATMAP_H3_RESOLUTIONS` değeridir:
{4, 5, 6} kümesinin boş olmayan, 5'i içeren ("burada keşfedilebilir"
çözünürlük 5 sayılarını okur) ve hassas çözünürlükten ince olmayan bir alt
kümesi. Isı haritası hassas ve hassas olmayan türleri karıştırdığı için hiçbir
istek ve yapılandırma çözünürlük 6'dan incesini sunduramaz.

**Katkı defteri.** `heatmap_contributions` ısı haritasını besleyen her gözlem
için bir satır tutar: doğrulanmış, silinmemiş, içerik görünürlüğü `public`,
konumu gizli olmayan (saklanan hücre bilinen) ve türü bilinen gözlemler.
Takipçilere özel ve özel gözlemler ısı haritasına ve "burada
keşfedilebilir"e hiç girmez. Satır, genelleştirmenin sakladığı hücrenin
(`observations.generalized_grid_id`) çözünürlük 4, 5 ve 6 atalarını
(`cell_r4`, `cell_r5`, `cell_r6`; saklanan hücre daha kabaysa ince sütunlar
NULL), `observed_at` değerinin UTC ayını ve hassasiyet anlık görüntüsünü
taşır. Harita ham noktayı hiçbir zaman okumaz.

**Danışma kilidiyle yeniden hesaplama.** Her `heatmap_cells` satırı tam
olarak bir çözünürlük 4 hücresinden türer; bu yüzden bir satır kendi
**grubunun** `(species_id, month, cell_r4)` katkılarının saf bir
fonksiyonudur. `recompute_group` grubun bütün satırlarını yapılandırılmış her
çözünürlükte yeniden hesaplar (`count(*)`, `max(observed_at)`,
`bool_or(is_sensitive)`, türün kategorisi; katkısı kalmayan satırlar silinir)
ve bunu gruba anahtarlı `pg_advisory_xact_lock` altında yapar (anahtar
`heatmap:{species}:{month}:{cell_r4}` metninin işaretli 64 bit blake2b
özeti). Kilit verildikten sonra başlayan bir yeniden hesap önceki sahibin
commit ettiği her katkıyı görür; eşzamanlı tüketiciler ve yeniden kurma hiçbir
güncellemeyi kaybetmez (kilitsiz bir testte 12 yerine 1 sayılır). Sayılar
artırılmaz, defterden hesaplanır: tekrar teslimde, eşzamanlılıkta ve her
varış sırasında kesindir. `heatmap-rebuild` komutu her grubu aynı kilitle
kendi kısa işleminde yeniden hesaplar, sonra hiçbir katkının desteklemediği
ve yapılandırılmamış çözünürlüklerdeki satırları grup grup siler. Gerekçe:
[ADR-23](#adr-23-isı-haritası-katkı-defteri-ve-grup-kilidiyle-yeniden-hesaplama).

**Endemik gizlilik koruyucusu.** Bütün konum kuralları
`SensitiveLocationGuard` (`app/modules/map/privacy.py`) içindedir
([bölüm 7.7](#77-harita-akış-ve-topluluk-yüzeylerinde-gizlilik)): hassas
türler nokta, küme veya yakındaki son gözlem kartı olarak hiç görünmez
(gözlemin anlık görüntüsüne ek olarak türün güncel hassasiyeti de
denetlenir); ısı haritası çözünürlüğü yakınlaştırmadan seçilirken sunulan
kümeye sıkıştırılır, açıkça istenen sunulmayan çözünürlük 422
`invalid_resolution` olur; hassas türün yayılış alanı "burada
keşfedilebilir" puanında hiç kullanılmaz. Gerekçe:
[ADR-25](#adr-25-harita-gizlilik-koruyucusu-ve-istemcinin-hesapladığı-konum-hücresi).

**Okuma yolu.**

- *Isı haritası:* görünümün hücre sayısı önce H3 çağrısı yapmadan tahmin
  edilir; tahmin `1,2 × max_cells_per_query` (4000) değerini aşarsa
  çözünürlük kabalaştırılır, en kabada da aşarsa 422 `bbox_too_large`.
  Hücreler ancak sonra (bir iş parçacığında) sayılır. Sayılar karo başına (iki
  çözünürlük üstteki ata) önbelleklenir; eksik karolar tek sorguda yüklenir.
- *Noktalar ve kümeler:* görünüm slippy-map karolarına genişletilir (16'dan
  fazla karo gerekirse daha kaba karolar); her karonun herkese açık nokta
  satırları önbelleklenir ve bellekte görünüme süzülür. Her süreç önbellekten
  okuduğu karoların çözülmüş satırlarını önbellek baytlarına anahtarlı ve
  toplam 50 000 satırla sınırlı tutar. `zoom ≥ cluster_max_zoom` (13) veya
  en fazla `points_max` (500) nokta varsa noktalar, aksi halde
  `clamp(zoom − 3, 2, 9)` çözünürlüğünde kümeler döner.
- *Burada keşfedilebilir:* `near` hücresinin çözünürlük 5 atasının
  `discoverable_ring` (1) halkasında, `ay ± discoverable_month_window` (1)
  aylarındaki ısı haritası sayıları ve türün yayılış alanının atanın merkezini
  kapsayıp kapsamadığı: `skor = yakın_sayı + (yayılış alanında ise max(1, M))`.
- *Yakındaki son gözlemler:* `near` merkezine `recent_radius_km` (25 km)
  uzaklıkta, son `recent_days` (30) günde doğrulanmış, herkese açık ve hassas
  olmayan gözlemler (GiST ön süzgeci ve coğrafya üzerinde `ST_DWithin`).

**Önbellek ve tazelik.** Harita önbellekleri yalnızca TTL ile sınırlıdır
(sürüm anahtarı yoktur): `map-heatmap` (`heatmap_cache_seconds`, 120 sn),
`map-points` ve `map-recent` (`points_cache_seconds`, 60 sn). Kullanıcı
nesneleri, engellemeler, koruyucu ve fotoğraf URL'leri önbellekten sonra her
istekte uygulanır. Önbellekten gelen nokta ve kartlar döndürülmeden önce
PostgreSQL'e karşı yeniden denetlenir (`still_public`): bu arada silinen,
doğrulaması geri alınan veya herkese açık olmaktan çıkan gözlem TTL'yi
beklemeden kaybolur; kümeler de denetlenmiş satırlardan sayılır. Fotoğraflar
yalnızca public bucket URL'siyle sunulur, hiçbir zaman presigned değildir.
Yakındaki son gözlem önbelleğinin anahtarı `near` hücresini değil, JWT
anahtarından türetilmiş bir HMAC özetini taşır.

### 5.11 Keşif ajandası

`agenda` tüketicisi (`circuif.default.agenda`) doğrulanan gözlem için
`journal_entries` satırı ekler (`ON CONFLICT (observation_id) DO NOTHING`):
doğrulanan türün kategorisi, gözlem zamanı ve doğrulandığı andaki içerik
görünürlüğü (`journal_entries.visibility`) kopyalanır. Silme ve geri almada
kayıt kalkar.

Her ekleme ve silmeden önce `(kullanıcı, tür)` grubu
`pg_advisory_xact_lock(hashtextextended('journal:<user>:<species>', 0))` ile
kilitlenir ve "ilk gözlem" yeniden seçilir: önce diğer işaretler temizlenir,
sonra en erken kayıt (`observed_at`, eşitlikte `observation_id`) işaretlenir
(`uq_journal_entries_first_species`). Kilit yalnızca yeniden seçimin
etrafında değil, yazımdan önce alınır; böylece aynı gruba bütün yazımlar
sıralanır ve silme ile ekleme kilitlenmez. Daha erken bir gözlemin sonradan
doğrulanması ve eşit zamanlar doğru sonucu verir.

Okuma: sahibi her kaydı görür; diğerleri profil görünebilirliğine
(`can_view_profile`) ve `show_journal_publicly` ayarına bağlı olarak yalnızca
`public` ve (kabul edilmiş takipçiyse) `followers` kayıtlarını görür. Süzme
SQL'de, keyset sayfalamadan önce yapılır; gözlemin güncel durumu ve
görünürlüğü ayrıca denetlenir (fail-closed). Sahibi dışındakilere
`is_first_of_species` her türün görünen en erken kaydı için ilişkili bir
`NOT EXISTS` ile hesaplanır; gizli bir erken gözlemin varlığı ele verilmez.
Özet (`/journal/summary`) toplamları ve kategori başına tür sayımlarını verir
([api.md](api.md#7-keşif-ajandası-journal)).

### 5.12 Bildirimler

`notifications` tüketicisi (`circuif.default.notifications`) altı olayı
uygulama içi bildirime çevirir (eşleme:
[api.md](api.md#85-bildirim-türleri)). Alıcı olayın kullanıcısıdır
(`contest.finalized` için her katılımcı); etkin olmayan veya türü uygulama
içi kanal için kapatmış alıcılar atlanır. Satırlar
`dedupe_key = "<event_id>:<kind>"` ile `ON CONFLICT (user_id, dedupe_key)
DO NOTHING` eklenir ve olay aynı işlemde sahiplenilir. `contest.finalized`
katılımcıları kullanıcı kimliği sırasıyla `CIRCUIF_NOTIFICATIONS__CONTEST_BATCH_SIZE`
(500) kişilik partilerle, her parti kendi işleminde işlenir ve olay son
partiyle sahiplenilir; yarıda kesilen bir teslim işlenmiş partileri dedupe
anahtarı sayesinde ikinci satır üretmeden tekrarlar. Payload'lar koordinat,
ad veya serbest metin taşımaz. Okunmuş bildirimler 180 gün sonra her gece
silinir; okunmamışlar silinmez.

### 5.13 Rozet kural motoru

Rozetler veridir: her `badges` satırı bir strateji adı (`rule_type`) ve onun
parametrelerini (`rule_params`) taşır; yeni bir rozet veya eşik dağıtım
gerektirmez (açık/kapalı ilkesi). Strateji bir `BadgeRule`'dur
(`app/modules/badges/rules.py`): onu tetikleyebilecek olayları (`triggers`),
parametre modelini (`params_model`, katı, bilinmeyen anahtar yok) ve
`BadgeFacts` üzerinde saf bir `evaluate` fonksiyonunu tanımlar. Kural kaydı
(`BadgeRuleRegistry`) yerleşik kurallarla ve `CIRCUIF_BADGES__RULE_PLUGINS`
içindeki içe aktarma yollarıyla kurulur; bir kural türünü iki kez kaydetmeyi,
alınan olaylar dışında tetikleyici bildiren kuralı ve kural olmayan nesneyi
reddeder. Kayıt API'nin açılışında (router lifespan'i) ve işçinin açılışında
(`worker_init`) kurulur: bozuk bir eklenti API'yi açtırmaz, işçiyi 1 koduyla
durdurur.

| Kural türü | Parametreler | Tetikleyici | Davranış |
| --- | --- | --- | --- |
| `unique_species_count` | `threshold ≥ 1`, isteğe bağlı `category_code` (kategori uzmanlığı) | `observation.verified` | Farklı doğrulanmış tür sayısı eşiğe ulaşınca bir kez |
| `endemic_species_count` | `threshold ≥ 1` | `observation.verified` | Farklı endemik tür sayısı eşiğe ulaşınca bir kez |
| `verified_observation_count` | `threshold ≥ 1` | `observation.verified` | Doğrulanmış gözlem sayısı eşiğe ulaşınca bir kez |
| `contest_winner` | `max_rank ≥ 1` | `contest.finalized` | Sırası `max_rank` veya daha iyi olan kazanana yarışma başına bir kez (`context_key` = yarışma kimliği); yalnızca tekrarlanabilir rozetlerde |
| `contest_wins_count` | `threshold ≥ 1` | `contest.finalized` | Kazanılan yarışma sayısı eşiğe ulaşınca bir kez |
| `contest_prize` | — | `contest.finalized` | Kendisi hiçbir şey vermez: yalnızca bir yarışmanın `prize_badge_id` değeri olarak verilen ödül rozetlerinin kural türüdür |

Sayım kuralları rozet tekrarlanabilir olsa bile kilometre taşını bir kez
verir (`context_key = ''`). Kullanılamayan bir rozet (kayıtlı olmayan kural
türü, geçersiz parametreler, hata veren veya biçimsiz karar döndüren kural)
atlanır ve kayıt başına bir kez loglanır; diğer rozetler normal
değerlendirilir.

**Varsayılan katalog** (`app/modules/badges/catalogue.py`, migration 0004
sabit UUIDv7 kimlikleriyle `ON CONFLICT (code) DO NOTHING` olarak ekler; bir
birim testi iki kopyayı eşit tutar):

| Kod | Ad | Kademe | Kural |
| --- | --- | --- | --- |
| `first_discovery` | İlk Keşif | `bronze` | `unique_species_count`, eşik 1 |
| `curious_explorer` | Meraklı Kâşif | `silver` | `unique_species_count`, eşik 10 |
| `naturalist` | Doğa Bilgini | `gold` | `unique_species_count`, eşik 50 |
| `endemic_hunter` | Endemik Avcısı | `gold` | `endemic_species_count`, eşik 1 |
| `endemic_guardian` | Endemik Koruyucusu | `platinum` | `endemic_species_count`, eşik 10 |
| `expert_plant`, `expert_flower`, `expert_tree`, `expert_animal`, `expert_insect`, `expert_rock`, `expert_mountain` | Bitki, Çiçek, Ağaç, Hayvan, Böcek, Taş ve Kayaç, Dağ Uzmanı | `gold` | `unique_species_count`, eşik 10, kategoriye göre |
| `contest_champion` | Yarışma Şampiyonu | `special` | `contest_winner`, `max_rank` 1, tekrarlanabilir |
| `contest_podium` | Yarışma Kürsüsü | `gold` | `contest_winner`, `max_rank` 3, tekrarlanabilir |

**Tüketici** (`circuif.badges.award`):

- `observation.verified`: gözlem olay işlenirken hâlâ doğrulanmış, silinmemiş
  ve içerik görünürlüğü `public` ise gözlemcinin keşif istatistikleri
  (farklı tür sayısı, kategori başına, endemik, doğrulanmış gözlem sayısı;
  hepsi yalnızca herkese açık gözlemlerden) ve yarışma galibiyetleri okunur
  ve olayın tetiklediği etkin rozetler değerlendirilir. Ödüller herkese
  açıktır; özel ve takipçilere özel gözlemler sayılmaz ve değerlendirme
  tetiklemez.
- `contest.finalized`: olaydaki her kazanan yarışmanın `prize_badge_id`
  rozetini alır (rozet pasif olsa bile; tekrarlanabilir rozette `context_key`
  = yarışma kimliği, değilse `''`; `contest_id` her durumda yazılır) ve
  `contest_winner`, `contest_wins_count` ile eklentiler kazananın sırası ve
  galibiyet sayısıyla değerlendirilir.
- Tek işlem olayı sahiplenir (ilk deyim), ödülleri `(user_id, badge_id,
  context_key)` sırasıyla `ON CONFLICT DO NOTHING RETURNING` ile ekler (bu
  sıra eşzamanlı sonuçlandırmalarda kilitlenmeyi önler) ve her yeni satır için
  `badge.awarded` yazar; commit'ten sonra relay hemen tetiklenir. Ödüller
  yalnızca etkin hesaplara verilir.

**Otomatik geri alma yoktur.** Sonraki bir silme veya geri alma bir sayıyı
düşürse de verilmiş rozet kalır: başarılar kalıcıdır. Moderatör bir ödülü
geri alabilir; satır `revoked_at` ve `revoked_by_id` ile korunur, benzersizlik
kısıtı sayesinde ödül bir daha verilmez ve geri alınmış ödüller hiçbir
listede görünmez. Liderlik tablolarından gizlenen bir kullanıcının yarışmada
kazandığı ödüller başkalarına gösterilmez
([api.md](api.md#113-bir-kullanıcının-rozetleri-get-usersuser_idbadges)).
Gerekçe: [ADR-24](#adr-24-rozet-kural-motoru-veri-olarak-rozetler-ve-strateji-kaydı).

### 5.14 Yarışmalar

**Yaşam döngüsü.**

```mermaid
flowchart LR
  DRAFT["draft"] -->|"publish (moderatör)"| SCHED["scheduled"]
  SCHED -->|"starts_at"| ACTIVE["active"]
  ACTIVE -->|"ends_at"| FIN["finished"]
  FIN -->|"ends_at + ek süre"| FINAL["finished, finalized_at dolu"]
  FINAL -->|"archive (moderatör)"| ARCH["archived"]
```

`circuif.maintenance.contest_lifecycle` her `lifecycle_interval_seconds`
(60 sn) çalışır. Zaman geçişlerini tek bir `UPDATE` deyimiyle uygular: deyim
değiştireceği her yarışmayı güncellemeden önce kimlik sırasıyla
`FOR NO KEY UPDATE` kilitler. Girdi yazanlar bir kullanıcının yarışmalarını
da kimlik sırasıyla `FOR SHARE` kilitlediği için ikisi birbirini bekler ama
kilitlenmez (ör. biri biterken diğeri başlayan haftalık yarışmalar). Ardından
ek süresi (`finalize_grace_hours`, 48 sa) dolmuş her bitmiş yarışma kendi
işleminde, `FOR UPDATE SKIP LOCKED` ile (meşgul olan sonraki tike kalır)
sonuçlandırılır. Ek süre, bitişte hâlâ uzman incelemesinde olan gözlemlerin
doğrulanınca sayılabilmesi içindir. `contest-finalize SLUG` komutu ek süreyi
beklemeden ve kilidi bekleyerek sonuçlandırır.

**Sonuçlandırma** (tek işlem): `finalized_at IS NULL` kilit altında yeniden
denetlenir; her katılımcı sıralanır ve `final_rank` ile `is_winner` (pozitif
puanlı ilk `winners_count`, 3) yazılır; yarışmaya bağlı her topluluk
etkinliğine adsız kazanan özeti yazılır; `finalized_at` ve `contest.finalized`
yazılır. Yarışma tam bir kez sonuçlanır ve girdiler sonra değişmez (girdi
yazanlar yalnızca `finalized_at` boşken ilerler).

**Girdiler** (`circuif.default.contests`). Katılım açıktır
(`POST /contests/{slug}/join`), girdiler otomatiktir: katılımcının doğrulanan
gözlemi, katıldığı `scheduled`, `active` veya `finished` ve sonuçlanmamış her
yarışmanın, `starts_at <= observed_at < ends_at` penceresindeyse ve uygunsa
girdisidir. Uygunluk: içerik görünürlüğü `public` (liderlik tabloları
herkese açıktır), türü bilinen, kategorisi yarışmanın kategorilerinden,
`endemic_only` yarışmada endemik, bölgeli yarışmada konumu gizli olmayan ve
**herkese açık konumu** bölgede kalan (`ST_Covers`, ham nokta hiç
kullanılmaz). Kilit sırası: gözlem `FOR SHARE`, kullanıcının açık yarışmaları
kimlik sırasıyla `FOR SHARE`, katılımcı `FOR UPDATE`; girdi `ON CONFLICT
(contest_id, observation_id) DO NOTHING` eklenir ve katılımcı bütün
girdilerinden yeniden puanlanır. Silme ve geri almada önce katılımcılar
kilitlenir, sonra girdiler okunur; böylece eklenmekte olan bir girdi de
görülür. Katılım iki işlemdir: katılım satırı commit edilir, sonra pencerenin
uygun doğrulanmış gözlemleri sayfalar halinde eklenir; katılımla yarışan bir
doğrulama tam bir kez sayılır.

**Puanlama** (`app/modules/contests/scoring.py`, saf fonksiyonlar).
Katılımcının girdileri `(observed_at, observation_id)` sırasıyla dizilir;
ilk `max_entries_per_user` girdi sayılır (`NULL` sınırsız), sonrakiler
`disqualified` ve 0 puandır.

| `scoring_rule` | Sayılan girdinin puanı |
| --- | --- |
| `unique_species` | Her türün ilk sayılan girdisi 1, diğerleri 0 |
| `endemic_count` | Aynısı, yalnızca endemik türler (diğerleri 0) |
| `verified_count` | Her sayılan girdi 1 |
| `rarity_weighted` | Her türün ilk sayılan girdisi `1 + 2 · nadirlik` (nadirlik 0–1), diğerleri 0 |

`score` puanların toplamı, `entry_count` sayılan girdi sayısı,
`last_scored_at` puan getiren en son girdinin `created_at` değeridir. Bütün
girdi kümesinden yeniden hesaplamak sonucu kesin ve varış sırasından bağımsız
kılar.

**Eşitlik bozma ve canlı liderlik tablosu.** Sıra `score` azalan,
`last_scored_at` artan (puansızlar sonda: eşit puanda o puana önce ulaşan
önde), `user_id`'dir; `ix_contest_participants_leaderboard` indeksinin
sırasıdır. Sıralar paylaşılmaz; kazananlar pozitif puanlı ilk `winners_count`
katılımcıdır. Liderlik tablosu sonuçlandırmaya kadar canlıdır: `{items,
finalized}` slug ve limit başına 5 sn önbelleklenir, çağıranın `me` değeri
her istekte hesaplanır, engellemeler her istekte uygulanır; etkin olmayan veya
liderlik tablolarından gizlenen kullanıcılar `null` gösterilir (bu ikisi
önbellek süresi kadar gecikebilir).

**Yönetim kuralları.** `scheduled` bir yarışmanın kural alanları (pencere,
puanlama, kategoriler, bölge, endemik bayrağı, girdi sınırı), mevcut veya yeni
başlangıç şimdiden en fazla 5 dk sonraya düştüğünde donar (409
`contest_locked`): o andan sonra bir gözlem girdi olabilir ve kurallar mevcut
puanlarla uyuşmaz hale gelirdi. Bölge en az
`CIRCUIF_CONTESTS__REGION_MIN_AREA_KM2` (100 km²; ayarın alt sınırı 36,2 km²,
bir çözünürlük 6 hücresinin ortalama alanı) olmalıdır: daha küçük bir bölgeye
üyelik hassas bir gözlemin hücresini daraltabilirdi. Gerekçe:
[ADR-26](#adr-26-yarışmalar-yaşam-döngüsü-ek-süre-puanlama-ve-kilit-sırası).

### 5.15 Duyurular ve topluluk etkinlikleri

- **Duyurular** (`announcements`): `published_at` boşsa yayımlanmamıştır;
  herkese açık liste yayımlanmış ve süresi dolmamışları sabitlenmişler önce,
  sonra en yeni sırasıyla verir. Bir duyuru bir yarışmaya veya etkinliğe
  bağlanabilir.
- **Topluluk etkinlikleri** (`events`; alan olaylarıyla ilgisi yoktur):
  `draft` → `published` → `completed`, `draft`/`published` → `cancelled`.
  `meeting_point` organizatörün herkese açık buluşma noktasıdır, gözlem verisi
  değildir. Arşiv galerisi yalnızca doğrulanmış, herkese açık ve silinmemiş
  gözlemlerin fotoğraflarını public bucket URL'siyle gösterir; kaynak gözlem
  silinirse fotoğraf listeden düşer.
- **Kazanan özeti:** yarışma sonuçlanınca bağlı etkinliklere adsız bir özet
  (`{contest_id, finalized_at, winners: [{user_id, rank, score}]}`) yazılır;
  sonuçlanmış bir yarışmaya sonradan bağlanan etkinliğe özet kopyalanır, bağ
  değişince yeniden hesaplanır. Adlar okuma anında çağırana göre işlenir
  (etkin olmayan, gizlenen veya engelli kullanıcılar `null`).

## 6. Olay teslim semantiği

```mermaid
flowchart LR
  UC["Kullanım senaryosu<br/>(modül servisi)"] -->|"aynı işlem"| OB[("outbox_events<br/>status = pending")]
  OB --> RELAY["Outbox relay<br/>outbox_relay kuyruğu"]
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
  W -->|"akış zaman çizelgeleri"| RD[("Redis")]
  W -->|"başarısız veya sert süre sınırı:<br/>reject, requeue yok"| DLX{{"circuif.dlx<br/>fanout"}}
  DLX --> DLQ[["circuif.dead_letter<br/>inceleme, elle yeniden oynatma"]]
```

### 6.1 Transactional outbox ve relay

- Bir kullanım senaryosu durum değişikliğini ve ürettiği olayları
  `outbox_events` tablosuna **aynı işlemde** yazar (`record_event()`; flush
  veya commit etmez). Olay ancak ve ancak değişiklik commit edildiyse vardır;
  veritabanı ile kuyruk arasında çift yazma tutarsızlığı oluşmaz.
- Olay satırı: `id` (olay kimliği, UUIDv7), `aggregate_type` + `aggregate_id`,
  `event_type`, `event_version`, `payload`, `headers` (`correlation_id`,
  `causation_id`), `occurred_at`, `available_at`, `attempts`, `last_error`,
  `status` (`pending`, `published`, `dead`). Olay `payload`'ı kişisel veri
  (e-posta, ad, ham konum) değil yalnızca kimlikler taşır; katalog bu adlarda
  alan taşıyan olay sınıfını import anında reddeder
  ([api.md](api.md#15-alan-olayları-kataloğu)). `correlation_id` varsayılan
  olarak isteğin `X-Request-ID` değeridir; bir tüketicinin ürettiği olay gelen
  olayın `correlation_id` değerini ve kimliğini (`causation_id`) taşır.
- Relay (`relay_once()`, görev `circuif.outbox.relay`) `status = 'pending' AND
  available_at <= now()` satırlarını `ix_outbox_events_pending` kısmi
  indeksiyle, `ORDER BY available_at, id` sırasıyla ve `FOR UPDATE SKIP
  LOCKED` ile `relay_batch_size` (100) satırlık partiler halinde alır; bir
  çalışma en fazla 20 parti işler. Her satır için aboneliklerindeki her
  tüketiciye bir Celery görevi gönderilir (`SUBSCRIPTIONS`); görev kimliği
  `uuid5(EVENT_NAMESPACE, "<event_id>:<consumer>")` olduğundan yeniden
  yayınlanan olay aynı görev kimliğini üretir. Satırlar aynı işlemde
  `published` olarak işaretlenir. Abonesi olmayan olay doğrudan yayınlanmış
  sayılır. `SKIP LOCKED` sayesinde birden çok relay yan yana çalışabilir.
- Satıra özgü bir hata (broker mesajı reddetti, payload serileştirilemedi)
  `attempts` değerini artırır, sabit ve maskelenmiş bir `last_error` yazar
  ([bölüm 8.6](#86-hata-ve-log-gizliliği)) ve satırı tam rastgele (full
  jitter) üstel geri çekilmeyle erteler: `retry_base_seconds · 2^(attempts −
  1)`, en fazla `retry_max_seconds` (2 sn, en fazla 300 sn). `max_attempts`
  (10) denemeden sonra satır `dead` olur: inceleme için saklanır, kuyruğu
  tıkamaz ve `python -m app.cli outbox-requeue --dead` ile yeniden `pending`
  yapılabilir.
- Broker'a hiç ulaşılamaması satırın suçu değildir: çalışma hemen durur,
  gönderilmemiş satırlar deneme sayıları değişmeden `pending` kalır ve sonraki
  çalışma yeniden dener. Yayın ve publisher confirm beklemesi 10 sn ile
  sınırlıdır; süresi dolan bir yayın (ör. kaynak alarmıyla bloke edilmiş
  bağlantı) da "broker erişilemez" sayılır, böylece gönderen iş parçacığı ve
  partinin satır kilitleri sonsuza dek beklemez.
- **Tetikler:** beat relay'i `outbox.relay_interval_seconds` (2 sn) aralıkla
  çalıştırır; bu güvenlik ağıdır. Olay yazan bir commit'ten sonra API
  `schedule_relay()` ile yanıt gönderildikten sonra hemen bir çalışma ister
  (FastAPI `BackgroundTasks`); olay döngüsü başına aynı anda en fazla bir
  tetik gönderilir, meşgulken gelen istekler atlanır. İşçiler (doğrulama hattı,
  reconcile) commit'ten sonra `request_relay_sync()` çağırır. Tetikler en iyi
  çabadır: hatalar uyarı olarak loglanır, istemciye ulaşmaz; tetik yayını 5 sn
  ile sınırlıdır. `outbox.kick_on_commit = false` tetikleri kapatır.
- **Ayrılmış kuyruk:** bütün relay istekleri `outbox_relay` kuyruğuna gider.
  Bir relay çalışması vadesi gelmiş bütün satırları yayınladığı için kuyruk en
  fazla bir bekleyen mesaj tutar (`x-max-length = 1`, `x-overflow =
  drop-head`); mesajların süresi dolmaz ve kuyruğun DLX'i yoktur. Relay görevi
  hiçbir zaman hata vermez (hatalar loglanır, sonraki tik yeniden dener), bu
  yüzden relay sorunları `circuif.dead_letter` kuyruğunu doldurmaz. Her işçi
  bu kuyruğu `-Q` listesinden bağımsız tüketir (`DeclareOutboxRelayQueue`
  bootstep'i); `outbox_relay` olmayan bir `-Q` listesiyle başlatılan işçiler de
  olayları yayınlar. Kuyruk önceki bir sürümden farklı argümanlarla kalmışsa
  silinip yeniden tanımlanır (tek mesajı değersizdir). Gerekçe:
  [ADR-14](#adr-14-outbox-relay-celery-abonelik-görevleri-tetik-ve-ayrılmış-kuyruk).
- **Temizlik:** `circuif.outbox.cleanup` her gün 03:17 UTC'de
  `published_retention_days` (7) günden eski yayınlanmış satırları ve
  `processed_retention_days` (30) günden eski `processed_events` işaretlerini
  1000'lik partilerle (her biri kendi kısa işleminde) siler. `dead` satırlar
  silinmez.

### 6.2 En az bir kez teslim

Relay yayından sonra, satırı işaretlemeden çökebilir; işçi yan etkiyi
yazdıktan sonra, mesajı onaylamadan çökebilir. Bu yüzden teslim **en az bir
kez** (at-least-once) yapılır ve her tüketici idempotent olmak zorundadır.
Yapılandırılmış Celery ayarları (`app/workers/celery_app.py`,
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
  iki kez çalışabilir. Bu yüzden doğrulama görevinin `on_failure` kancası
  yalnızca bir log satırı yazar (gözlem kimliği ve hata sınıfı); veritabanına,
  Redis'e veya depolamaya dokunmaz. Kurtarma reconcile görevinin işidir.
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

- Tüketici görevi `kwargs={"envelope": {...}}` alır ve zarfı
  `parse_envelope()` ile olay kataloğuna göre ayrıştırır. Bilinmeyen tür veya
  sürüm ya da şemaya uymayan payload kalıcı hatadır (`PermanentEventError`):
  görev mesajı requeue etmeden reddeder ve mesaj dead-letter olur.
- Tüketici, olayı işlediğini `claim_event()` ile kaydeder:
  `processed_events (consumer, event_id)` satırı `INSERT ... ON CONFLICT DO
  NOTHING` ile eklenir; satır eklenmediyse olay daha önce işlenmiştir ve
  atlanır. Bu ekleme yan etkiyle **aynı işlemde** yapılır: ya ikisi birden
  kalıcı olur ya hiçbiri. `consumer` değeri aboneliğin adıdır (ör.
  `verification`, `agenda`, `feed`) ve olaylar işlendikten sonra
  değiştirilemez. Yan etkisi veritabanı dışında olan akış tüketicisi bunun
  tek istisnasıdır: Redis yazımlarından sonra sahiplenir
  ([bölüm 6.7](#67-faz-3-tüketicileri-sıra-toleransı-ve-sahiplenme)).
- Doğal idempotency anahtarları ikinci bir koruma katmanıdır:
  `journal_entries.observation_id` benzersiz, `notifications (user_id, dedupe_key)`
  benzersiz, `user_badges (user_id, badge_id, context_key)` benzersiz,
  `contest_entries (contest_id, observation_id)` benzersiz,
  `heatmap_contributions.observation_id` birincil anahtar, gözlemin akış
  paylaşımı tek (`uq_posts_observation_share`).
- Sayılar artırılmaz, kaynaktan yeniden hesaplanır: ısı haritası hücreleri
  katkı defterinden, yarışma puanları katılımcının bütün girdilerinden. Bu
  yüzden tekrar teslim ve eşzamanlılık sayıyı bozamaz.
- Farklı işlemlerin olayları arasında genel bir sıra garantisi yoktur;
  tüketiciler olaydaki kimliklerle kaydın güncel durumunu okur.
- `processed_events.processed_at` indeksi, eski işaretlerin periyodik
  temizliği içindir.

### 6.4 Yeniden deneme, geri çekilme ve DLX

- Geçici hatalar (model, dış referans, veritabanı, depolama, Redis, ağ)
  görev düzeyinde geri çekilmeli yeniden denenir: işleyici `RetryRequested`
  yükseltir, görev gövdesi bunu aynı zarfla `self.retry(countdown=...)`
  çağrısına çevirir (`max_retries = verification.max_attempts`). Gözlem bu
  sırada kayıtlı kalır; deneme sayısı `observations.verification_attempts`,
  son hata (sabit metin) `last_verification_error` sütunundadır. Deneme
  bütçesi tükenen gözlem uzman incelemesine gider
  ([bölüm 5.4](#54-karar-kuralları)).
- İşleyicinin yükselttiği `PermanentTaskError` (ör. bozuk zarf)
  `Reject(requeue=False)` olur; mesaj doğrudan dead-letter olur.
- Kalıcı hatalar mesajı reddeder: görev kuyrukları `x-dead-letter-exchange`
  ile `circuif.dlx` (fanout) exchange'ine bağlıdır, mesaj `circuif.dead_letter`
  kuyruğunda inceleme ve elle yeniden oynatma için bekler. Bu kuyruk bir görev
  kuyruğu değildir, işçiler onu tüketmez (bir consumer bootstep'i tarafından
  tanımlanır).
- `circuif.dead_letter` kuyruğunun henüz uzunluk sınırı ve derinlik izlemesi
  yoktur. Heartbeat, relay ve reconcile görevleri bu kuyruğa düşmediği için
  büyümenin tek kaynağı gerçek görev hatalarıdır. Mevcut kuyruğa sonradan argüman eklemek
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
- Her işçi `-Q`/`-X` seçimlerinden bağımsız olarak heartbeat kuyruğunu
  (`ConsumeHeartbeatQueue` bootstep'i) ve outbox relay kuyruğu `outbox_relay`'i
  (`DeclareOutboxRelayQueue` bootstep'i) tüketir. Heartbeat görevini işleyen
  işçi Redis'teki `<önek>:workers:heartbeat` hash'ine
  `{hostname: ISO-8601 UTC zamanı}` yazar.
- Aralığı değiştirmek: RabbitMQ kuyruk argümanlarını değiştirmeye izin vermez.
  İşçi açılışta kuyruğu mevcut argümanlarla tanımlar; TTL farklıysa kuyruğu
  silip yeniden tanımlar (`heartbeat_queue_replaced` uyarısı). İşçiler ve beat
  birlikte yeniden başlatılmalıdır: kademeli geçişte eski aralıktaki işçiler
  `PRECONDITION_FAILED` ile çıkar (onaylanmamış görevleri yeniden teslim
  edilir) ve beat, işçilerle aynı aralıkla çalışana kadar heartbeat
  yayımlayamaz. Broker o anda erişilemiyorsa işçi `heartbeat_queue_not_checked`
  uyarısını loglar ve çalışmaya devam eder.

### 6.6 Celery işçilerinin asenkron çalışma zamanı

Alan mantığı `async`'tir (SQLAlchemy asyncio, redis.asyncio, aioboto3); Celery
görev gövdeleri senkrondur. `app/workers/runtime.py` ikisini bağlar:

- Her işçi sürecinin tek bir olay döngüsü vardır. Döngü ve onda başlatılan
  kaynaklar (süreç başına 2 + 2 bağlantılık küçük bir veritabanı havuzu,
  Redis ve S3 istemcileri) ilk kullanımda veya prefork alt süreci açılırken
  (`worker_process_init`) kurulur ve sürecin bütün görevlerince yeniden
  kullanılır; süreç kapanırken kapatılır.
- `async_task(name)` bir `async def` işleyiciyi Celery görevine çevirir; gövde
  `run_async(handler(**kwargs))`'tır. İşleyici Celery'den bağımsız kalır
  (testler `await handler(envelope=...)` ile çağırır) ve `RetryRequested` veya
  `PermanentTaskError` yükseltir.
- Yalnızca `prefork` (varsayılan) ve `solo` havuzları desteklenir; görevleri
  aynı süreçte başka iş parçacığında veya greenlet'te çalıştıran `threads`,
  `gevent` ve `eventlet` havuzlarında `run_async` çalışmayı reddeder ve işçi
  açılışta hata loglar.
- Süre sınırı: eşyordam, görevin yumuşak sınırı eksi 5 sn'lik bir
  `asyncio.timeout` altında çalışır; böylece `async with` blokları ve
  `finally` kısımları döngü içinde çalışır (işlemler geri alınır, bağlantılar
  havuza döner). Buna rağmen döngüden bir istisna kaçarsa (Celery'nin kendi
  yumuşak sınır sinyali) bekleyen görevler iptal edilip boşaltılır; bu da
  başarısız olursa kaynaklar bırakılır ve döngüyle birlikte yeniden kurulur.
- Fork güvenliği: çalışma zamanı onu kuran süreç kimliğini kaydeder. Başka bir
  süreçte (ebeveynin çalışma zamanını miras alan prefork alt süreci) miras
  alınan kaynaklar kapatılmadan bırakılır (`reset_after_fork`), çünkü soketleri
  ebeveynle paylaşılır. Değiştirilen bağlantı havuzu referans olarak tutulur
  (`Database._abandoned_pools`): alt süreçteki çöp toplama asyncpg
  bağlantılarını sonlandırıp ebeveynin soketlerini paylaşılan epoll
  örneğinden çıkaramaz.

### 6.7 Faz 3 tüketicileri: sıra toleransı ve sahiplenme

Doğrulanan gözleme altı tüketici tepki verir. Hepsi `app/modules/<modül>/consumers.py`
içindedir; Celery görevleri `app/workers/` altında ince sarmalayıcılardır:

| Tüketici | Görev | Kuyruk | Olaylar | Yan etki |
| --- | --- | --- | --- | --- |
| `agenda` | `circuif.default.agenda` | `default` | `observation.verified`, `observation.deleted`, `observation.verification_revoked` | `journal_entries`, ilk gözlemin yeniden seçimi |
| `notifications` | `circuif.default.notifications` | `default` | `observation.verified`, `observation.rejected`, `observation.review_requested`, `observation.verification_revoked`, `badge.awarded`, `contest.finalized` | `notifications` |
| `map` | `circuif.default.map` | `default` | `observation.verified`, `observation.deleted`, `observation.verification_revoked` | `heatmap_contributions`, `heatmap_cells` |
| `contests` | `circuif.default.contests` | `default` | `observation.verified`, `observation.deleted`, `observation.verification_revoked` | `contest_entries`, `contest_participants` |
| `badges` | `circuif.badges.award` | `badges` | `observation.verified`, `contest.finalized` | `user_badges`, `badge.awarded` olayları |
| `feed` | `circuif.fanout.feed` | `fanout` | `observation.verified`, `observation.deleted`, `observation.verification_revoked` | `posts` (gözlem paylaşımı), Redis `feed:*` anahtarları |

Ortak kurallar:

- **Erken çıkış ve sahiplenme.** Her teslim önce olayın sahiplenilip
  sahiplenilmediğine bakar (`is_event_claimed`) ve sahiplenilmişse hemen
  döner. Veritabanı tüketicileri (`agenda`, `notifications`, `map`,
  `contests`, `badges`) olayı yan etkileriyle **aynı işlemde** sahiplenir;
  `map` ve `badges` sahiplenmeyi işlemin ilk deyimi yapar, böylece eşzamanlı
  bir kopya teslim ilk teslimi bekler, sonra olayı sahiplenilmiş bulur ve
  hiçbir şey yapmaz.
- **Sıra toleransı.** Tüketiciler olaydaki alanlara değil gözlemin güncel
  durumuna güvenir: `observation.verified` işlenirken gözlem
  `observations.service.lock_projection_facts` ile `FOR SHARE` okunur.
  Gözlem yoksa, silinmişse veya artık doğrulanmış değilse olay sahiplenilir ve
  başka bir şey yapılmaz. Silme ve geri alma satırı `FOR UPDATE` kilitlediği
  için ya bu işlemden önce commit edilir (ve görülür: hiçbir şey eklenmez) ya
  da sonra (ve kendi olayı eklenenleri kaldırır). Kaldırma olayları
  `was_verified` değerine bakmaz; kaldırılacak bir şey yoksa (silme
  doğrulamadan önce işlendi) bu bir hata değildir. Böylece olaylar hangi
  sırada gelirse gelsin sonuç aynıdır.
- **En son sahiplenme (akış).** `feed` tüketicisinin yan etkileri Redis'te
  olduğu için veritabanı işlemine katılamaz. Sıra: A işleminde gözlem
  `FOR SHARE` okunur, paylaşım gönderisi oluşturulur ve sahiplenmeden commit
  edilir; ardından idempotent Redis yazımları yapılır (hash, zaman çizelgeleri,
  fan-out; mezar taşı yazılmış bir gönderiye hiçbir yazım işlemez); gönderi
  yeniden okunur ve bu arada silinmişse kaldırma çalıştırılır; en son B
  işleminde olay sahiplenilir. Redis yazımları ile sahiplenme arasında bir
  çökme yalnızca idempotent işin tekrarına yol açar.
- **Toplu olaylar.** `notifications` tüketicisi `contest.finalized` olayını
  katılımcı partileriyle, her parti kendi işleminde işler ve olayı son
  partiyle sahiplenir; tekrarlanan partiler dedupe anahtarı sayesinde ikinci
  satır üretmez.
- **Hatalar.** Geçici altyapı hataları (`app.events.consumer.is_transient`:
  veritabanı, Redis ve depolama bağlantı hataları ve zaman aşımları, S3 5xx
  ve yavaşlatma yanıtları) `retry_request` ile `RetryRequested`'a çevrilir:
  görev aynı zarfla `outbox.retry_base_seconds` sonra, en fazla
  `outbox.max_attempts` kez yeniden denenir. Bozuk zarf veya tüketicinin
  işlemediği bir olay türü `PermanentEventError`'dır ve dead-letter olur.
- **Commit sonrası tetik.** Olay yazan tüketiciler (`badges`) ve yarışma
  yaşam döngüsü commit'ten sonra relay'i hemen tetikler; böylece
  `badge.awarded` ve `contest.finalized` bildirimleri beat tikini beklemez.

Gerekçe: [ADR-20](#adr-20-faz-3-tüketicileri-sıra-toleransı-ve-sahiplenme-sırası).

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
  GRID -->|"res 4, 5, 6 üst hücreleri"| LEDGER[("heatmap_contributions<br/>katkı defteri")]
  LEDGER -->|"grup kilidiyle yeniden hesap"| HEAT[("heatmap_cells<br/>res 4, 5, 6")]
  RAW -.->|"yalnızca undefer() ile"| SRV["Doğrulama işçisi ve uzman kararı<br/>bölge uyumu, yeniden genelleştirme"]
  SRV -->|"bölge uyumu sonucu ve uzaklık"| PANEL["Uzman paneli<br/>res 6 bölge veya herkese açık gösterim"]
  GRID -->|"res 6 üst hücre"| PANEL
  GRID -->|"res 6 veya kaba hücre poligonu, gizli konumda yok"| EXTREF["Dış referans<br/>GBIF"]
  PUB --> GUARD["SensitiveLocationGuard<br/>hassas tür nokta değil"]
  GUARD --> CLIENT["İstemci: harita, akış, ajanda, yarışma"]
  HEAT -->|"en fazla res 6"| CLIENT
  NEAR["İstemcinin hesapladığı near hücresi<br/>res 5-7, saklanmaz"] --> GUARD
  PHOTO["Orijinal fotoğraf<br/>EXIF GPS içerebilir"] --> UPL[("originals: uploads/<br/>istemci yazar, hiç sunulmaz")]
  UPL -->|"terfi, ETag'e bağlı kopya"| ING[("originals: ingested/<br/>sunucu kopyası, özel")]
  ING --> DERIV["Türev üretimi<br/>EXIF temizlenir"]
  DERIV -->|"doğrulanmış herkese açık içerik"| PUBB[("public: derived/<br/>CDN kaynağı")]
  DERIV -->|"doğrulanmamış gözlem, mesaj, takipçilere özel, gizli"| PRIV[("originals: derived/<br/>kısa ömürlü presigned GET")]
  DERIV -->|"EXIF'siz görüntü"| PANEL
  PUBB --> CLIENT
  PRIV --> CLIENT
```

### 7.1 Veri modeli

| Öğe | Rol |
| --- | --- |
| `observations.raw_location` | Ham GPS noktası. Hassas sütun: yalnızca sunucu tarafında (doğrulama işçisinin kural bağlamı ve yeniden genelleştirme, uzman kararının yeniden genelleştirmesi) açıkça `undefer()` edilerek okunur; hiçbir yanıta serileştirilmez, gözlemin sahibine ve uzman paneline de gönderilmez ([bölüm 7.5](#75-uzman-paneli-ve-hassas-türler)) |
| `observations.altitude_m` | Ham GPS yüksekliği. Hassas sütun: herkese açık bir yükselti modeliyle birleştirildiğinde genelleştirilmiş hücreyi bir eş yükselti şeridine daraltır |
| `observations.public_altitude_m` | Başkalarının görebileceği yükseklik; yalnızca `exact` konumda dolu olabilir (CHECK) |
| `media_assets.exif` | Ham EXIF (GPS içerebilir); hassas sütun |
| `observations.requested_location_visibility` | Kullanıcının seçimi: `exact`, `generalized` veya `hidden` |
| `observations.location_visibility` | Uygulanan görünürlük. İstenenden hiçbir zaman daha az gizli olamaz (CHECK, sıra `exact < generalized < hidden`); platform istenenden fazlasını gizleyebilir ve seçim ayrı saklandığı için sonradan kullanıcının seçimine geri dönülebilir |
| `observations.is_location_sensitive` | Gözlemin atandığı türün hassasiyetinin anlık görüntüsü. Gönderimde önerilen türden (öneri yoksa `true`) yazılır; kesin kararda yalnızca `verified` türün değerini alır, ret ve uzman incelemesi `true` yazar (fail-closed). CHECK: hassas gözlem `exact` olamaz ve en fazla çözünürlük 6 kullanır |
| `observations.public_location` | Herkese açık nokta: kesin nokta, H3 hücre merkezi ya da (gizliyse) NULL. CHECK kısıtı `hidden` ile NULL'u birbirine bağlar |
| `observations.generalized_grid_id`, `grid_resolution` | H3 hücresi (int64) ve çözünürlüğü; bir CHECK ikisinin uyumunu korur. Konum gizli olsa bile doldurulur, böylece toplama ve bölgesel sorgular ham noktaya hiç ihtiyaç duymaz. Bu yüzden `hidden` konumlarda ne bu değer ne de ondan türetilen bir hücre herkese açık bir yanıta yazılır (serileştirici kuralı `public_location()`); tek istisna uzman panelinin res 6 bölgesidir ([bölüm 7.5](#75-uzman-paneli-ve-hassas-türler)) |
| `user_settings.location_precision` | Kullanıcının yeni gözlemleri için varsayılan görünürlüğü |
| `species_encyclopedia.is_location_sensitive` | Hesaplanan sütun: endemik, koruma altında veya IUCN VU/EN/CR. Hassasiyet kuralının tek doğruluk kaynağı |
| `heatmap_contributions` | Isı haritasını besleyen her gözlem için saklanan hücrenin çözünürlük 4, 5 ve 6 ataları (`cell_r4`, `cell_r5`, `cell_r6`), ay ve hassasiyet anlık görüntüsü; ham koordinat içermez. Yalnızca konumu gizli olmayan, içerik görünürlüğü `public` gözlemler yazılır. Her hücre sütunu CHECK ile kendi çözünürlüğüne bağlıdır |
| `heatmap_cells` | Yalnızca H3 hücresi başına sayılar; ham koordinat içermez. Katkı defterinden yeniden hesaplanır; `is_sensitive` katkıların anlık görüntüsünden gelir; hassas satırlar en fazla çözünürlük 6'dadır (CHECK) |
| `journal_entries.visibility` | Kaydın doğrulandığı andaki içerik görünürlüğü; başka kullanıcıların ajanda görünümü buna göre süzülür (ayrıca gözlemin güncel görünürlüğü denetlenir) |
| Redis `feed:post:{id}` | Gönderinin herkese açık konumu (kesin nokta veya hücre merkezi; gizli konumda yok); ham koordinat, yükseklik, EXIF ve nesne anahtarı yok ([bölüm 5.9](#59-akış-feedscorer-ve-hibrit-fan-out)) |
| `moderation_reports.reason = sensitive_location` | Hassas konumu ifşa eden içerik için şikâyet nedeni |

### 7.2 Yapısal korumalar

- `sensitive_column()` sütunu **deferred + raiseload** olarak eşler: nesne
  varsayılan biçimde yüklendiğinde değer gelmez ve erişim denemesi
  `InvalidRequestError` yükseltir. Ham konumu okumak için sorguda açıkça
  `undefer(Observation.raw_location)` yazmak gerekir; böylece örtük yükleme
  yoluyla yanlışlıkla serileştirme engellenir. Açık sorgular
  (`select(Observation.raw_location)`, tablo üzerinde Core `select`,
  `ST_AsGeoJSON(raw_location)` gibi projeksiyonlar, `undefer()` edilmiş bir
  nesne) bu korumanın dışındadır; bu nedenle şema düzeyinde ikinci bir koruma
  vardır (aşağıda).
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

Faz 2'de eklenen korumalar:

- **Şema düzeyinde koruma:** bütün yanıt modelleri `PublicSchema`'dan türer.
  Sınıf oluşturulurken hassas sütun adını (`raw_location`, `altitude_m`,
  `exif`) alan adı, takma adı veya hesaplanan alan olarak taşıyan ya da
  geometri türü (GeoAlchemy2, shapely) içeren bir model `TypeError` verir; iç
  içe düz modeller de denetlenir. İstek gövdeleri ayrı modellerdir
  (`RequestSchema`) ve yanıt olarak kullanılmaz. Bir test `app.openapi()`
  bileşenlerinin tamamında hassas alan bulunmadığını doğrular (FOG-6).
- **Serileştirici kuralı:** gözlem konumu tek fonksiyonla
  (`observations.service.public_location()`) ve yalnızca herkese açık
  sütunlardan üretilir; `location_visibility = 'hidden'` iken ne koordinat ne
  de `generalized_grid_id` veya ondan türetilen bir hücre yazılır. Ham nokta ve
  yükseklik gözlemin sahibine de döndürülmez.
- **Olay payload'ları:** olay kataloğu konum ve kişisel veri adlı alanları
  (`latitude`, `location`, `generalized_grid_id`, `email`, `note` ve
  benzerleri) taşıyan olay sınıfını import anında reddeder.
- **Doğrulama hattı:** ham nokta yalnızca kural bağlamı ve yeniden
  genelleştirme için okunur; bağlamın `repr()` çıktısında, `verification_logs`
  ayrıntılarında, olaylarda, hata metinlerinde ve görev sonuçlarında yer
  almaz. Bölge uyumu uzaklığı tam kilometre olarak loglanır. Dış kaynağa
  yalnızca res 6 (veya kaba) hücre poligonu gider; konum `hidden` ise dış
  kaynak hiç çağrılmaz.
- **Uzman paneli:** denetim izi ayrıntılarından konum taşıyabilecek
  anahtarlar her derinlikte atılır, orijinal yükleme anahtarı içeren metinler
  boşaltılır ([bölüm 7.5](#75-uzman-paneli-ve-hassas-türler)).
- **Depolama:** `get_object_bytes()` istemcinin yazabildiği `uploads/`
  anahtarlarını okumayı, `copy_object()` `derived/` dışındaki anahtarları
  kopyalamayı reddeder; EXIF taşıyabilen bir orijinal public bucket'a
  kopyalanamaz.

### 7.3 H3 çözünürlükleri

| Kullanım | Ayar (`CIRCUIF_GEO__...`) | H3 çözünürlüğü | Ortalama hücre alanı | Ortalama kenar |
| --- | --- | --- | --- | --- |
| Hassas tür | `sensitive_h3_resolution` | 6 (en fazla 6) | ≈ 36,1 km² | ≈ 3,7 km |
| Kullanıcının genelleştirdiği konum | `generalized_h3_resolution` | 7 | ≈ 5,2 km² | ≈ 1,4 km |
| Isı haritası | `heatmap_h3_resolutions` | 4, 5, 6 ({4, 5, 6} alt kümesi, 5 zorunlu) | ≈ 1770 / 253 / 36,1 km² | ≈ 26 / 9,9 / 3,7 km |
| İstemcinin `near` hücresi | — (istemci seçer) | 5, 6 veya 7 | ≈ 253 / 36,1 / 5,2 km² | ≈ 9,9 / 3,7 / 1,4 km |

Yapılandırma doğrulaması dört değişmezi korur: hassas çözünürlük
`MAX_SENSITIVE_H3_RESOLUTION` (6) değerinden ince olamaz; hassas çözünürlük
kullanıcı genelleştirmesinden ince olamaz; ısı haritası çözünürlükleri hassas
çözünürlükten ince olamaz; ısı haritası çözünürlükleri {4, 5, 6} kümesinin
5'i içeren boş olmayan bir alt kümesidir (katkı defteri tam bu sütunları
saklar, "burada keşfedilebilir" çözünürlük 5'i okur). Böylece ısı haritası, genelleştirilmiş noktanın
gizlediği ayrıntıyı hiçbir yakınlaştırma düzeyinde açığa çıkaramaz ve ısı
haritası hücreleri `generalized_grid_id` değerinin üst hücreleri olarak ham
noktaya dönmeden hesaplanabilir. Aynı sınır veritabanında CHECK kısıtlarıyla
da korunur; yapılandırma değişikliği hassas türler için daha ince hücre
yayımlatamaz.

### 7.4 Genelleştirme kuralı

Genelleştirme `observations` modülünde tek bir bileşende uygulanır
(`app/modules/observations/geo.py`; saf fonksiyonlar, G/Ç yok). Gözlem
oluşturan API servisi, kesin kararda hassasiyeti yeniden değerlendiren
doğrulama işçisi (`pipeline.regeneralize`) ve uzman kararı aynı fonksiyonları
çağırır; mobil uygulama ve uzman paneli sonuca API üzerinden erişir (FOG-9).
Kopya tespiti (pHash/dHash ve gömme benzerliği) aynı şekilde `media`
modülünde tek bileşendir (`app/modules/media/dedup.py`); doğrulama işçisi
`find_duplicates()`, uzman inceleme uç noktası `find_similar()` ile kullanır.
İşçi içinde ikinci bir kopya yazılmaz. Paylaşılan sabitler
(`MAX_SENSITIVE_H3_RESOLUTION`, `SRID_WGS84`) `app/core/geo.py` içindedir.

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
5. Tür kesin kararda belli olduğu için hassasiyet o anda yeniden
   değerlendirilir: otomatik doğrulamada ve uzman onayında türün hassasiyeti
   yazılır; ret ve uzman incelemesi gözlemi hassas bırakır (fail-closed).
   Konum ardından ham noktadan ve saklanan kullanıcı seçiminden yeniden
   genelleştirilir; hassasiyet kalkarsa uygulanan görünürlük kullanıcının
   seçimine döner. Gözlem herkese açık yüzeylere doğrulandıktan sonra çıkar.
   Bir türün hassasiyeti sonradan değişirse (ör. IUCN durumu güncellenir)
   `species` modülünün bir alan olayı yayınlaması ve bir işçinin etkilenen
   gözlemleri, katkı defterini ve ısı haritası satırlarını yeniden
   genelleştirmesi tasarlanmıştır; modüller arası veritabanı tetikleyicisi
   kullanılmaz. Bu görev Faz 4'tedir: ansiklopediye yazan bir uç nokta henüz
   yoktur. Faz 3'te harita koruyucusu türün **güncel** hassasiyetini de
   denetler: sonradan hassaslaşan bir türün gözlemleri nokta katmanlarından
   hemen kalkar.
6. CHECK kısıtları bu kuralı ihlal eden satırı veritabanında reddeder; bir
   servis hatası bile hassas bir gözlemi kesin konumla saklayamaz.

Uygulama ayrıntıları: `effective_visibility()` metin girdisini önce
`LocationVisibility` değerine çevirir (fail-closed; `"exact"` metni de hassas
bir gözlemi kesin konuma çeviremez); `point_wkb()` noktayı SRID'li genişletilmiş
WKB (EWKB) olarak bağlar, böylece saklanan nokta hassasiyet kaybetmez; H3
hücresi işaretli 64 bit tamsayı olarak saklanır ve yanıtlarda standart küçük
harfli onaltılık metin olarak yazılır; koordinat doğrulama hataları değerleri
hiçbir zaman alıntılamaz.

### 7.5 Uzman paneli ve hassas türler

Kullanıcı kararı gereği uzman paneli hassas türlerin ham GPS konumunu görmez.
Uzman inceleme uç noktaları (`app/modules/observations/review_service.py`)
konumu tek bir kuralla gösterir (`expert_location()`):

- Gözlem **hassassa**, **türü henüz yoksa** (her `expert_review` gözleminde
  `species_id` boştur) ya da konumu **`hidden`** ise uzman yalnızca
  çözünürlük 6'daki H3 hücresini (saklanan hücre daha inceyse üst hücresi) ve
  merkezini görür (`location.region`).
- Aksi halde uzman tam olarak herkese açık gösterimi görür
  (`location.public`, [api.md](api.md#55-observationout)).

Pratikte `expert_review` kuyruğundaki her gözlem bölge olarak gösterilir.
`hidden` konum için bu bilinçli bir istisnadır: konum herkese açık
yanıtlarda hiç görünmez, uzman ise kararı verebilmek için kaba bölgeyi görür.
Bu bölgenin göründüğü tek yer inceleme uç noktalarıdır; dış kaynağa (GBIF)
gizli bir gözlemin hiçbir bölgesi gönderilmez
([ADR-16](#adr-16-uzman-inceleme-kapsamı-ve-konum-görünümü)).

Karar ekranında ayrıca şunlar vardır:

- bölge uyumu kuralının sonucu ve gözlemin türün yayılış alanına
  (`habitat_polygon`) uzaklığı (tam kilometre). Doğrulama işçisi bunu ham
  noktayla sunucu tarafında hesaplar ve `verification_logs` satırına yazar;
  `details` alanına ham koordinat yazılmaz;
- EXIF'i temizlenmiş `display_1280` türevi (özelken kısa ömürlü presigned
  URL). EXIF'inde GPS bulunabilecek orijinal dosya (`ingested/`) ve
  `media_assets.exif` uzmana açılmaz;
- en benzer üç görsel (amaç, benzerlik, Hamming uzaklıkları, varsa gözlemin
  kimliği ve durumu; başkasının özel gözleminin küçük resmi gösterilmez);
- temizlenmiş denetim izi: konum taşıyabilecek anahtarlar (`latitude`,
  `lng`, `cell`, `h3`, `geometry`, `wkt`, hassas sütun adları ve benzerleri)
  her derinlikte atılır, orijinal yükleme anahtarı içeren metinler `null`
  olur. Gözlemcinin kimliği ve notu gösterilmez.

`raw_location` ve `altitude_m` yalnızca doğrulama işçisinin sunucu tarafı
hesaplarında ve karar işleminin yeniden genelleştirmesinde okunur. Kural
testlerle korunur: inceleme yanıtları `tests/privacy.py` ile ham koordinata
karşı denetlenir.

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
varsayılanı) çözücüsü `pillow-heif` bağımlılığıdır; görüntü işleme çözmeden
önce `register_decoders()` (`pillow_heif.register_heif_opener()`) çağırır.
Görüntü yalnızca içerik türünün belirttiği biçimde çözülür; piksel sayısı
`CIRCUIF_MEDIA__MAX_IMAGE_PIXELS` (50 milyon) üstündeyse piksel verisi
açılmadan reddedilir. Çözücü `image/heif` biçimini de tanır, ancak yükleme
izin listesinde yalnızca `image/heic` vardır.

**Türevlerin yeri** (`derivative_bucket(purpose, visibility)`):

| Amaç (`MediaPurpose`) | Türevlerin bucket'ı |
| --- | --- |
| `message` | Her zaman özel (`originals`, `derived/`); görünürlük ne olursa olsun |
| `observation`, `post` | İçerik `public` ise `public`; `followers` ve `private` ise özel |
| `avatar`, `species_reference`, `badge_icon`, `contest_cover`, `event_gallery` | `public` |
| Bilinmeyen amaç | Hata: yeni bir amaç sessizce herkese açık olamaz |

- Türevler EXIF'siz WebP'dir: `thumb_256` ve `display_1280` (en uzun kenar
  `CIRCUIF_MEDIA__THUMBNAIL_PX` / `CIRCUIF_MEDIA__DISPLAY_PX`, büyütülmez).
- **Gözlem fotoğrafları doğrulanana kadar özeldir:** doğrulama işçisi
  türevleri `private` görünürlükle üretir; gözlem `verified` ve `public`
  olunca türevler public bucket'a taşınır, ret, silme veya görünürlüğün
  kısılmasında özele döner (`sync_media_visibility`).
- Türev anahtarı
  `derived/<purpose>/<yyyy>/<mm>/<owner_id|system>/<media_id>/<variant>.<ext>`
  iki bucket'ta da aynıdır. Görünürlük değişikliği (`set_visibility`) yanlış
  bucket'taki türevleri aynı anahtarla kopyalar, `variants` sütununu eşzamanlı
  değişikliğe karşı korumalı olarak günceller ve commit eder, ardından diğer
  bucket'taki kopyaları siler (önceki yarım kalmış bir taşımanın artıklarını da).
  İşlem idempotent ve yakınsaktır: tekrarlanan çağrı taşımayı tamamlar. Bir
  varlığın türevlerine yazan herkes (görünürlük değişikliği ve görüntü
  işleme) aynı PostgreSQL danışma kilidini tutar; zıt yöndeki taşımalar
  kopya ve silmelerini iç içe geçiremez. Kilit niyetleri sıralayamaz: içeriği
  herkese açık yapan çağıran sonra içeriği yeniden okur ve bu sırada özel
  olduysa yeniden özele taşır.
- Herkese açık türevler `Cache-Control: public, max-age=3600`, özel türevler
  `private, no-store` ile yazılır. Özele dönen bir fotoğraf tarayıcı ve CDN
  önbelleklerinde en fazla 1 saat görünebilir; bu pencere kabul edilemezse
  üretimde özele taşımada CDN yolu temizlenmelidir (Faz 5).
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

### 7.7 Harita, akış ve topluluk yüzeylerinde gizlilik

Faz 3 yüzeyleri (harita, akış, ajanda, yarışma, rozet, bildirim) ham konumu
hiçbir zaman okumaz: genelleştirmenin sakladığı hücreyi, herkese açık noktayı
ve `app/modules/observations/service.py` içindeki projeksiyon fonksiyonlarını kullanır (bir test hiçbir
projeksiyon fonksiyonunun ham sütunları okumadığını doğrular). Kurallar:

- **Endemik gizlilik koruyucusu** (`SensitiveLocationGuard`,
  `app/modules/map/privacy.py`): konumu hassas türler nokta, küme veya
  yakındaki son gözlem kartı olarak hiç görünmez; gözlemin hassasiyet anlık
  görüntüsüne ek olarak türün güncel hassasiyeti de denetlenir. Isı haritası
  hassas ve hassas olmayan türleri karıştırdığı için hiçbir koşulda
  `geo.sensitive_h3_resolution` ve `MAX_SENSITIVE_H3_RESOLUTION` (6) değerinden
  ince sunulmaz; çıktısı yalnızca hücre, hücre merkezi ve sayıdır. Hassas bir
  türün yayılış alanı "burada keşfedilebilir" puanında kullanılmaz
  (`in_habitat` `null`); tür yalnızca toplanmış çözünürlük 5 sayılarıyla
  görünür.
- **İstemcinin konumu:** istemci kendi konumunu hiçbir zaman koordinat olarak
  göndermez; çözünürlük 5–7 bir H3 hücresi (`near`) gönderir. Sunucu yalnızca
  hücre merkezini veya bir üst hücresini kullanır, değeri saklamaz ve
  loglamaz. Yakındaki son gözlem önbelleğinin anahtarı hücrenin anahtarlı bir
  özetidir; anonim keşfet sıralaması `near` hücresinin çözünürlük 4 atasıyla
  paylaşılır.
- **Akış anlık görüntüleri** yalnızca sırayı (0, 1, 2, ...) saklar, hiçbir
  zaman `FeedScorer` skorunu saklamaz: skor okuyucunun `geo_proximity`
  terimini içerir ve diğer terimler Redis ile PostgreSQL'den yeniden
  hesaplanabildiği için okuyucu kimliğinin yanında saklanan ham skorlar
  Redis'i okuyan birinin `near` hücresini üçgenlemesine izin verirdi.
- **Yalnızca herkese açık içerik sayılır:** ısı haritası, "burada
  keşfedilebilir", harita noktaları, yarışma girdileri ve rozet istatistikleri
  yalnızca içerik görünürlüğü `public` gözlemleri sayar; özel ve takipçilere
  özel gözlemler bu yüzeylerde iz bırakmaz (bir rozetin verilme zamanı bile
  gizli bir doğrulamayı ele vermez).
- **Yarışma bölgeleri** herkese açık konumla denetlenir ve en az bir
  çözünürlük 6 hücresi büyüklüğündedir (ayarın alt sınırı 36,2 km²):
  küçük bir bölgeye üyelik hassas bir gözlemin hücresini daraltamaz.
- **Fotoğraflar:** harita, yarışma kapakları ve etkinlik galerileri yalnızca
  public bucket URL'si verir, presigned URL vermez; özele dönen bir fotoğrafın
  burada URL'si yoktur. Akış ve ajanda takipçilere özel veya özel içerikte
  kısa ömürlü presigned URL kullanır.
- **Görünürlük kuralları:** başka bir kullanıcının ajandası ve rozetleri
  `social.service.can_view_profile` kuralına bağlıdır (hesap etkin, iki
  yönden birinde engelleme yok, profil `public` veya çağıran kabul edilmiş
  takipçi); görünmeyen kullanıcı 404 `user_not_found` olur. Ajandada
  sahibi dışındakiler için "ilk gözlem" görünen kayıtlar içinden seçilir.
  Liderlik tablolarından gizlenen kullanıcının adı tablolarda `null`
  gösterilir ve yarışmada kazandığı rozetler başkalarına listelenmez.
- **Payload ve bildirimler** koordinat, hücre, ad, başka kullanıcının kimliği
  veya serbest metin taşımaz; yarışma kazanan özeti ad değil kullanıcı kimliği
  saklar ve adlar okuma anında çağırana göre işlenir.
- **Testler:** her Faz 3 uç noktasının yanıtları ve Redis'in tamamı
  (`assert_no_raw_location_in_redis`) ham koordinata, GPS yüksekliğine ve
  EXIF işaretlerine karşı taranır.

## 8. Güvenlik

Güvenlik primitifleri (Faz 1) `app/core/security.py` ve `app/core/redis.py`
içindedir: Argon2id özetleme ve parola politikası, JWT kodlayıcı/çözücü, `jti`
denylist'i, refresh token üreteci ve özetleyicisi, RBAC eşlemesi ve hız
sınırlayıcı. Faz 2'de `auth` modülü bunların üzerine kimlik uç noktalarını
(`/api/v1/auth`: kayıt, giriş, yenileme, çıkış, tüm oturumlardan çıkış,
hesabım), FastAPI bağımlılıklarını (`CurrentPrincipal`, `OptionalPrincipal`,
`require_permission`), oturum yönetimini ve hesap yönetimi komutlarını
(`grant-role`, `grant-specialty`, `revoke-specialty`) ekledi. Uç noktaların
istek, yanıt ve hata kodları [api.md](api.md#2-kimlik-auth) dokümanındadır.

Access token'ı yalnızca bu bağımlılıklar çözer. `Authorization` başlığı elle
ayrıştırılır: başlık yoksa `CurrentPrincipal` 401 `authentication_required`
döner, `OptionalPrincipal` ise anonim (`None`) bir çağıran verir; başlık var
ama biçimi bozuk, `Bearer` değil, imzası veya talepleri geçersizse her ikisi
de 401 `invalid_token`, iptal edilmiş veya hesabı etkin olmayan bir token için
401 `token_revoked` döner. Geçersiz bir token hiçbir zaman sessizce anonim
isteğe dönüşmez. `require_permission(...)` rolün izni yoksa 403
`permission_denied` döner.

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
- İstemci adresi ASGI sunucusunun bildirdiği eş adresidir; uygulama
  `X-Forwarded-For` gibi başlıkları kendisi ayrıştırmaz. Ters vekil arkasında
  uvicorn'un `FORWARDED_ALLOW_IPS` ayarı vekili listelemelidir; aksi halde
  bütün istemciler vekilin adresini paylaşır ve istemci başına hız sınırları
  (giriş, kayıt, yenileme) bütün kullanıcılar için ortak olur.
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
  hangi e-postaların kayıtlı olduğunu ele vermez. Uygulama başına bir kez
  oluşturulan `AuthToolkit` sahte özeti baştan hesaplar, böylece ilk bilinmeyen
  adres girişi de tek bir Argon2 çalışması kadar sürer.
- Parola özetleme ve doğrulama hiçbir zaman veritabanı işlemi içinde
  çalışmaz: giriş adayı kısa bir okuma işleminde bulunur, Argon2 bir işçi iş
  parçacığında çalışır, ardından kullanıcı satırını kilitleyen kısa bir yazma
  işlemi parola özetinin değişmediğini yeniden denetler. Argon2 olay döngüsü
  başına en fazla 4 eşzamanlı çalışır (her biri 64 MiB); bir giriş patlaması
  belleği tüketmek veya bağlantı havuzunu tutmak yerine sıraya girer.
- E-posta adresleri NFKC normalize edilir, kırpılır ve DNS sorgusu olmadan
  sözdizimi denetlenir; sütun `CITEXT` olduğu için yerel kısmın büyük/küçük
  harfi benzersizlikte ve aramada önemsizdir.
- İhlal edilmiş parola veritabanlarına çevrim içi sorgu (ör. k-anonimlikli
  HIBP aralık sorgusu) yoktur. Dış bağımlılık ve servis kesintisinde davranış
  kararı gerektirdiği için Faz 2'de eklenmedi; üretim hazırlığıyla birlikte
  Faz 5'te değerlendirilir.

### 8.3 Oturum: access ve refresh token'ları

| Öğe | Tasarım |
| --- | --- |
| Access token | HMAC JWT (varsayılan HS256), 15 dk. Talepler: `sub`, `role`, `ver`, `jti`, `iat`, `nbf`, `exp`, `iss`, `aud`, `typ`. Doğrulamada algoritma sabitlenir (`alg: none` ve algoritma karışıklığı reddedilir), tüm talepler zorunludur, 10 sn saat kayması toleransı vardır; anahtar uzunluğu algoritmaya göre hem yapılandırma yüklenirken hem kodlayıcı kurulurken denetlenir (RFC 7518) |
| `token_version` | Token'da `ver` talebi olarak taşınır ve her doğrulanmış istekte `users.token_version` ile karşılaştırılır: değer artırılınca o kullanıcının tüm access token'ları geçersiz olur (tüm oturumlardan çıkış, rol ve hesap durumu değişikliği; parola değişikliği ve hesap silme Faz 4). Token'daki rol de güncel rolle aynı olmalıdır |
| Kimlik durumu önbelleği | Her doğrulanmış istek hesabın `{role, status, token_version}` değerini Redis'teki `auth:state:<user_id>` anahtarından okur; eksikse veritabanından `SET NX EX` ile doldurulur (`auth_state_cache_seconds`, varsayılan 60 sn, en fazla 900 sn). Bu üç değeri değiştiren her işlem commit'ten sonra anahtarı silmek yerine aynı süreli bir mezar taşı (`invalidated`) yazar: commit'ten önce eski değeri okumuş bir okuyucu onu artık önbelleğe yazamaz, mezar taşını gören okuyucular veritabanından okur ve önbelleğe yazmaz. Redis erişilemezse istek 500 ile başarısız olur; token denetlenmeden kabul edilmez. Hesap durumu `active` değilse token reddedilir |
| Denylist | Tek bir oturumu kapatmak için token'ın `jti` değeri Redis'e, token'ın süresi (+ tolerans) dolana kadar yazılır; her istekte veritabanı sorgusu gerekmez |
| Refresh token | Opak, 384 bit rastgele (64 karakter), 30 gün. Veritabanında yalnızca sunucu pepper'ı ile anahtarlanmış HMAC-SHA256 özeti (`refresh_tokens.token_hash`) saklanır; veritabanı sızıntısı kullanılabilir token vermez |
| Rotasyon ve yeniden kullanım tespiti | Katı rotasyon, ek süre penceresi yok ([ADR-13](#adr-13-katı-refresh-token-rotasyonu)): her yenileme sunulan token'ı `rotated` olarak iptal eder (`replaced_by_id`) ve aynı `family_id` içinde halefini, yeniden 30 günlük ömürle üretir; access token o anda okunan rol ve `token_version` değerini taşır. `rotated` olarak iptal edilmiş bir token'ın yeniden sunulması, süresi dolmuş olsa bile, çalıntı kabul edilir: ailenin bütün canlı token'ları `reuse_detected` ile iptal edilir, yalnızca kullanıcı ve aile kimliğiyle bir güvenlik uyarısı loglanır ve yanıt 401 `refresh_token_reused` olur. Etkin olmayan hesabın token'ı aileyi iptal ettirir (dondurulmuşsa `account_frozen`, diğerlerinde `admin`). Her giriş yeni bir aile başlatır |
| Çıkış | `logout` sunulan token'ı kilitler ve token çağırana aitse ailesini `logout` ile iptal eder (yanıt her durumda 204); çağrıdaki access token'ın `jti` değeri denylist'e yazılır. `logout-all` `token_version` değerini artırır, bütün canlı refresh token'ları iptal eder, commit'ten sonra kimlik durumu önbelleğine mezar taşı yazar ve çağrıdaki `jti` değerini denylist'e ekler |
| Kilit sırası | Bir kullanıcıyı ve refresh token'larını değiştiren her işlem önce `users` satırını, sonra token satırlarını kilitler: `logout-all`, rol ve durum değişikliği `UPDATE users` ile başlar; yenileme kullanıcıyı `FOR SHARE`, sunulan token'ı `FOR UPDATE` ile kilitler. İkisi kullanıcı satırında sıralanır ve kilitlenemez; ikinci commit eden birincinin satırlarını görür |
| Bakım | `circuif.maintenance.purge_refresh_tokens` her gün 03:47 UTC'de süresi 30 günden uzun süre önce dolmuş token'ları sınırlı partilerle (`SKIP LOCKED`) siler; yakın tarihli satırlar yeniden kullanım teşhisi için tutulur |
| Bilinen sınır | Yeniden kullanım nedeniyle iptal edilen aileden önce verilmiş access token'lar süreleri dolana kadar (en fazla 15 dk) geçerli kalır; access token'lar aileye bağlı değildir. Yeniden kullanımda `token_version` artırmak bunları da bitirir ama kullanıcının bütün cihazlarını çıkarır; bu bir ürün kararıdır ve Faz 2'de yapılmamıştır |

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

Faz 3'te moderatör izinleri kullanılır: `badge:manage` rozet kataloğunu
yönetir ve ödül geri alır, `contest:manage` yarışmaları, `announcement:manage`
duyuruları, `event:manage` topluluk etkinliklerini yönetir
([api.md](api.md#13-moderatör-uç-noktaları-admin)); `content:moderate` ve
`report:handle` Faz 4'tedir. Uzman ve moderatör yetkileri (temel kullanıcı
yetkisi dışında) bilinçli olarak ayrıktır: uzman tür kimliğine, moderatör topluluğa karar verir; iki rol
birbirini kapsamaz (FOG-6 görev ayrılığı). `expert_specialties` bir uzmanın
hangi kategorilerdeki gözlemleri inceleyeceğini kaydeder ve inceleme kapsamını
belirler: uzman kategorisi uzmanlık alanlarından biri olan veya kategorisi
olmayan gözlemleri görür; uzmanlık alanı olmayan bir uzman yalnızca
kategorisiz gözlemleri görür (fail-closed). Rol ve uzmanlık alanları yönetici
komutlarıyla verilir (`python -m app.cli grant-role`, `grant-specialty`,
`revoke-specialty`; [api.md](api.md#16-operasyon-komutları)). Rol değişikliği
`token_version` değerini artırır ve refresh token'ları iptal eder: kullanıcı
yeni rolle yeniden giriş yapar. Hesap dondurma ve yasaklama için servis
fonksiyonu (`set_account_status`) vardır; uç noktası ve komutu Faz 4'teki hesap
yönetimiyle gelir.

### 8.5 Hız sınırlama

`SlidingWindowRateLimiter`, Redis sıralı kümesi üzerinde kayan pencere günlüğü
uygular. Kontrol tek bir Lua betiğinde atomik çalışır ve Redis sunucu saatini
(`TIME`) kullanır; eşzamanlı istekler sınırı aşamaz, API replikaları arasındaki
saat farkı pencereyi bozmaz. Reddedilen istekler sayılmaz; yanıt `Retry-After`
için bekleme süresini verir (429 `rate_limited`).

| Sınırlayıcı | Anahtar | Varsayılan |
| --- | --- | --- |
| `login` | İstemci + hesap | 300 sn'de 10 |
| `login-ip` | İstemci | 300 sn'de 100 |
| `login-account` | Hesap | 900 sn'de 30 |
| `register` | İstemci | 3600 sn'de 5 |
| `refresh` | İstemci | 300 sn'de 60 |
| `media-upload` | Kullanıcı | 3600 sn'de 60 |
| `public-read` | Kimliği doğrulanmış çağıranda kullanıcı, anonimde istemci | 60 sn'de 120 (bütün `/map` ve `/feed` uç noktaları için ortak) |

- Girişte üç sınırlayıcı da parola işinden önce bu sırayla denetlenir;
  `login-account` bir hesabın birçok adresten denenmesini durdurur. Başarılı
  giriş yalnızca kendi istemci + hesap penceresini sıfırlar; saldırganın kendi
  hesabıyla veya kurbanın başarılı girişinden sonra sınırları sıfırlamasına
  izin vermemek için istemci ve hesap pencereleri sıfırlanmaz.
- İstemci anahtarı IPv4 adresidir; IPv4'e eşlenmiş IPv6 adresi IPv4 adresine
  indirgenir; diğer IPv6 adresleri /64 ağıyla sayılır (bir son kullanıcı bütün
  /64 bloğunu döndürebilir). Hesap anahtarı katlanmış e-postanın SHA-256
  özetidir; Redis adresi tutmaz.
- Hesap başına giriş sınırı, bir saldırganın bir hesabın parola girişlerini
  geçici olarak engellemesine izin verir; reddedilen denemeler sayılmadığı için
  pencere kaydıkça erişim geri gelir.
- Ayarlar ve ortam değişkenleri: [api.md](api.md#15-hız-sınırları).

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

Faz 2'nin uygulama katmanı kuralları:

- Kalıcı hata metinleri (`observations.last_verification_error`,
  `outbox_events.last_error`, `verification_logs.explanation`) yazılmadan
  önce `app.core.logging.redact_sensitive_text()` uygulanır.
- Doğrulama hattının kalıcı ve loglanan hata metinleri
  `"<İstisnaSınıfı>: <sabit mesaj>"` biçimindedir (`error_text()`): mesaj ya
  `RuleUnavailableError` taşıyan sabit bir metindir ya da sabit bir yedek
  metindir; `str(exc)` hiçbir zaman kullanılmaz. Örneğin depolama hataları
  nesne anahtarını (sahip ve medya kimliği) içerebilir. Relay'in
  `last_error` değeri de sabit bir metindir.
- GBIF adaptörünün hataları URL içermez ve istisna zinciri taşımaz; görev
  hata kancaları yalnızca hata sınıfını loglar.
- Loglar e-posta adresi değil kullanıcı kimliği içerir (CLI dahil); ham
  koordinat, EXIF ve parola hiçbir log satırına yazılmaz. Bölge uyumu
  uzaklığı tam kilometre olarak loglanır.
- İstek doğrulama hataları yalnızca konum, mesaj ve türü döndürür; gönderilen
  değer (ör. parola veya koordinat) yanıtta yansıtılmaz.

## 9. Performans stratejisi

| Alan | Yaklaşım | Durum |
| --- | --- | --- |
| Önbellek | Redis `JsonCache`: süresi dolan bir anahtarı yalnızca bir çağıran yeniden hesaplar (`SET NX PX` kilidi), diğerleri yeni değeri bekler; kilit sahibi çökerse okuyucular bloke olmaz. Anahtarlar yapılandırılabilir bir önekle (`CIRCUIF_REDIS__KEY_PREFIX`, varsayılan `circuif`) ad alanlıdır; aynı Redis'i paylaşan ortamlar farklı önek kullanmalıdır | Faz 1 |
| Redis bağlantıları | Bloklayan bağlantı havuzu (en fazla 100 bağlantı): havuz doluyken bir komut hemen hata vermek yerine en fazla `CIRCUIF_REDIS__POOL_TIMEOUT_SECONDS` (2 sn) boş bağlantı bekler, sonra `ConnectionError` verir. Ani yük (FOG-1) kısa bir kuyruğa dönüşür | Faz 1 |
| Akış | Okuyucu, yazar ve keşfet için Redis ZSET zaman çizelgeleri; hibrit push/pull fan-out (ünlü eşiği 10 000 takipçi); tek Lua betiğiyle hash ve zaman çizelgesi yazımı; soğuk zaman çizelgesi kilitli ve süreç içi tek uçuşla yeniden kurulur; sıralama anlık görüntüsü (900 sn) ve kimliği doğrulanmış ilk sayfada 30 sn yeniden kullanım; toplu puanlama (`score_many`); süreç içi sıralama meta verisi (5 sn) ve tür özeti (60 sn) önbellekleri; bütün hash'ler tek betik çağrısıyla okunur; sayfa başına sabit 6 SQL deyimi ([bölüm 5.9](#59-akış-feedscorer-ve-hibrit-fan-out)) | Faz 3 |
| Isı haritası | `heatmap_cells` H3 hücresi × tür × ay için önceden toplanmış sayılar (çözünürlük 4, 5, 6), katkı defterinden grup kilidiyle yeniden hesaplanır. Sorgu ham gözlemleri toplamaz: hücre sayısı tahmini (H3 çağrısı yok), karo başına Redis önbelleği (120 sn), eksik karolar tek sorguda | Faz 3 |
| Harita noktaları | `public_location` üzerinde GiST indeksi; slippy-map karosu başına önbellek (60 sn) ve süreç içi çözülmüş karo önbelleği (50 000 satır); yanıt tek `model_validate` çağrısıyla kurulur; önbellekten okunan satırlar sorgu başına tek denetimle PostgreSQL'e karşı doğrulanır | Faz 3 |
| Liderlik tablosu | `ix_contest_participants_leaderboard` sırasıyla tek indeks taraması; `{items, finalized}` 5 sn önbelleklenir | Faz 3 |
| Aşırı yük | Süreç başına en fazla 256 eşzamanlı istek (fazlası beklemeden 503 `overloaded`); veritabanı havuz bekleme süresi 5 sn (sonra 503 `service_unavailable`); ikisi de `Retry-After` taşır, sağlık yoklamaları muaf ([ADR-28](#adr-28-api-aşırı-yük-koruması-ve-okuma-yolu-ayarları)) | Faz 3 |
| Okuma yolu | Harita ve akış router'ları autocommit okuma oturumu kullanır (`get_read_db_session`: istek başına BEGIN/ROLLBACK yok); havuz ön yoklaması işlemsiz tek tur gidiş-dönüş; kimlik doğrulamada denylist ve kimlik durumu tek `MGET`; toplu kimlik sorguları `= ANY(:uuid[])` ile tek önbelleklenmiş deyim; hiredis yanıt çözücüsü | Faz 3 |
| Çöp toplayıcı | API süreci hizmet verirken `gc.set_threshold(10000, 20, 20)` (`CIRCUIF_HTTP__GC_THRESHOLDS`); kapanışta önceki eşikler geri yüklenir. Varsayılan eşiklerde süreç içi testte CPU'nun yaklaşık %14'ü döngüsel toplayıcıdaydı | Faz 3 |
| İndeksler | Kısmi indeksler (inceleme kuyruğu, okunmamış bildirimler, bekleyen outbox), bileşik zaman sıralı indeksler, trigram ad araması, model sürümü başına kısmi HNSW vektör indeksi (bkz. [er-diagram.md](er-diagram.md#7-önemli-kısıtlar-ve-indeksler)) | Faz 1 |
| Denormalize sayaçlar | `user_profiles` sayaçları, `posts` beğeni/yorum/kaydetme sayıları, `contest_participants.score`, `dm_participants.unread_count`, `dm_conversations.last_message_at` | Faz 1 (şema) |
| Sayfalama | Keyset (imleç) sayfalama; UUIDv7 ve `(created_at, id)` eşitlik bozucu. İmleçler HMAC ile imzalı, liste kapsamına bağlı ve tek kanonik yazımlıdır (`app/core/pagination.py`); sayfa en fazla 100 öğe | Faz 2 |
| Bağlantılar | asyncpg havuzu (10 + 20 taşma, `pool_pre_ping`, bekleme süresi 5 sn), `statement_timeout` 15 sn, `lock_timeout` uygulamada varsayılan 0 (sınırsız), migration'larda 5 sn; tek olay döngüsünde çalışmayan Celery görevleri için `NullPool` seçeneği (`null_pool=True`) | Faz 1 (bekleme süresi Faz 3) |
| Sunucu değerleri | `eager_defaults`: `updated_at`, hesaplanan sütunlar ve sunucu varsayılanları yazma sırasında `RETURNING` ile gelir; ek `SELECT` veya `refresh()` gerekmez | Faz 1 |
| Hazır olma yoklaması | Süreç başına 3 sn paylaşılan tek değerlendirme; her kontrol 0,8 sn ile sınırlı | Faz 1 |
| Yükleme | Presigned POST ile doğrudan nesne depolamaya; API dosya baytı taşımaz; doğrulama asenkron, 202 hemen döner ve relay commit'ten sonra tetiklenir | Faz 2 |
| Tür araması | Türkçe harf ve büyük/küçük harf katlamasıyla pg_trgm `word_similarity`; katlanmış ifade Faz 1'in trigram indekslerini kullanamadığı için etkin kayıtları tarar (kayıt başına yaklaşık 17 µs: 5000 kayıtta ≈ 90 ms). Ansiklopedi birkaç bin kaydı aşarsa katlanmış adlar üzerinde `gin_trgm_ops` ifade indeksi eklenir | Faz 2 |
| Kategori listesi | `GET /species/categories` Redis'te 10 dk önbelleklenir; Redis erişilemezse veritabanından okunur | Faz 2 |
| Parola özetleme | Argon2 olay döngüsü başına en fazla 4 eşzamanlı; özetleme hiçbir zaman veritabanı bağlantısı tutmaz | Faz 2 |
| İşçi bağlantıları | İşçi süreci başına tek olay döngüsü ve 2 + 2 bağlantılık veritabanı havuzu; bağlantılar görevler arasında yeniden kullanılır | Faz 2 |
| Reconcile | Takılan gözlem kiralama ve fotoğraf görünürlüğü onarımının sayfaları `ix_observations_updated_at_id (updated_at, id)` indeksinden okunur; çalışma başına satır sayısı sınırlıdır | Faz 2 |
| Doğrulama gecikmesi (FOG-2) | Uçtan uca testte gerçek işçiyle gözlem 202 yanıtından yaklaşık 0,6–0,7 sn sonra doğrulanır (sahte adaptörler, tek makine) | Faz 2 (ölçüm) |
| Serileştirme | JSONB sütunları, önbellek ve hata yanıtları için orjson; 1 KiB üstü yanıtlarda GZip (Faz 3'ten itibaren seviye 3: seviye 9 akış sayfası başına üç kat CPU harcayıp yalnızca yaklaşık %9 daha küçük gövde üretiyordu) | Faz 1 |
| Ölçekleme | Durumsuz API replikaları; kuyruk bazında ayrı işçi havuzları | Faz 1 (yapılandırma) |

### 9.1 Gecikme testleri ve ölçülen değerler

FOG-1 hedefleri (`backend/tests/integration/perf/latency.py`): akış ve harita
okumalarında p95 ≤ 500 ms, ısı haritasında p95 ≤ 1500 ms. Testler `slow`
işaretlidir ve hedefleri **sert** denetler (xfail yoktur): önce her yanıtın
200 olduğu (ısınma dahil) ve sunucunun hata loglamadığı, sonra p95 hedefleri
ve yük testinde verim tabanı. p50/p95/maks değerleri ve verim JUnit test
paketi özellikleri olarak kaydedilir (`asgi_<tür>_*`, `load_<tür>_*`,
`asgi_throughput_rps`, `asgi_process_cpu_ms_per_request`,
`load_throughput_rps`, `load_cpu_cores_<parça>`,
`load_server_cpu_ms_per_request`).

| Test | Kurgu |
| --- | --- |
| Süreç içi gecikme (`test_latency.py`) | ASGI istemcisi, 20 eşzamanlı görev × 200 tur (20 000 istek): ana akış ilk ve sonraki sayfa, keşfet, harita noktaları (zoom 11–15), ısı haritası (zoom 6–10) |
| 500 kullanıcılı yük (`test_feed_load.py`) | `uvicorn app.main:app --workers min(4, CPU)`, işçi başına 10 + 10 havuz bağlantısı; 500 izleyici her biri 150 yazarı takip eder (tam olarak biri ünlü); 500 simüle kullanıcı, her biri kendi token'ı ve kendi `httpx` istemcisiyle (500 bağlantı) 3–5 sn düşünme süresiyle beş isteği döngüler; 10 sn ısınma, 60 sn ölçüm; verim tabanı 90,9 istek/sn (her kullanıcıya hedef gecikmede hizmet) |
| Hız sınırı (`test_rate_limit.py`) | Ortak `public-read` sınırının kullanıcı ve istemci başına 429 ve `Retry-After` döndürdüğü |

Ölçülen değerler (4 çekirdekli geliştirme sanal makinesi, PostgreSQL, Redis ve
yük üreticisi aynı makinede):

| Tür | Süreç içi p50 / p95 (ms) | 500 kullanıcı p95 (ms), yalıtılmış 3 çalışma | 500 kullanıcı p95 (ms), tam paket çalışması |
| --- | --- | --- | --- |
| Ana akış, ilk sayfa | 184–185 / 216–223 | 29,8–35,1 | 43,6 |
| Ana akış, sonraki sayfa | 170–172 / 200–202 | 25,5–33,0 | 258,8 |
| Keşfet | 183–184 / 213–216 | 15,8–35,1 | 53,3 |
| Harita noktaları | 102–103 / 240–247 | 27,9–30,2 | 36,1 |
| Isı haritası | 75–76 / 93–94 | 11,8–14,1 | 15,5 |
| Verim | 132–133 istek/sn | 125,2 istek/sn (sunulan yüke eşit) | 124,6 istek/sn |
| İstek başına CPU | 7,4–7,5 ms (uygulama + istemci) | 7,5–8,8 ms (sunucu) | 9,4 ms (sunucu) |

Bütün hedefler karşılanır; yük testlerinde 200 dışında yanıt veya zaman aşımı
yoktur. Tam paket çalışmasında t ≈ 45 sn'de akış uç noktalarında yaklaşık 1
sn'lik tek bir duraksama sonraki sayfa p95 değerini 259 ms'ye çıkardı (hedefin
altında; yalıtılmış çalışmalarda görülmedi, harita etkilenmedi). İyileştirmeden
önceki kodla aynı düzenekte ilk sayfa p95 493 ms, sonraki sayfa 2371 ms,
keşfet 1117 ms, verim 113,6 istek/sn ve istek başına sunucu CPU'su 20,2 ms
idi. Süreç içi testte ilk sayfa hedefi 30 sn'lik sıralama yeniden kullanımına
dayanır: yeniden kullanımsız taze bir sıralama yaklaşık 11 ms CPU harcar.

Gerçek işçiyle Faz 3 uçtan uca testinde (5 çalışma) bütün projeksiyonlar
doğrulamadan 0,25–0,41 sn sonra (hedef 10 sn), silmeden sonra kaldırmalar
0,077–0,082 sn içinde, yarışma sonuç bildirimleri sonuçlandırmadan 0,16–0,20
sn sonra tamamlanır. Ayrı makinelerde (API, PostgreSQL, Redis, yük üreticisi)
ve eğitilmiş modelle yük testi Faz 5'tedir.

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
| Başkalarının verisindeki izler | Aktörü bu kullanıcı olan bildirimlerin (`notifications.actor_id` indekslidir) `payload` alanındaki ad ve kullanıcı adı temizlenir (Faz 3 bildirimleri ad taşımaz). Geçmiş etkinliklerin `events.winners_summary` anlık görüntüsü ad değil yalnızca kullanıcı kimliği saklar; adlar okuma anında işlendiği için anonimleştirilmiş kullanıcı `null` görünür, özet değişmez. Redis'teki kişisel anahtarlar (önbellek, akış zaman çizelgesi, sıralama yeniden kullanım işaretçisi) silinir ve gönderileri başkalarının zaman çizelgelerinden çıkarılır |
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
- **Sonuçlar:** Kopya tespiti (`app/modules/media/dedup.py`), EXIF temizleme
  ve türev üretimi (`app/modules/media/processing.py`) `media` modülündeki tek
  bileşenlerdir ve doğrulama işçisi ile uzman inceleme uç noktaları dahil her
  özellikte yeniden kullanılır (FOG-9); URL saklanmaz, adres depolama
  ayarından (CDN veya presigned GET) üretilir.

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
  bucket'lar arası kopya + silmedir (`set_visibility`, varlık başına danışma
  kilidiyle yakınsak); gözlem fotoğrafları doğrulanana kadar özel bucket'ta
  kalır. Her yükleme bir işleme adımı (terfi ve türev üretimi) gerektirir.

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

### ADR-13 Katı refresh token rotasyonu

- **Bağlam:** Refresh token'lar 30 gün yaşar ve çalınmaları uzun süreli
  erişim demektir. Rotasyonlu şemalarda iki seçenek vardır: kullanılmış bir
  token'ın kısa bir ek süre (grace window) boyunca yeniden kabul edilmesi
  (yanıtı kaybeden istemci için kolaylık) ya da her yeniden kullanımın hırsızlık
  sayılması.
- **Karar:** Ek süre penceresi olmayan katı rotasyon. Her yenileme sunulan
  token'ı `rotated` olarak iptal eder ve aynı ailede halefini üretir; `rotated`
  bir token'ın yeniden sunulması, süresi dolmuş olsa bile, ailenin bütün canlı
  token'larını `reuse_detected` ile iptal eder ve 401 `refresh_token_reused`
  döner. Yenileme tek işlemde, kilit sırasıyla (kullanıcı `FOR SHARE`, token
  `FOR UPDATE`) yürür; aynı token'ın eşzamanlı iki yenilemesinden yalnızca biri
  kazanır. Her doğrulanmış istek `token_version`, rol ve hesap durumunu
  mezar taşıyla geçersiz kılınan Redis önbelleği üzerinden denetler.
- **Sonuçlar:** Çalınan bir token'ı kullanan saldırgan ile meşru istemciden
  ikincisi aileyi düşürür; hırsızlık en geç bir sonraki yenilemede fark edilir.
  Bedeli: yenileme yanıtını kaybeden (ağ kesintisi, çöken uygulama) istemci
  yeniden giriş yapmak zorundadır; istemciler yenilemeyi tek uçuşta (single
  flight) yapmalıdır. Yeniden kullanımda iptal edilen aileden önce verilmiş
  access token'lar en fazla 15 dk daha geçerlidir.

### ADR-14 Outbox relay: Celery abonelik görevleri, tetik ve ayrılmış kuyruk

- **Bağlam:** Olaylar durum değişikliğiyle aynı işlemde `outbox_events`
  tablosuna yazılır (ADR-01); bir relay onları en az bir kez, düşük gecikmeyle
  (FOG-2) ve broker kesintisinde olay kaybetmeden (FOG-4) teslim etmelidir.
  Ayrı bir relay süreci veya PostgreSQL `LISTEN/NOTIFY` işletilecek yeni bir
  bileşen demektir.
- **Karar:** Relay sıradan bir Celery görevidir (`circuif.outbox.relay`).
  Satırları `FOR UPDATE SKIP LOCKED` ile alır, aboneliklerindeki her tüketici
  için olay kimliğinden ve tüketici adından türetilen sabit kimlikli bir Celery
  görevi gönderir (`SUBSCRIPTIONS`, görev başına `kwargs={"envelope": ...}`)
  ve satırları aynı işlemde `published` yapar. Beat onu 2 sn'de bir çalıştırır
  (güvenlik ağı); olay yazan her commit'ten sonra API ve işçiler bir tetik
  gönderir. Relay isteklerinin ayrılmış `outbox_relay` kuyruğu en fazla bir
  bekleyen mesaj tutar (`drop-head`), DLX'i yoktur ve her işçi onu `-Q`
  listesinden bağımsız tüketir. Satıra özgü hatalar geri çekilmeyle ertelenir
  ve `max_attempts` sonra `dead` olur; broker'a ulaşılamaması deneme hakkı
  tüketmez; yayın ve onay beklemesi 10 sn ile sınırlıdır.
- **Sonuçlar:** Yeni bir süreç türü yoktur; relay işçilerle ölçeklenir ve
  `SKIP LOCKED` sayesinde paralel çalışır. Tipik gecikme tetik sayesinde
  milisaniyeler, en kötü durumda bir beat aralığıdır. Yeniden yayın aynı görev
  kimliğini ürettiği ve tüketiciler `processed_events` ile idempotent olduğu
  için çift teslim zararsızdır. Tetik fırtınası kuyrukta tek mesaja indirgenir
  ve relay sorunları dead-letter kuyruğunu doldurmaz. Bir işçinin yanlış `-Q`
  listesi olayları `pending` bırakamaz. Bedeli: relay işçi kapasitesini diğer
  görevlerle paylaşır (çalışma başına en fazla 20 parti) ve her yayın broker
  onayını bekler.

### ADR-15 Doğrulama hattı eklenti mimarisi ve karar kuralları

- **Bağlam:** Hibrit doğrulama (FG-3) birkaç bağımsız kanıt birleştirir ve
  zamanla değişir: henüz eğitilmiş bir model yoktur, dış kaynak (GBIF) değişebilir
  veya kapatılabilir, yeni kurallar eklenecektir (FOG-8). Kararın açıklanabilir
  (FOG-7) ve gizlilik açısından güvenli (FOG-6) olması gerekir.
- **Karar:** Hat bir kural kaydı (`RuleRegistry`) üzerinde çalışır: her kural
  adı, sürümü, adımı ve `on_error` politikası (`retry` veya `skip`) olan,
  bağımlılıklarını yapıcısından alan bir `VerificationRule`'dur (Adaptör +
  Strateji). Sınıflandırıcı, dış referans kaynağı ve içerik denetimi
  aşamaları da protokollerdir ve yapılandırmayla seçilir: yerleşik bir ad
  (`mock`, `gbif`, `disabled`, `integrity`, `quality`) veya içe aktarma yolu
  (`paket.modul:Sinif`; sınıfın `from_settings(settings)` metodu varsa o,
  yoksa argümansız yapıcı kullanılır). Her şey işçi açılışında yüklenir ve
  doğrulanır; geçersiz yapılandırma işçiyi açılışta durdurur. Kural sonuçları
  doğrulanmış değer türleridir (skor 0-1, düz JSON ayrıntılar, sabit hata
  metinleri) ve `verification_logs` satırına yazılır. Karar saf bir
  fonksiyondur ve sırası sabittir: kesin başarısızlık → ret; `retry` hatası →
  yeniden deneme veya son denemede uzman incelemesi; okunamayan fotoğraf →
  uzman; ardından bütün geçerli nedenler (`no_prediction`, `conflict`,
  `low_confidence`, kuralların istediği nedenler) uzmana gönderir; neden
  yoksa doğrulanır. Skor ağırlıklı ortalamadır (`verification.weights`).
  Konum hassasiyeti fail-closed'dur: yalnızca `verified` kararı türün
  hassasiyetini alır, diğer her sonuç gözlemi hassas bırakır. `staging` ve
  `production` ortamında sınıflandırıcı sahte adaptörse otomatik doğrulama
  yapılmaz (`mock_classifier` nedeni), işçi açılışta uyarı loglar; sahte
  adaptör her ortamda izinlidir çünkü henüz eğitilmiş model yoktur.
- **Sonuçlar:** Yeni bir kural, model veya kaynak hattı değiştirmeden eklenir
  ya da yeni sürümle değiştirilir (`register`, `register_plugin`, `replace`);
  her satır kural sürümünü taşıdığı için eski kararlar açıklanabilir kalır.
  Sahte adaptörlerle çalışan bir üretim ortamı sahte kanıtla gözlem
  doğrulayamaz. Kural bağlamı gizli konumu bilir (`is_location_hidden`) ve
  hiçbir kural gizli bir gözlemin konumundan türetilmiş bir değeri üçüncü
  tarafa göndermez. Bedeli: kurallar sırayla çalışır ve her biri kendi
  oturumunu açar; bir `retry` hatası denemenin geri kalanını erteler.

### ADR-16 Uzman inceleme kapsamı ve konum görünümü

- **Bağlam:** Uzman, hassas türlerin ham konumunu görmemelidir (kullanıcı
  kararı); bir uzman yalnızca uzmanlık alanındaki gözlemlere karar vermelidir;
  bir gözleme iki uzmanın aynı anda karar vermesi ve sahibinin o sırada
  silmesi yakalanmalıdır.
- **Karar:** Kuyruk, ayrıntı ve karar tek bir kapsam koşulunu paylaşır:
  `status = 'expert_review'`, silinmemiş ve kategorisi yok ya da uzmanın
  uzmanlık alanlarından biri; uzmanın kendi gözlemi kapsamın dışındadır (403
  `own_observation`). Uzmanlık alanı olmayan uzman yalnızca kategorisiz
  gözlemleri görür. İçerik görünürlüğü kapsamın parçası değildir. Konum,
  gözlem hassassa, türü yoksa veya `hidden` ise yalnızca res 6 bölge, aksi
  halde tam olarak herkese açık gösterimdir. Karar satırı `FOR UPDATE` ile
  kilitler; taze satırda önce durum (409 `not_reviewable`), sonra `version_id`
  (409 `stale_version`) denetlenir. Onaylanan tür (`approve` ve
  `correct_and_approve`) etkin olmalı ve kategorisi uzmanın uzmanlık
  alanlarından biri olmalıdır (422 `species_outside_specialty`); kategorisiz
  veya yanlış kategorilenmiş bir gözlemi her uzman reddedebilir, onayı ise
  ilgili alanın uzmanı verir. Kategori verilmeden tür önerilen gözleme kayıtta
  önerilen türün kategorisi atanır, böylece gözlem doğrudan o alanın
  uzmanlarına gider.
- **Sonuçlar:** Uzmanlık alanını geri almak erişimi yalnızca daraltabilir.
  Her `expert_review` gözleminin türü henüz olmadığı için uzmanlar pratikte
  her zaman res 6 bölgeyi görür; gizli bir konumun bölgesi yalnızca burada
  görünür. Eşzamanlı ikinci karar ve silme sonrası bekleyen karar sessizce
  uygulanmaz. Özel ve takipçilere özel gözlemler de incelenir: doğrulama
  platformun işlevidir ve uzman yalnızca EXIF'siz özel türevi ve bölgeyi
  görür (mobil istemci bunu gizlilik ayarında belirtir). Bir uzman yalnızca
  kendi alanındaki türleri onaylayabildiği için doğrulanmış ansiklopedinin
  kalitesi uzmanlık alanına bağlı kalır.

### ADR-17 Tür referans görselleri medya kaydına bağlı (`species_media.media_id`)

- **Bağlam:** Kopya kuralı, ansiklopedideki veya internetteki görsellerin
  gözlem olarak gönderilmesini de yakalamalıdır. Özetler (`sha256`, `phash`,
  `dhash`) ve gömmeler yalnızca `media_assets` ve `media_embeddings`
  tablolarındadır; `species_media` ise yalnızca nesne anahtarı tutuyordu.
- **Karar:** Migration 0002 `species_media.media_id` sütununu ekler: NULL
  olabilir, `media_assets.id`'ye `ON DELETE SET NULL` FK'dır ve düz bir
  benzersizlik kısıtı (`uq_species_media_media_id`) taşır. Referans görselin
  medya kaydı `species_reference` amaçlıdır; kopya tespiti varsayılan olarak
  gözlem fotoğraflarıyla birlikte bu amacı da arar.
- **Sonuçlar:** Bir tür referans görselinin kopyası gözlemi `duplicate`
  olarak reddeder. Medya kaydı olmadan derlenmiş görseller geçerli kalır;
  kaydın silinmesi yalnızca bağlantıyı kaldırır. Benzersizlik indeksi FK'yı da
  kapsadığı için ayrı indeks gerekmez; NULL'lar sınırlanmaz. Bir sistem
  varlığını (sahipsiz, `species_reference`) kaydeden servis fonksiyonu
  tohum verisiyle birlikte Faz 4'te gelir.

### ADR-18 Model adaptörleri: deterministik sahte sınıflandırıcı ve küçük resim gömücü

- **Bağlam:** Henüz eğitilmiş bir görsel tanıma modeli ve görsel gömme modeli
  yoktur; hattın, kopya tespitinin ve uçtan uca akışın yine de çalışması,
  test edilebilmesi ve sonradan gerçek modelle değiştirilebilmesi gerekir
  (FOG-8, FOG-10).
- **Karar:** Sınıflandırıcı `SpeciesClassifier` protokolüdür; varsayılan
  `MockClassifier` deterministiktir: kullanıcının önerdiği türü
  `verification.mock_classifier_confidence` (0,9) güvenle tahmin eder, öneri
  yoksa tahmin vermez. Gömme `ImageEmbedder` protokolüdür; varsayılan
  `GrayscaleThumbnailEmbedder` görüntünün 32 × 16 gri küçük resmini 512
  boyutlu birim vektöre çevirir (`model_version = v1`, tek renkli görüntüler
  sabit birim vektöre gider). Dış referans için `mock` (ansiklopedi kaydında
  dış referans varsa eşleşir) ve `disabled` vardır; gerçek kaynak GBIF'tir.
- **Sonuçlar:** Testler ve geliştirme ortamı ağ ve model olmadan tekrarlanabilir
  sonuç üretir; birebir ve yeniden kodlanmış kopyalar gömme benzerliğiyle de
  yakalanır. Sahte sınıflandırıcı otomatik doğrulamayı yalnızca kullanıcının
  önerisine dayandırır; bu yüzden `staging`/`production` ortamında otomatik
  doğrulama yapılmaz (ADR-15). Gerçek bir model `verification.classifier`
  içe aktarma yoluyla takılır; yeni bir gömme modeli yeni bir `model_version`
  ve kendi kısmi HNSW indeksiyle gelir (ADR-09).

### ADR-19 Takılan doğrulamalar için reconcile görevi

- **Bağlam:** En az bir kez teslime rağmen bir gözlem `pending` veya
  `processing` durumunda kalabilir: kaybolan veya dead-letter olan bir görev
  mesajı, `dead` bir outbox satırı, karar yazamadan çöken bir işçi, temizlenmiş
  bir outbox satırı. Bir fotoğraf da başarısız bir taşımadan sonra yanlış
  bucket'ta kalabilir; silinmiş bir gözlemin fotoğrafının public bucket'ta
  kalması bir gizlilik hatasıdır (FOG-4, FOG-6).
- **Karar:** `circuif.verification.reconcile` 5 dk'da bir `maintenance`
  kuyruğunda çalışır. Takılma süresinden (`task_time_limit +
  retry_max_seconds + 60 sn`) uzun süredir değişmeyen gözlemleri
  `SKIP LOCKED` ile kiralar (`updated_at` dokunulur, satır kilidi tutulmaz) ve
  duruma göre uzman incelemesine gönderir, `dead` satırı yeniden kuyruğa
  alır, eksik olayı yeniden yazar veya doğrulama görevini deneme sayısına bağlı
  sabit bir kimlikle yeniden gönderir. Fotoğraf görünürlüğünü iki geçişte
  onarır: son 7 günün değişiklikleri ve Redis'te konumu saklanan, sona gelince
  baştan başlayan tam tarama. Görev hiçbir zaman başarısız olmaz ve süre
  bütçesinin bitiminden önce yeni iş başlatmayı bırakır.
- **Sonuçlar:** Hiçbir gözlem süresiz bekleyen durumda kalmaz ve yanlış yerde
  kalan hiçbir fotoğraf terk edilmez; onarım en geç bir sonraki çalışmada
  (yakın tarihliler) veya tam tarama döngüsünde (eskiler) gerçekleşir.
  Kiralama, örtüşen çalışmaların aynı görevi yeniden göndermesini engeller.
  Sayfalar `ix_observations_updated_at_id` indeksinden okunur (migration
  0003). Bedeli: tam tarama büyük tablolarda birkaç çalışmaya yayılır ve
  sağlıklı satırları da okur.

### ADR-20 Faz 3 tüketicileri: sıra toleransı ve sahiplenme sırası

- **Bağlam:** Doğrulanan bir gözleme altı modül tepki verir. Olaylar en az bir
  kez ve farklı işlemler arasında sırasız teslim edilir: silme doğrulamadan
  önce işlenebilir, aynı olay iki işçide eşzamanlı çalışabilir. Akışın yan
  etkileri Redis'tedir ve veritabanı işlemine katılamaz.
- **Karar:** Her tüketici olaydaki kimlikle kaydın güncel durumunu okur
  (`lock_projection_facts`, `FOR SHARE`; silme ve geri alma `FOR UPDATE`
  kilitler) ve olay alanlarına değil bu duruma göre davranır. Kaldırma olayları
  `was_verified` değerine bakmaz; kaldırılacak bir şeyin olmaması hata
  değildir. Veritabanı tüketicileri olayı yan etkileriyle aynı işlemde
  sahiplenir (ısı haritası ve rozetlerde işlemin ilk deyimi); akış tüketicisi
  önce gönderiyi commit eder, sonra idempotent Redis yazımlarını yapar ve olayı
  en son, ayrı bir işlemde sahiplenir. Sayılar artırılmaz, kaynaktan yeniden
  hesaplanır. Geçici altyapı hataları aynı zarfla yeniden denenir
  (`retry_request`).
- **Sonuçlar:** Sonuç, olayların varış sırasından ve tekrar sayısından
  bağımsızdır; eşzamanlı kopya teslim ilk teslimi bekler ve bir şey yapmaz.
  Akışta Redis yazımları ile sahiplenme arasındaki bir çökme yalnızca
  idempotent işin tekrarıdır; mezar taşları silinmiş bir gönderinin yeniden
  görünmesini engeller. Bedeli: her tüketici olay başına kaynak satırı yeniden
  okur ve tek işlemlik bir çalışma yerine kilit alır.

### ADR-21 FeedScorer: eklentili sıralama özellikleri

- **Bağlam:** Akış sıralaması (FG-4) birkaç sinyali birleştirir ve ürün
  geliştikçe değişecektir (FOG-8); sıralama yalnızca herkese açık veriyle
  yapılmalıdır (FOG-6).
- **Karar:** `skor = Σ wᵢ · clamp(fᵢ)`. Altı yerleşik özellik
  (`recency_decay`, `affinity`, `species_rarity_bonus`,
  `verification_confidence`, `engagement_velocity`, `geo_proximity`) saf
  sınıflardır; ağırlıklar yapılandırmadan gelir. Yeni bir özellik `name` ve
  `value` taşıyan bir sınıftır ve `CIRCUIF_FEED__FEATURE_PLUGINS` ile
  içe aktarma yoluyla eklenir. Puanlayıcı API açılışında kurulur ve doğrulanır:
  kayıtlı bir özelliği adlandırmayan ağırlık veya yüklenemeyen eklenti API'yi
  açtırmaz. Özellik toplu değer de sunabilir (`values`).
- **Sonuçlar:** Sıralama mevcut kodu değiştirmeden genişletilir; yanlış
  yapılandırma her akış isteğinde 500 değil açılışta hata verir. Konum sinyali
  yalnızca istemcinin `near` hücresinin merkezini ve gönderinin herkese açık
  konumunu kullanır. Bedeli: puanlayıcı etkileşim sayaçlarını Redis hash'inden
  okur; bu sayaçlar yalnızca hash yeniden kurulunca tazelenir (yanıtlar
  PostgreSQL'deki güncel sayaçları gösterir).

### ADR-22 Akış: Redis zaman çizelgeleri, hibrit fan-out ve sıralama anlık görüntüsü

- **Bağlam:** Ana akış 500 eşzamanlı kullanıcıda ≤ 0,5 sn olmalıdır (FOG-1).
  Her okumada takip edilen bütün yazarların gönderilerini PostgreSQL'den
  toplamak pahalıdır; her gönderiyi her takipçiye yazmak ise çok takipçili
  yazarlarda yazım fırtınası demektir. İmleçli sayfalar, yeni gönderiler
  geldikçe kaymamalıdır.
- **Karar:** Okuyucu, yazar ve keşfet için Redis ZSET zaman çizelgeleri.
  Takipçisi `celebrity_follower_threshold` (10 000) altındaki yazarların
  gönderileri takipçilerin var olan ana zaman çizelgelerine itilir; ünlülerin
  gönderileri okuma anında yazar zaman çizelgesinden çekilir. Bütün yazımlar
  tek Lua betiğinden geçer; `deleted=1` yapışkan mezar taşıdır; zaman
  çizelgeleri yalnızca varsa yazılır, eksikse okuma anında kilit ve `"_"`
  işaretiyle PostgreSQL'den yeniden kurulur. İlk sayfa adayları sıralar ve
  sıralamayı yalnızca sıra numaralarıyla bir anlık görüntü olarak saklar;
  sonraki sayfalar o sıralamada ilerler, süresi dolunca 410. Her sayfa
  PostgreSQL'e karşı denetlenir. Kimliği doğrulanmış, `near`'sız ilk sayfa
  girdilerinin parmak izi değişmediyse önceki sıralamayı 30 sn yeniden
  kullanır.
- **Sonuçlar:** Okuma Redis'ten ve sayfa başına sabit sayıda SQL deyimiyle
  yapılır; ölçülen p95 değerleri hedefin çok altındadır
  ([bölüm 9.1](#91-gecikme-testleri-ve-ölçülen-değerler)). Redis kaybı veri
  kaybı değildir (her şey PostgreSQL'den yeniden kurulur, FOG-5). Silinmiş veya
  görünmez içerik sayfa denetimi sayesinde hiçbir zaman gösterilmez. Bedeli:
  yeniden kullanılan bir sıralamada sıra ve aday seçimi en fazla 30 sn eski
  olabilir; mezar taşları gönderi hash'inin ömrü (30 gün) boyunca yapışkandır,
  moderasyonun bir gizlemeyi geri alması Faz 4'te mezar taşını temizleyecek
  bir yol gerektirir.

### ADR-23 Isı haritası katkı defteri ve grup kilidiyle yeniden hesaplama

- **Bağlam:** Isı haritası sayıları doğrulama, silme ve geri almayla
  değişir; olaylar sırasız ve tekrarlı gelebilir, eşzamanlı tüketiciler aynı
  hücreye yazabilir. Artırma/azaltma bu koşullarda sayıları bozar; ham noktadan
  yeniden toplama ise gizlilik ve maliyet açısından kabul edilemez (FOG-6,
  FOG-1).
- **Karar:** `heatmap_contributions` gözlem başına tek satırlık bir defterdir
  (saklanan hücrenin çözünürlük 4/5/6 ataları, ay, hassasiyet). Bir
  `heatmap_cells` satırı tek bir `(species_id, month, cell_r4)` grubunun saf
  fonksiyonudur; tüketici ve `heatmap-rebuild` grubu o gruba anahtarlı
  `pg_advisory_xact_lock` altında defterden yeniden hesaplar.
- **Sonuçlar:** Sayılar her sırada ve tekrarda kesindir, defterden birebir
  yeniden kurulabilir (FOG-5); kilit yalnızca aynı grubu yazanları sıralar.
  Isı haritası ham noktaya hiç dokunmaz ve yalnızca içerik görünürlüğü
  `public` ve konumu gizli olmayan gözlemleri sayar. Bedeli: her doğrulama bir
  grubun bütün satırlarını yeniden hesaplar (en fazla birkaç düzine satır) ve
  defter gözlem başına bir satır yer kaplar.

### ADR-24 Rozet kural motoru: veri olarak rozetler ve strateji kaydı

- **Bağlam:** Rozetler tür sayısına ve yarışma sonuçlarına göre otomatik
  verilir (FG-8); yeni rozet veya kural eklemek diğer modülleri
  değiştirmemelidir (FOG-8). Hatalı bir katalog satırı tüketiciyi
  durdurmamalıdır.
- **Karar:** Her rozet bir strateji adı (`rule_type`) ve parametreleridir
  (`rule_params`). Stratejiler `BadgeRule` protokolüne uyan saf sınıflardır
  (tetikleyiciler, katı parametre modeli, `evaluate`); kayıt yerleşik
  kurallarla ve `CIRCUIF_BADGES__RULE_PLUGINS` eklentileriyle API ve işçi
  açılışında kurulur. Moderatörün oluşturduğu rozetin parametreleri kural
  türüne göre doğrulanır. Kullanılamayan rozet atlanır ve bir kez loglanır.
  Tüketici olayı sahiplenip ödülleri `ON CONFLICT DO NOTHING` ile ekler ve her
  yeni ödül için `badge.awarded` yazar. Ödüller otomatik geri alınmaz;
  moderatör geri alması satırı korur. Yalnızca herkese açık gözlemler ve etkin
  hesaplar sayılır.
- **Sonuçlar:** Yeni bir eşik veya kategori rozeti veri değişikliğidir, yeni
  bir rozet türü tek bir eklenti sınıfıdır. Başarılar kalıcıdır ve geri alınan
  bir ödül bir daha verilmez. Bedeli: sonradan silinen bir gözlemle kazanılmış
  rozet kalır; dondurulmuş veya yasaklanmış bir kazanan o yarışmanın ödülünü
  kalıcı olarak kaçırır (sayım rozetleri hesap yeniden etkinleşince sonraki
  doğrulamada gelir).

### ADR-25 Harita gizlilik koruyucusu ve istemcinin hesapladığı konum hücresi

- **Bağlam:** Harita hem nokta hem ısı haritası sunar, akış yakınlık sinyali
  kullanır; endemik türlerin konumu hiçbir katmanda ve hiçbir yakınlaştırmada
  ince ölçekte görünmemelidir (FOG-6). Kurallar birden çok uç noktaya
  dağılırsa biri unutulabilir. İstemcinin konumu da kişisel veridir.
- **Karar:** Bütün harita konum kuralları tek bir saf bileşendedir
  (`SensitiveLocationGuard`): hassas türler nokta katmanlarına hiç girmez
  (türün güncel hassasiyeti de denetlenir), ısı haritası çözünürlüğü seçildiği
  yerde sınırlanır, hassas türün yayılış alanı kullanılmaz. İstemci konumunu
  çözünürlük 5–7 H3 hücresi olarak gönderir; sunucu merkezini kullanır,
  saklamaz ve loglamaz. Harita ve akış okumaları tek bir hız sınırı bütçesini
  paylaşır.
- **Sonuçlar:** Yeni bir harita uç noktası kuralları tek yerden alır; bir
  yapılandırma hatası bile çözünürlük 6'dan ince ısı haritası sunduramaz.
  Sunucu kullanıcının kesin konumunu hiç öğrenmez. Bedeli: yakınlık ve
  "burada keşfedilebilir" sonuçları hücre çözünürlüğü kadar kabadır.

### ADR-26 Yarışmalar: yaşam döngüsü, ek süre, puanlama ve kilit sırası

- **Bağlam:** Yarışmalar (FG-7) süreli, herkese açık liderlik tablolu ve
  ödüllüdür. Bitişte uzman incelemesinde bekleyen gözlemler haksız yere
  kaybolmamalı; sonuç tam bir kez yazılmalı; eşit puanda sıra adil ve
  belirlenimci olmalı; girdi yazımları ile zaman geçişleri kilitlenmemelidir.
- **Karar:** `draft` → `scheduled` → `active` → `finished` → (ek süre 48 sa)
  sonuçlandırma → `archived`. Zaman geçişleri değiştirdiği yarışmaları kimlik
  sırasıyla `FOR NO KEY UPDATE` kilitleyen tek deyimdir; girdi yazanlar da
  yarışmaları kimlik sırasıyla `FOR SHARE` kilitler. Sonuçlandırma yarışma
  başına tek işlemdir (`finalized_at IS NULL` kilit altında yeniden denetlenir,
  sıralar ve kazananlar, etkinlik özetleri ve `contest.finalized`). Puan
  katılımcının bütün girdilerinden yeniden hesaplanır; eşitlik `last_scored_at`
  (önce ulaşan önde), sonra `user_id` ile bozulur; sıralar paylaşılmaz.
  Girdiler yalnızca herkese açık gözlemlerden, bölge üyeliği herkese açık
  konumdan hesaplanır; kural alanları başlangıçtan 5 dk önce donar.
- **Sonuçlar:** İncelemedeki gözlemler ek süre içinde sayılır; eşzamanlı
  yaşam döngüsü çalışmaları ve girdiler çift sonuç veya kilitlenme üretmez;
  liderlik tablosu tek indeks taramasıdır. Bedeli: sonuçlar bitişten 48 sa
  sonra kesinleşir (moderatör `contest-finalize` ile hızlandırabilir);
  sonuçlandırma bir yarışmanın bütün katılımcılarını belleğe alır (on binlerce
  katılımcıya kadar uygundur).

### ADR-27 Kopyaların uzman onayında sonuçlandırılması

- **Bağlam:** Kopya kuralı, sonra gönderilmiş bir kopya önce doğrulanmışsa
  özgünü `duplicate_conflict` ile uzmana gönderir. Uzman özgünü onaylarsa iki
  canlı doğrulanmış kopya kalır ve kopya ajanda, akış, harita ve yarışmada
  sayılmaya devam ederdi.
- **Karar:** Onay, özgünün kopya denetim satırında çakışan olarak işaretli ve
  `(created_at, id)` sırasında sonra gelen kopyaları aynı işlemde
  sonuçlandırır: doğrulanmış kopyanın doğrulaması geri alınır
  (`observation.verification_revoked`), incelemedeki kopya reddedilir
  (`observation.rejected`). Kopyalar `(created_at, id)` sırasıyla tek deyimde
  kilitlenir; her biri denetim izine `duplicate_revocation` satırı alır.
- **Sonuçlar:** Projeksiyonlar geri alma olayını silme gibi işler ve kopya her
  yüzeyden kalkar; fotoğrafı özele döner. Bütün kararlar gözlem satırlarını aynı
  genel sırada kilitlediği için kilitlenme olmaz. Bedeli: geri alma zincirleme
  değildir; üç canlı kopyalık bir zincir üç uzman kararı ister. Rozetler geri
  alınmaz (ADR-24).

### ADR-28 API aşırı yük koruması ve okuma yolu ayarları

- **Bağlam:** Doygunlukta her isteği kuyruğa almak hepsini yavaşlatır,
  bağlantı havuzunu tüketir ve sonunda 30 sn'lik zaman aşımlarıyla 500
  hatalarına dönüşür; ölçümler darboğazın API sürecinin CPU'su olduğunu
  gösterdi (FOG-1, FOG-3).
- **Karar:** Süreç başına eşzamanlı istek sınırı (256; fazlası beklemeden 503
  `overloaded`), 5 sn'lik havuz bekleme süresi (sonra 503
  `service_unavailable`), ikisinde de `Retry-After`; sağlık yoklamaları muaf.
  Salt okuma router'ları autocommit oturum kullanır, havuz ön yoklaması
  işlemsiz yapılır, API süreci daha yüksek çöp toplayıcı eşikleriyle çalışır,
  GZip seviye 3'tür.
- **Sonuçlar:** Aşırı yük hızlı ve açık biçimde reddedilir, kabul edilen
  istekler gecikmesini korur; istek başına sunucu CPU'su yaklaşık 49 ms'den
  7,5–9,4 ms'ye indi. Bedeli: autocommit oturumda her deyim kendi anlık
  görüntüsünü alır (READ COMMITTED'da işlem içindekiyle aynı), bu oturumdan
  yazım yapılmamalıdır; istemciler 503'ü yeniden denemelidir.

## 11. Faz yol haritası

Faz 4–5'in kapsamı proje önerisindeki geliştirme sürecini izler ve her fazın
başında netleştirilir.

| Faz | Kapsam | Durum |
| --- | --- | --- |
| Faz 1 – Altyapı ve veri modeli | Docker Compose yığını (PostgreSQL + PostGIS + pgvector, Redis, RabbitMQ, RustFS), backend imajı, Makefile; yapılandırma ve doğrulaması, veritabanı oturumu, ORM konvansiyonları, Redis (önbellek, hız sınırlama, bloklayan havuz), nesne depolama (anahtar alanları, yükleme terfisi, türev yerleşimi, istemci adresi), güvenlik primitifleri, hata ve log altyapısı (hassas veri maskeleme), sağlık yoklamaları; Celery (kuyruklar, DLX, sert süre sınırında dead-letter, heartbeat kuyruğu); 12 modülün 38 tablosu, ilk migration ve kategori tohumu; birim ve entegrasyon testleri | **Tamamlandı** |
| Faz 2 – Kimlik ve gözlem doğrulama | Kimlik uç noktaları (FG-1): kayıt, giriş, katı refresh token rotasyonu ve yeniden kullanım tespiti, çıkış ve tüm oturumlardan çıkış, `token_version` ve kimlik durumu önbelleği, giriş/kayıt/yenileme hız sınırları, rol ve uzmanlık alanı komutları; şema düzeyinde hassas alan koruması (`PublicSchema` ve OpenAPI testi); imzalı keyset sayfalama; tür ansiklopedisi uç noktaları (Türkçe katlamalı arama); medya yükleme izni, yükleme onayı ve işleme (EXIF izin listesi, HEIC, türevler, görünürlük taşıma); gözlem oluşturma, listeleme, görüntüleme ve silme ile ortak konum genelleştirme bileşeni (FG-2); olay kataloğu, outbox yazımı, relay ve tüketici idempotency'si; eklenti mimarili hibrit doğrulama hattı, ortak kopya tespiti bileşeni, sahte sınıflandırıcı, gömücü ve GBIF adaptörleri; uzman inceleme akışı ve kategoriye göre kapsam (FG-3); reconcile görevi; migration 0002 (`species_media.media_id`) ve 0003 (`ix_observations_updated_at_id`); uçtan uca testler | **Tamamlandı** |
| Faz 3 – Akış, harita/ısı haritası, rozetler ve yarışmalar | 13. modül `feed`; altı olay tüketicisi (`agenda`, `notifications`, `map`, `contests`, `badges`, `feed`) sıra toleransı ve sahiplenme kurallarıyla; üç yeni olay (`observation.verification_revoked`, `contest.finalized`, `badge.awarded`); keşif ajandası ve envanter özeti (FG-4); `FeedScorer` (altı eklentili özellik), Redis ZSET zaman çizelgeleri, hibrit push/pull fan-out, soğuk yeniden kurma ve sıralama anlık görüntüsüyle ana ve keşfet akışı (FG-4); katkı defteri ve danışma kilitli yeniden hesapla ısı haritası, km ızgarası (H3 4–6), endemik gizlilik koruyucusu, harita noktaları ve kümeleri, "burada keşfedilebilir" ve yakındaki son gözlemler (FG-5); uygulama içi bildirimler ve temizliği; rozet kural motoru, varsayılan katalog ve moderatör yönetimi (FG-8); yarışmalar (yaşam döngüsü, ek süre, dört puanlama kuralı, eşitlik bozma, canlı liderlik tablosu), duyurular ve topluluk etkinlikleri (FG-7); uzman onayında kopyaların sonuçlandırılması; ortak okuma hız sınırı, süreç başına aşırı yük koruması ve okuma yolu iyileştirmeleri; migration 0004; `heatmap-rebuild` ve `contest-finalize` komutları; uçtan uca, gecikme ve 500 kullanıcılı yük testleri (hedefler karşılandı) | **Tamamlandı** |
| Faz 4 – Sosyal, mesajlaşma ve ayarlar | Takip/takipçi, paylaşım (fotoğraf ve not gönderileri), beğeni, yorum, kaydetme uç noktaları (FG-6) ve bunların akışla bütünleşmesi (etkileşim sayaçlarının gönderi hash'ine yazılması, moderasyonun gizlemeyi geri almasında mezar taşının temizlenmesi, takip satırları için kapsayan indeks); mesajlaşma (FG-9); ayarlar, hesap yönetimi (dondurma, yasaklama, parola değişikliği) ve KVKK hesap silme (ADR-04), yardım (FG-10); tohum verisi (`make seed`) ve ansiklopedi yönetimi (sistem medyası kaydı, tür hassasiyeti değişince gözlemlerin, katkı defterinin ve ısı haritasının yeniden genelleştirilmesi) | Planlandı |
| Faz 5 – İstemciler ve kalite doğrulaması | Flutter mobil istemci (Android/iOS, Prism & Caustics tasarım teması) ve uzman onay paneli; eğitilmiş görsel tanıma modelinin adaptörü; API, PostgreSQL, Redis ve yük üreticisinin ayrı makinelerde olduğu yük ve dayanıklılık testleri; TLS, yedekleme/geri yükleme ve üretim dağıtımı; dead-letter kuyruğu sınırı ve izlemesi; özele dönen fotoğraflar için CDN temizleme; ihlal edilmiş parola sorgusunun (HIBP) değerlendirilmesi | Planlandı |
