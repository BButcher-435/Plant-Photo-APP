# Circuif

Doğa gözlemleri, hibrit tür doğrulama ve konumsal ısı haritası tabanlı mobil
keşif ve topluluk platformu. Ankara Üniversitesi YMH301 Yazılım Mimarisi dersi
projesidir.

Kullanıcılar bitki, hayvan, böcek ve kayaç gözlemlerini fotoğraf, konum ve
zaman bilgisiyle kaydeder. Gözlemler görsel tanıma modeli, dış referans
karşılaştırması, bölge uyumu ve tekrar tespitiyle; gerektiğinde uzman onayıyla
doğrulanır. Doğrulanan kayıt kişisel keşif ajandasına ve takipçi akışına
eklenir. Nadir ve endemik türlerin konumları haritada tekil koordinat yerine
kilometre bazlı ısı haritasıyla gösterilir; ham GPS koordinatları istemciye
gönderilmez.

> **Durum:** Faz 1 (altyapı ve veri modeli), Faz 2 (kimlik ve gözlem
> doğrulama) ve Faz 3 (akış, harita, rozetler ve yarışmalar) tamamlandı. API
> kayıt ve oturum, tür ansiklopedisi, fotoğraf yükleme, gözlem ve uzman
> inceleme uç noktalarının yanında keşif ajandası, bildirimler, harita ve ısı
> haritası, sıralı akış, rozetler, yarışmalar, duyurular ve topluluk
> etkinlikleri sunar; arka planda outbox relay'i, hibrit doğrulama hattı ve
> altı olay tüketicisi çalışır. Takip, paylaşım, mesajlaşma ve hesap ayarları
> Faz 4'tedir (bkz. [Faz durumu](#faz-durumu)).

## İçindekiler

- [Özellikler](#özellikler)
- [Mimari özet](#mimari-özet)
- [Teknoloji yığını](#teknoloji-yığını)
- [Hızlı başlangıç](#hızlı-başlangıç)
- [Faz 2 akışını yerel olarak deneme](#faz-2-akışını-yerel-olarak-deneme)
- [Faz 3 özelliklerini yerel olarak deneme](#faz-3-özelliklerini-yerel-olarak-deneme)
- [Makefile hedefleri](#makefile-hedefleri)
- [Dizin yapısı](#dizin-yapısı)
- [Yerel geliştirme](#yerel-geliştirme)
- [Nesne depolama notu (RustFS)](#nesne-depolama-notu-rustfs)
- [Faz durumu](#faz-durumu)
- [Dokümantasyon](#dokümantasyon)

## Özellikler

Fonksiyonel gereksinimler (proje önerisi). Tüm gereksinimlerin veri modeli
Faz 1'de hazırdır; son sütun özelliğin uygulandığı veya uygulanacağı fazı
gösterir. FG-1, FG-2 ve FG-3 Faz 2'de, FG-4, FG-5, FG-7 ve FG-8 Faz 3'te
uygulanmıştır (hesap ayarları, profil düzenleme ve takip uç noktaları Faz
4'te).

| Kod | Özellik | Öncelik | Faz |
| --- | --- | --- | --- |
| FG-1 | Kayıt, giriş ve profil yönetimi | Yüksek | 2 |
| FG-2 | Fotoğraf, GPS koordinatı ve zaman bilgisiyle gözlem oluşturma | Yüksek | 2 |
| FG-3 | Hibrit doğrulama: görsel tanıma, dış referans, bölge uyumu, tekrar tespiti; gerektiğinde uzman/topluluk onayı | Yüksek | 2 (kopyaların uzman onayında sonuçlandırılması 3) |
| FG-4 | Doğrulanan gözlemin keşif ajandasına eklenmesi ve takipçi akışında gösterilmesi | Yüksek | 3 (ajanda ve sıralı akış; takip uç noktaları 4) |
| FG-5 | Haritada genel gözlemler için nokta, koruma altındaki endemik türler için km bazlı ısı haritası | Yüksek | 3 |
| FG-6 | Takip, fotoğraf/yazı paylaşımı, beğeni, yorum ve kaydetme | Orta | 4 |
| FG-7 | Duyurular, yarışmalar ve geçmiş etkinlikler | Orta | 3 |
| FG-8 | Tür sayısına ve yarışma sonuçlarına göre otomatik rozetler | Orta | 3 |
| FG-9 | Kullanıcılar arası mesajlaşma | Orta | 4 |
| FG-10 | Gizlilik ve konum hassasiyeti ayarları, hesap yönetimi, yardım ve kaydedilenler | Düşük | 4 |

Kapsam dışı: uygulama içi ticari satış, canlı video yayını ve üçüncü taraf
uygulamalara açık genel API.

## Mimari özet

- **Modüler monolit + olay güdümlü transactional outbox:** Tek kod tabanı ve
  tek imaj; API, Celery işçisi ve Celery beat ayrı süreçler olarak çalışır.
  İş mantığı kendi verisinin sahibi olan 13 modüle bölünmüştür; modüller
  arası yan etkiler, durum değişikliğiyle aynı işlemde `outbox_events`
  tablosuna yazılan ve RabbitMQ üzerinden dağıtılan idempotent olaylarla
  tetiklenir. Doğrulanan gözleme altı tüketici tepki verir (ajanda,
  bildirimler, ısı haritası, yarışmalar, rozetler, akış); olayların varış
  sırası sonucu değiştirmez.
- **Hibrit doğrulama:** gözlem 202 ile hemen kaydedilir; bir Celery işçisi
  fotoğrafı işler (EXIF temizleme, özetler, gömme), içerik denetimi, kopya
  tespiti, görsel tanıma, bölge uyumu ve dış referans kurallarını çalıştırır
  ve ağırlıklı skorla gözlemi doğrular, reddeder ya da kategori uzmanına
  gönderir. Kurallar, model ve dış kaynak yapılandırmayla değiştirilebilen
  eklentilerdir; geçici hatalar geri çekilmeyle yeniden denenir, takılan
  gözlemleri bir reconcile görevi kurtarır.
- **Akış:** `FeedScorer` gönderileri altı eklentili sinyalin (yenilik,
  yakınlık, tür nadirliği, doğrulama güveni, etkileşim hızı, konum yakınlığı)
  ağırlıklı toplamıyla sıralar. Zaman çizelgeleri Redis sıralı kümelerindedir:
  gönderiler takipçilere itilir, çok takipçili yazarlarınki okuma anında
  çekilir (hibrit fan-out); sayfalar ilk sayfanın sıralama anlık görüntüsünde
  ilerler.
- **Harita:** Isı haritası kilometre ölçeğinde H3 hücrelerinde (çözünürlük
  4–6, ≈ 1770 / 253 / 36 km²) toplanır ve sayılar gözlem başına bir satırlık
  bir katkı defterinden danışma kilidiyle yeniden hesaplanır. Hassas türler
  hiçbir zaman nokta olarak görünmez; istemci konumunu koordinat olarak değil
  H3 hücresi olarak gönderir.
- **Rozetler ve yarışmalar:** Rozetler veri olarak tanımlanır (`rule_type` +
  `rule_params`), yeni kural türleri eklentiyle gelir; başarılar otomatik geri
  alınmaz. Yarışmalar zamanlanır, ek süreden sonra sonuçlandırılır, dört
  puanlama kuralı ve belirlenimci eşitlik bozmayla canlı liderlik tablosu
  sunar.
- **Kimlik:** Argon2id parolalar, kısa ömürlü JWT access token ve ek süresiz
  katı rotasyonlu refresh token (yeniden kullanımda bütün aile iptal edilir),
  Redis'te önbelleklenen ve anında geçersiz kılınabilen kimlik durumu, giriş,
  kayıt, yenileme ve yükleme hız sınırları.
- **Konum gizliliği:** Ham GPS noktası ve yüksekliği `deferred + raiseload`
  korumalı hassas sütunlardadır; herkese açık konum sunucuda H3 altıgen
  ızgarasıyla genelleştirilir (hassas türlerde çözünürlük en fazla 6 ≈ 36 km²,
  kullanıcı tercihinde 7 ≈ 5 km²). Hassas bir gözlemin kesin konumla ya da daha
  ince bir hücreyle saklanmasını veritabanı kısıtları engeller. Uzman paneli
  ham konumu görmez; hassas, türü belirsiz veya gizli konumlarda yalnızca
  çözünürlük 6 hücresini, bölge uyumu sonucunu ve uzaklığını görür. Yanıt
  şemaları hassas alanları yapısal olarak dışlar (`PublicSchema`).
- **Fotoğraflar:** Orijinaller özel bucket'tadır ve istemcinin yazdığı
  yükleme, kontrol edilmeden önce sunucunun değişmez bir kopyasına taşınır.
  EXIF'i temizlenmiş türevler doğrulanmış herkese açık içerikte public
  bucket'a (CDN kaynağı), doğrulanmamış gözlemlerde, mesajlarda ve takipçilere
  özel/gizli içerikte özel bucket'a gider ve kısa ömürlü imzalı URL'lerle
  sunulur.
- **Hesap silme (KVKK):** Hesap anonimleştirilir; kullanıcı satırı kişisel
  verisi temizlenmiş bir tombstone olarak kalır, profil ve sosyal veri
  silinir, doğrulanmamış gözlemler silinir, doğrulanmış gözlemler anonim
  olarak envanterde korunur (tablo tablo eylemler ADR-04'te).

Ayrıntılar: [docs/architecture.md](docs/architecture.md),
[docs/api.md](docs/api.md) ve [docs/er-diagram.md](docs/er-diagram.md).

## Teknoloji yığını

| Alan | Teknoloji |
| --- | --- |
| Dil ve web çatısı | Python 3.12 (en az 3.11), FastAPI, Pydantic v2, uvicorn |
| Veritabanı | PostgreSQL 16 + PostGIS + pgvector (`pg_trgm`, `citext` eklentileriyle) |
| Veri erişimi | SQLAlchemy 2 (async) + asyncpg, GeoAlchemy2, Alembic |
| Önbellek | Redis 7 (önbellek, akış zaman çizelgeleri, hız sınırlama, token denylist), redis-py + hiredis |
| Arka plan işleri | Celery 5; broker RabbitMQ, sonuç deposu Redis |
| Nesne depolama | S3 uyumlu (geliştirmede RustFS), aioboto3 |
| Konumsal | H3 (genelleştirme, ısı haritası, `near` hücreleri), Shapely, PostGIS |
| Güvenlik | Argon2id (argon2-cffi), JWT (PyJWT), NIST SP 800-63B parola politikası, email-validator |
| Görüntü işleme | Pillow, pillow-heif (HEIC), ImageHash (pHash/dHash), pgvector (görsel gömmeleri) |
| Dış servisler | httpx (GBIF dış referans adaptörü, isteğe bağlı) |
| Gözlemlenebilirlik | structlog (JSON veya konsol logları, hassas değer maskeleme), istek kimliği |
| Geliştirme araçları | uv, pytest (pytest-asyncio, moto), ruff, mypy (strict), Docker Compose, GNU make |
| Mobil istemci (Faz 5) | Flutter (Android ve iOS), Prism & Caustics tasarım teması |

## Hızlı başlangıç

### Gereksinimler

- Docker Engine ve **Docker Compose v2** (`docker compose` komutu)
- **GNU make**
- Linux'ta normal (root olmayan) bir kullanıcı hesabı: Makefile dev imajını
  sizin UID/GID değerlerinizle derler, böylece konteynerlerin kaynak ağacına
  yazdığı dosyalar size ait olur. İmaj uygulamayı root olarak çalıştırmayı
  reddettiğinden root sahipli bir checkout'ta kaynak ağacına yazan hedefler
  (`format`, `makemigration`, lint/typecheck önbellekleri) çalışmaz.
- **macOS (Apple Silicon):** Docker Desktop yeterlidir. PostgreSQL imajı resmî
  ve çok mimarili `postgres:16-trixie` tabanından arm64 için yerel olarak
  derlenir; RustFS, Redis, RabbitMQ ve Python imajlarının da arm64 sürümü
  vardır, Rosetta gerekmez.
- **Windows:** Docker Desktop ve WSL2 kullanın. Depoyu WSL2 içindeki Linux
  dosya sisteminde (ör. `~/projeler/circuif`) WSL'deki `git` ile klonlayın ve
  tüm komutları (`make` dahil) orada çalıştırın. `/mnt/c` altındaki bir
  checkout'ta bind mount yavaştır ve `uvicorn --reload` dosya değişikliklerini
  algılamaz. Docker Desktop'ta Settings > Resources > WSL Integration altında
  kullandığınız dağıtımı etkinleştirin. Depodaki `.gitattributes` metin
  dosyalarını her platformda LF satır sonlarıyla çıkarır; CRLF ile çıkarılmış
  bir kabuk betiği PostgreSQL'in ilk kurulumunu bozar.
- İnternet erişimi: ilk derleme PostgreSQL imajına PostGIS ve pgvector
  paketlerini (PGDG apt deposundan) ve backend bağımlılıklarını indirir.

### Çalıştırma

```bash
cp .env.example .env   # geliştirme varsayılanları; gerekirse portları değiştirin
make up                # imajları derler, yığını başlatır ve adresleri yazdırır
make ps                # servislerin durumu ve sağlık bilgisi
```

`make up` sırasında tek seferlik `init` servisi veritabanı migration'larını
(`alembic upgrade head`) uygular ve nesne depolama bucket'larını, erişim
politikalarını ve yükleme yaşam döngüsü kuralını kurar; API, işçi ve beat bu
adımın başarıyla bitmesini bekler. Migration'ları elle yeniden uygulamak için
`make migrate` kullanılır. Migration'lar 5 saniyelik kilit zaman aşımıyla
çalışır: uzun süren bir işlem tabloyu kilitliyorsa migration beklemek yerine
hata verir; işlem bitince `make migrate` ile yeniden çalıştırın.

Bilgisayarınızda PostgreSQL, Redis veya RabbitMQ zaten çalışıyorsa port
çakışmasını önlemek için `.env` içindeki `*_PORT` değerlerini değiştirin
(ör. `POSTGRES_PORT=15432`).

### Testler

```bash
make test                               # tüm test paketi, konteynerde
make test args='-m "not integration"'   # yalnızca birim testleri
make test args='-m "not slow"'          # gerçek işçi alt süreci başlatan testler hariç
make test args="-k health -x"           # pytest argümanları
make test args="tests/integration/e2e"  # uçtan uca senaryolar
make test args="tests/integration/perf" # gecikme ve 500 kullanıcılı yük testleri (slow)
```

Testler geliştirme verisine dokunmaz: ayrı `circuif_test` veritabanını, Redis
db 15'i ve ayrı `circuif_test` RabbitMQ vhost'unu kullanır. `make test` önce
bu vhost'u ve izinlerini oluşturur (`make test-broker`); böylece çalışan
geliştirme işçisi test görevlerini, test işçisi de geliştirme görevlerini
tüketmez. Test veritabanının şeması her oturumda gerçek migration'larla
yeniden kurulur. Nesne depolama testleri süreç içi bir S3 taklidiyle (moto)
çalışır; `make test` aynı testleri geçici bucket'larda gerçek RustFS
sunucusuna karşı da çalıştırır (yükleme politikası, bucket politikası ve
koşullu kopya testleri yalnızca gerçek sunucuda koşar).

Uçtan uca testler (`backend/tests/integration/e2e/`) bir kullanıcının
yaptığı her şeyi HTTP API üzerinden yürütür: kayıt, tür arama, yükleme,
gözlem, görüntüleme, silme ve uzman kararı; arka plan işi gerçek relay ile
test vhost'una yayınlanır. `slow` işaretli testler gerçek bir `celery worker`
alt süreci başlatır; biri FOG-2 gecikmesini ölçer (doğrulama 202 yanıtından
yaklaşık 0,6–0,7 sn sonra). Faz 3 uçtan uca testi
(`test_phase3_flow.py`) doğrulanan gözlemin ajandaya, akışa, ısı haritasına,
yarışmaya, rozetlere ve bildirimlere ulaştığını (gerçek işçiyle 0,25–0,41
sn), silmenin bunları geri aldığını, yarışmanın sonuçlandırılmasını ve
kopyaların uzman onayında sonuçlandırılmasını doğrular. Gecikme ve yük
testleri (`tests/integration/perf/`) FOG-1 hedeflerini sert denetler: 500
eşzamanlı kullanıcıda akış ve harita p95 ≤ 500 ms, ısı haritası ≤ 1500 ms
(ölçülen değerler
[docs/architecture.md](docs/architecture.md#91-gecikme-testleri-ve-ölçülen-değerler)).
Senaryolar ve testlerin doğruladığı kurallar
[docs/architecture.md](docs/architecture.md#43-ortamlar-imajlar-ve-test-yalıtımı)
içindedir.

### Adresler

Varsayılan portlarla (`make up` gerçek adresleri yazdırır):

| Servis | Adres | Kimlik bilgisi (geliştirme) |
| --- | --- | --- |
| API | <http://localhost:8000> | |
| API dokümanı (Swagger UI) | <http://localhost:8000/docs> | |
| Sağlık yoklamaları | <http://localhost:8000/health/live>, <http://localhost:8000/health/ready> | |
| RabbitMQ yönetim arayüzü | <http://localhost:15672> | `circuif` / `circuif` |
| S3 API (RustFS) | <http://localhost:9000> | `circuif` / `circuif-dev-secret` |
| RustFS konsolu | <http://localhost:9001> (tarayıcı `/rustfs/console/` adresine yönlenir) | `circuif` / `circuif-dev-secret` |
| PostgreSQL | `localhost:5432`, veritabanı `circuif` | `circuif` / `circuif` (`make psql`) |
| Redis | `localhost:6379` | (`make redis-cli`) |

Portlar yalnızca `127.0.0.1` adresine bağlanır; yalnızca API ve S3 API
portları `CLIENT_BIND_ADDRESS` ile başka bir adrese taşınabilir (aşağıya
bakın). API dokümanı `CIRCUIF_ENVIRONMENT=production` olduğunda kapalıdır.

### Mobil istemciden ve emülatörden erişim

Uygulama nesne depolamaya iki adresle bakar: sunucu S3'e compose ağı
üzerinden `http://rustfs:9000` ile erişir; istemcilere verilen imzalı
(presigned) yükleme ve indirme URL'leri ise
`CIRCUIF_STORAGE__PRESIGN_ENDPOINT_URL` adresi için imzalanır. İmza host'u da
kapsadığı için URL sonradan başka bir adrese çevrilemez; değeri istemcinin
gerçekten ulaşabildiği adrese göre `.env` içinde seçin ve `make up` ile
servisleri yeniden oluşturun:

| İstemci | API adresi | `.env` ayarı |
| --- | --- | --- |
| Bu bilgisayardaki tarayıcı, iOS simülatörü | `http://localhost:8000` | Varsayılan: `CIRCUIF_STORAGE__PRESIGN_ENDPOINT_URL=http://localhost:${S3_PORT}` |
| Android emülatörü | `http://10.0.2.2:8000` | `CIRCUIF_STORAGE__PRESIGN_ENDPOINT_URL=http://10.0.2.2:${S3_PORT}` (emülatörde 10.0.2.2, bilgisayarın 127.0.0.1 adresidir) |
| Aynı ağdaki fiziksel telefon | `http://<LAN-IP>:8000` | `CLIENT_BIND_ADDRESS=<LAN-IP>` ve `CIRCUIF_STORAGE__PRESIGN_ENDPOINT_URL=http://<LAN-IP>:${S3_PORT}` |

Herkese açık görsellerin adresi (`CIRCUIF_STORAGE__PUBLIC_BASE_URL`) bu
değerden türetilir. `CLIENT_BIND_ADDRESS` yalnızca API ve S3 API portlarını
LAN'a açar; geliştirme parolalarıyla çalıştıkları için yalnızca güvendiğiniz
ağlarda kullanın. Veritabanı, Redis, RabbitMQ ve RustFS konsolu her durumda
`127.0.0.1`'de kalır.

## Faz 2 akışını yerel olarak deneme

Aşağıdaki adımlar `make up` ile çalışan yığında bir gözlemi baştan sona
yürütür: kayıt, fotoğraf yükleme, gözlem, işçinin doğrulaması ve uzman kararı.
Host üzerinde `curl` ve `jq` ile kısa kenarı en az 320 piksel olan bir JPEG
fotoğrafı (`cicek.jpg`) gerekir. Bütün uç noktalar [docs/api.md](docs/api.md)
dokümanındadır; aynı çağrılar Swagger arayüzünden (<http://localhost:8000/docs>)
de denenebilir.

Varsayılan yapılandırmada doğrulama sahte (mock) adaptörlerle çalışır: sahte
sınıflandırıcı kullanıcının önerdiği türü 0,9 güvenle "tahmin eder", öneri
yoksa tahmin vermez. Bu yüzden önerilen türü yayılış alanında olan bir gözlem
otomatik doğrulanır, önerisiz bir gözlem uzmana gider.

**1. Bir tür ekleyin.** Faz 2'de ansiklopediye yazan bir uç nokta ve tohum
verisi yoktur; tür servis katmanıyla eklenir (Spil Dağı çevresinde yayılış
alanı olan, endemik olduğu için konumu hassas bir tür):

```bash
docker compose exec -T api python - <<'EOF'
import asyncio

import app.model_registry  # noqa: F401  (bütün modelleri kaydeder)
from app.core.config import get_settings
from app.core.db import db
from app.modules.species import service
from app.modules.species.schemas import SpeciesCreate


async def main() -> None:
    db.init(get_settings().database)
    async with db.session() as session:
        species = await service.create_species(
            session,
            SpeciesCreate(
                scientific_name="Anemone coronaria",
                common_name_tr="Anemon lalesi",
                category_code="flower",
                is_endemic=True,
                habitat_wkt="POLYGON((27.2 38.45, 27.8 38.45, 27.8 38.8, 27.2 38.8, 27.2 38.45))",
                active_months=[2, 3, 4, 5],
                external_refs={"gbif_key": 3033830},
            ),
        )
        await session.commit()
    await db.dispose()
    print(species.id)


asyncio.run(main())
EOF
SPECIES_ID=<yukarıdaki çıktı>
```

**2. Kayıt, yükleme ve gözlem:**

```bash
API=http://localhost:8000/api/v1
FOTO=cicek.jpg

# Kayıt (201): yanıt hesabı ve token çiftini içerir
curl -sS -X POST "$API/auth/register" -H 'Content-Type: application/json' \
  -d '{"email": "gozlemci@example.com", "password": "Kır-çiçekleri-2026", "username": "gozlemci"}' \
  > register.json
TOKEN=$(jq -r .tokens.access_token register.json)

# Yükleme izni (201), ardından dosyanın presigned forma gönderilmesi (S3: 204)
SIZE=$(wc -c < "$FOTO" | tr -d ' ')
curl -sS -X POST "$API/media/uploads" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"purpose\": \"observation\", \"content_type\": \"image/jpeg\", \"byte_size\": $SIZE}" \
  > upload.json
FORM=()
while IFS= read -r field; do FORM+=(--form-string "$field"); done \
  < <(jq -r '.upload.fields | to_entries[] | "\(.key)=\(.value)"' upload.json)
curl -sS -o /dev/null -w 'S3 yanıtı: %{http_code}\n' "${FORM[@]}" \
  -F "file=@$FOTO;type=image/jpeg" "$(jq -r .upload.url upload.json)"

# Gözlem (202): Spil Dağı, önerilen tür Anemon lalesi, kesin konum istendi
curl -sS -X POST "$API/observations" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d "{
    \"media_id\": \"$(jq -r .media_id upload.json)\",
    \"latitude\": 38.6101, \"longitude\": 27.4512, \"altitude_m\": 1043.7,
    \"location_source\": \"device_gps\",
    \"observed_at\": \"2026-04-12T09:30:00+03:00\",
    \"category_code\": \"flower\",
    \"suggested_species_id\": \"$SPECIES_ID\",
    \"location_visibility\": \"exact\"
  }" > observation.json
OBS_ID=$(jq -r .id observation.json)
jq '{status, location}' observation.json

# İşçi doğruladıktan sonra (genellikle 1 sn içinde)
sleep 3
curl -sS "$API/observations/$OBS_ID" -H "Authorization: Bearer $TOKEN" \
  | jq '{status, species: .species.scientific_name, confidence_score, location, media}'
```

İlk yanıt `pending` durumundadır ve konum zaten genelleştirilmiştir: tür
endemik olduğu için kesin konum istense de `generalized`, çözünürlük 6 hücresi
ve merkezi döner; ham nokta ve yükseklik hiçbir yanıtta yoktur. İkinci yanıt
`verified` ve `confidence_score` 0,95'tir; `media` URL'leri artık public
bucket'taki EXIF'siz WebP türevlerini gösterir (doğrulanana kadar özel
bucket'ta, presigned URL ile sunulurlar). Gözlem artık anonim olarak da
görünür: `curl -sS "$API/observations/$OBS_ID"`.

**3. Uzman kararı.** Önerisiz bir gözlem `no_prediction` ve `low_confidence`
nedenleriyle `expert_review` durumuna geçer (yukarıdaki yükleme ve gözlem
adımlarını ikinci bir fotoğrafla, `suggested_species_id` olmadan tekrarlayın;
aynı fotoğraf kopya olarak reddedilir). Bir hesabı uzman yapmak yönetici
komutlarıyla olur:

```bash
curl -sS -X POST "$API/auth/register" -H 'Content-Type: application/json' \
  -d '{"email": "uzman@example.com", "password": "Yayla-gülü-sabahı", "username": "uzman"}' > /dev/null
docker compose exec api python -m app.cli grant-role --email uzman@example.com --role expert
docker compose exec api python -m app.cli grant-specialty --email uzman@example.com --category flower

# Rol değişikliği eski oturumları bitirir: uzman yeniden giriş yapar
EXPERT=$(curl -sS -X POST "$API/auth/login" -H 'Content-Type: application/json' \
  -d '{"email": "uzman@example.com", "password": "Yayla-gülü-sabahı"}' | jq -r .tokens.access_token)

# Üç çağrı: kuyruk, karar ekranı, karar
REVIEW_ID=$(curl -sS "$API/review/queue" -H "Authorization: Bearer $EXPERT" | jq -r '.items[0].observation_id')
curl -sS "$API/review/observations/$REVIEW_ID" -H "Authorization: Bearer $EXPERT" > detail.json
jq '{reasons, location, version_id}' detail.json
curl -sS -X POST "$API/review/observations/$REVIEW_ID/decision" -H "Authorization: Bearer $EXPERT" \
  -H 'Content-Type: application/json' -d "{
    \"action\": \"correct_and_approve\",
    \"species_id\": \"$SPECIES_ID\",
    \"version_id\": $(jq .version_id detail.json)
  }" | jq '{status, verification_method, species: .species.scientific_name}'
```

Karar ekranının konumu yalnızca çözünürlük 6 bölgesidir (`location.region`).
Komutların çıkış kodları: 0 başarı, 1 veritabanı veya Redis hatası, 2 kullanım
hatası, 3 bilinmeyen hesap veya kategori.

Notlar:

- Parola politikası e-postanın yerel kısmını içeren, yaygın, tekrarlı veya
  ardışık parolaları reddeder (422 `weak_password`, `issues` alanında neden).
- Kayıt istemci adresi başına saatte 5 ile sınırlıdır; sınır aşılırsa 429
  `rate_limited` ve `Retry-After` döner.
- İşçinin ne yaptığı `make logs s=worker` ile izlenir. API olay yazan her
  commit'ten sonra relay'i tetikler; beat çalışmasa da olaylar yayınlanır,
  beat 2 sn'lik güvenlik ağıdır.
- Host üzerinde çalıştırırken (aşağıdaki [Yerel geliştirme](#yerel-geliştirme))
  `docker compose exec api python` yerine `backend/` dizininde
  `.venv/bin/python` kullanın.

## Faz 3 özelliklerini yerel olarak deneme

Bu adımlar [Faz 2 akışının](#faz-2-akışını-yerel-olarak-deneme) devamıdır ve
aynı kabukta (`API`, `TOKEN`, `SPECIES_ID` değişkenleriyle) çalışır. Access
token 15 dakika geçerlidir; süresi dolduysa `TOKEN` değerini `/auth/login` ile
yeniden alın. Gözlem doğrulandığında arka plandaki altı tüketici ajanda
kaydını, akış gönderisini, ısı haritası sayısını, rozetleri ve bildirimleri
genellikle bir saniye içinde yazar. Bütün uç noktalar
[docs/api.md](docs/api.md) dokümanındadır.

**1. Ajanda, rozetler ve bildirimler:**

```bash
# Keşif ajandası: Anemon lalesi türün ilk gözlemi olarak (konum çözünürlük 6 hücresi)
curl -sS "$API/journal" -H "Authorization: Bearer $TOKEN" \
  | jq '.items[] | {species: .species.scientific_name, is_first_of_species, location}'
curl -sS "$API/journal/summary" -H "Authorization: Bearer $TOKEN" | jq .totals

# Varsayılan katalog ve kazanılan rozetler (first_discovery, endemic_hunter)
curl -sS "$API/badges" | jq '[.items[].code]'
curl -sS "$API/badges/mine" -H "Authorization: Bearer $TOKEN" | jq '[.items[].badge.code]'

# Bildirimler: ör. observation_verified, observation_in_review (uzmana giden ikinci gözlem), badge_awarded
curl -sS "$API/notifications" -H "Authorization: Bearer $TOKEN" | jq '.items[] | {kind, payload}'
curl -sS "$API/notifications/unread-count" -H "Authorization: Bearer $TOKEN"
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$API/notifications/read-all" \
  -H "Authorization: Bearer $TOKEN"
```

**2. Harita ve akış.** İstemci konumunu hiçbir zaman koordinat olarak
göndermez; `near` istemcinin kendi hesapladığı çözünürlük 5–7 H3 hücresidir.
Burada hücreyi konteynerdeki `h3` kütüphanesiyle hesaplıyoruz:

```bash
NEAR=$(docker compose exec -T api python -c 'import h3; print(h3.latlng_to_cell(38.61, 27.45, 6))')
BBOX=27.0,38.3,28.0,39.0

# Isı haritası: zoom 8 -> çözünürlük 5 hücreleri ve sayıları (hassas tür de sayılır)
curl -sS "$API/map/heatmap?bbox=$BBOX&zoom=8" | jq

# Noktalar: Anemon endemik (konumu hassas) olduğu için nokta olarak hiç görünmez
curl -sS "$API/map/observations?bbox=$BBOX&zoom=12" | jq

# Burada keşfedilebilir: tür yalnızca toplanmış sayısıyla görünür (hassas türde in_habitat null)
curl -sS "$API/map/discoverable?near=$NEAR&month=4" | jq '.items[] | {species: .species.scientific_name, score, nearby_observations, in_habitat}'
# Yakındaki son gözlemler: hassas türler burada da görünmez, liste boştur
curl -sS "$API/map/recent?near=$NEAR" | jq

# Akış: kendi gözlem gönderiniz ana akışta, herkese açık olduğu için keşfette de
curl -sS "$API/feed?near=$NEAR" -H "Authorization: Bearer $TOKEN" \
  | jq '.items[] | {kind: .post.kind, author: .author.username, species: .observation.species.scientific_name}'
curl -sS "$API/feed/explore" | jq '.items | length'
```

Harita ve akış uç noktaları ortak bir hız sınırı paylaşır (istemci veya
kullanıcı başına dakikada 120 istek; aşılırsa 429 ve `Retry-After`). Akışın
`next_cursor` değeri ilk sayfanın sıralamasında ilerler; 15 dakika sonra 410
`feed_expired` döner ve ilk sayfa yeniden istenir.

**3. Yarışma.** Yarışmaları moderatör yönetir. Aşağıdaki yarışma 1 Nisan'da
başlar ve üç dakika sonra biter; Faz 2'de doğrulanan 12 Nisan tarihli gözlem
pencerenin içindedir ve katılımla birlikte girdi olur:

```bash
curl -sS -X POST "$API/auth/register" -H 'Content-Type: application/json' \
  -d '{"email": "moderator@example.com", "password": "Yaban-mersini-2026", "username": "moderator"}' > /dev/null
docker compose exec api python -m app.cli grant-role --email moderator@example.com --role moderator
MOD=$(curl -sS -X POST "$API/auth/login" -H 'Content-Type: application/json' \
  -d '{"email": "moderator@example.com", "password": "Yaban-mersini-2026"}' | jq -r .tokens.access_token)

# Yalnızca bu yarışmanın ödülü olarak verilecek bir rozet (kural türü contest_prize)
curl -sS -X POST "$API/admin/badges" -H "Authorization: Bearer $MOD" -H 'Content-Type: application/json' \
  -d '{"code": "bahar_2026", "name_tr": "Bahar 2026", "name_en": "Spring 2026", "tier": "special", "rule_type": "contest_prize"}' \
  > prize.json

ENDS=$(docker compose exec -T api python -c 'from datetime import datetime, timedelta, timezone; print((datetime.now(timezone.utc) + timedelta(minutes=3)).isoformat())')
curl -sS -X POST "$API/admin/contests" -H "Authorization: Bearer $MOD" -H 'Content-Type: application/json' -d "{
    \"slug\": \"bahar-cicekleri\",
    \"title\": \"Bahar çiçekleri\",
    \"scoring_rule\": \"unique_species\",
    \"starts_at\": \"2026-04-01T00:00:00Z\",
    \"ends_at\": \"$ENDS\",
    \"categories\": [\"flower\"],
    \"prize_badge_id\": \"$(jq -r .id prize.json)\"
  }" > contest.json
curl -sS -X POST "$API/admin/contests/$(jq -r .id contest.json)/publish" \
  -H "Authorization: Bearer $MOD" | jq '{slug, status}'

# Gözlemci katılır; penceredeki uygun doğrulanmış gözlemleri hemen girdi olur
curl -sS -X POST "$API/contests/bahar-cicekleri/join" -H "Authorization: Bearer $TOKEN" | jq
curl -sS "$API/contests/bahar-cicekleri/leaderboard" -H "Authorization: Bearer $TOKEN" | jq
curl -sS "$API/contests?status=active" | jq '.items[] | {slug, status, participant_count}'
```

Yayımlanan yarışma `scheduled` durumundadır; yaşam döngüsü görevi (beat, 60
sn'de bir) başlangıcı geçmiş yarışmayı `active`, bitişi geçmiş yarışmayı
`finished` yapar ve 48 saatlik ek süreden sonra sonuçlandırır. Beklemeden
sonuçlandırmak için bitişten sonra komutu çalıştırın (yarışma henüz bitmediyse
4 koduyla çıkar):

```bash
sleep 180
docker compose exec api python -m app.cli contest-finalize bahar-cicekleri
curl -sS "$API/contests/bahar-cicekleri" -H "Authorization: Bearer $TOKEN" | jq '{status, finalized_at, me}'
curl -sS "$API/badges/mine" -H "Authorization: Bearer $TOKEN" | jq '[.items[].badge.code]'
curl -sS "$API/notifications?unread_only=true" -H "Authorization: Bearer $TOKEN" | jq '.items[] | {kind, payload}'
```

Kazanan ödül rozetini (`bahar_2026`) ve yarışma rozetlerini
(`contest_champion`, `contest_podium`) alır; her katılımcıya sonucunu bildiren
bir `contest_result` bildirimi gider. Duyuru ve topluluk etkinliği yönetimi
`/admin/announcements` ve `/admin/events` altındadır.

Notlar:

- Isı haritası sayıları her zaman katkı defterinden yeniden üretilebilir:
  `docker compose exec api python -m app.cli heatmap-rebuild`.
- Bir uzman özgün bir gözlemi onayladığında, kopya kuralının çakışan olarak
  işaretlediği sonraki kopyalar aynı kararla sonuçlandırılır; karar yanıtının
  `duplicate_copies` alanı bunları listeler ve kopyanın ajanda, akış, harita ve
  yarışma kayıtları kalkar.

## Makefile hedefleri

`make` (ya da `make help`) hedefleri listeler.

| Hedef | Açıklama |
| --- | --- |
| `make up` | İmajları derler, tüm yığını arka planda başlatır ve adresleri (API, RabbitMQ, S3 API, RustFS konsolu) yazdırır |
| `make down` | Konteynerleri durdurur ve siler (veri volume'ları korunur) |
| `make logs [s=api]` | Tüm servislerin ya da tek bir servisin loglarını izler |
| `make ps` | Servislerin durumunu ve sağlık bilgisini gösterir |
| `make build` | İmajları derler veya yeniden derler |
| `make restart [s=worker]` | Tüm servisleri ya da birini yeniden başlatır (Celery süreçleri kod değişikliğini böyle alır; API kendini otomatik yeniler) |
| `make migrate` | Migration'ları uygular (`alembic upgrade head`) |
| `make makemigration m="açıklama"` | Model değişikliklerinden migration üretir (`alembic revision --autogenerate`); üretilen dosya gözden geçirilmelidir |
| `make seed` | Tohum verisi yükler; Faz 4'te eklenecek, şu an işlem yapmaz |
| `make test [args="..."]` | Test vhost'unu hazırlar ve test paketini konteynerde çalıştırır |
| `make test-broker` | Compose'daki RabbitMQ'da test vhost'unu (`RABBITMQ_TEST_VHOST`, varsayılan `circuif_test`) ve izinlerini oluşturur; tekrar çalıştırmak zararsızdır |
| `make test-local [args="..."]` | Test paketini host üzerinde `backend/.venv` ile çalıştırır |
| `make lint` | `ruff check` ve `ruff format --check` |
| `make format` | Lint bulgularını otomatik düzeltir ve kodu biçimlendirir |
| `make typecheck` | `mypy app scripts` (strict) |
| `make docs` | `docs/er-diagram.md` dosyasını modellerden ve `docs/templates/er-diagram.md.in` şablonundan yeniden üretir |
| `make docs-check` | Dokümanları kodla karşılaştırır: ER belgesi güncel mi, tablo/sütun ve kısıt adları var mı, FK silme politikaları doğru mu, bağlantılar çalışıyor mu |
| `make shell` | Çalışan `api` konteynerinde kabuk açar |
| `make psql` | Geliştirme veritabanında `psql` açar |
| `make redis-cli` | `redis-cli` açar |
| `make clean CONFIRM=yes` | Konteynerleri **ve tüm veri volume'larını** (veritabanı, broker, nesne depolama) siler |

## Dizin yapısı

```text
.
├── backend/                  # Python arka ucu (FastAPI + Celery)
│   ├── app/
│   │   ├── api/              # Sürümlü API yönlendiricisi (/api/v1) ve sağlık yoklamaları
│   │   ├── core/             # Yapılandırma, DB, ORM, Redis, depolama, güvenlik, hata, log,
│   │   │                     #   sayfalama, yanıt şemaları, eklenti yükleyici, ortak okuma
│   │   │                     #   hız sınırı, aşırı yük koruması; data/: parola engel listesi
│   │   ├── events/           # Olay kataloğu, outbox, relay, abonelikler, tüketici yardımcıları
│   │   ├── modules/          # 13 iş modülü: auth, settings, species, media, observations,
│   │   │                     #   agenda, map, notifications, feed, social, messages, contests,
│   │   │                     #   badges (observations/verification/: hibrit doğrulama hattı;
│   │   │                     #   her tüketici modülde consumers.py)
│   │   ├── workers/          # Celery uygulaması, asenkron çalışma zamanı, heartbeat, relay,
│   │   │                     #   bakım, doğrulama, reconcile ve Faz 3 tüketici görevleri
│   │   │                     #   (projections, heatmap, badge, fanout, contests)
│   │   ├── cli.py            # Operasyon komutları (bootstrap-storage, outbox-requeue,
│   │   │                     #   grant-role, grant-specialty, revoke-specialty,
│   │   │                     #   heatmap-rebuild, contest-finalize)
│   │   ├── main.py           # ASGI uygulama fabrikası
│   │   └── model_registry.py # Tüm modelleri Base.metadata'ya kaydeder
│   ├── alembic/              # Migration ortamı ve sürümleri
│   ├── tests/                # unit/, integration/ (modül başına, e2e/, perf/) ve factories/
│   ├── Dockerfile            # dev ve runtime hedefleri
│   ├── alembic.ini
│   ├── pyproject.toml
│   └── uv.lock
├── docs/                     # Mimari, API ve veri modeli dokümanları
├── infra/postgres/           # PostgreSQL 16 + PostGIS + pgvector imajı ve initdb betiği
├── docker-compose.yml        # Yerel geliştirme yığını
├── Makefile                  # Geliştirici komutları
├── .gitattributes            # Satır sonu kuralları (LF)
└── .env.example              # Ortam değişkenleri ve açıklamaları
```

## Yerel geliştirme

Uygulamayı konteyner dışında, host üzerindeki sanal ortamla çalıştırmak için
[uv](https://docs.astral.sh/uv/) gerekir.

```bash
cd backend
uv sync                       # backend/.venv: çalışma zamanı + geliştirme bağımlılıkları
```

Uygulama yapılandırmayı `CIRCUIF_` önekli ortam değişkenlerinden ve
`backend/` dizininden bakıldığında `../.env` (depo kökündeki `.env`)
dosyasından okur; `.env.example` içindeki `localhost` adresleri bu kullanım
içindir. Konteynerlere ise yalnızca `docker-compose.yml` içindeki
`x-backend-env` listesinde geçen `CIRCUIF_*` değişkenleri aktarılır; `.env`'ye
eklediğiniz başka bir `CIRCUIF_*` ayarı yalnızca host üzerindeki
çalıştırmalarda geçerlidir. Altyapı servislerini compose ile, uygulamayı host
üzerinde çalıştırmak için:

```bash
docker compose up -d postgres redis rabbitmq rustfs
cd backend
.venv/bin/alembic upgrade head
.venv/bin/python -m app.cli bootstrap-storage
.venv/bin/uvicorn app.main:app --reload
.venv/bin/celery -A app.workers.celery_app:celery_app worker -l INFO \
  -Q default,verification,fanout,badges,outbox,maintenance,outbox_relay,heartbeat
.venv/bin/celery -A app.workers.celery_app:celery_app beat -l INFO
```

Her işçi `outbox_relay` ve `heartbeat` kuyruklarını `-Q` listesinde
olmasalar da tüketir; işçiler ve beat aynı `CIRCUIF_BROKER__*` ayarlarıyla
(heartbeat aralığı, görev süre sınırları) çalıştırılmalıdır. İşçi yalnızca
`prefork` (varsayılan) ve `solo` havuzlarıyla çalışır; `threads`, `gevent` ve
`eventlet` desteklenmez. Doğrulama adaptörleri ve rozet kural kaydı işçi
açılışında yüklenir; yüklenemeyen bir yapılandırma (ör. bilinmeyen
`CIRCUIF_VERIFICATION__CLASSIFIER` veya bozuk bir
`CIRCUIF_BADGES__RULE_PLUGINS` girdisi) işçiyi açılışta durdurur. API de akış
puanlayıcısını ve rozet kural kaydını açılışta kurar: kayıtlı bir özelliği
adlandırmayan `CIRCUIF_FEED__WEIGHTS` veya yüklenemeyen bir eklenti API'nin
açılmasını engeller. Bütün kuyrukları tüketen tek bir işçinin `-Q` listesi
`WORKER_QUEUE_NAMES` (`app/workers/celery_app.py`) değeridir; Faz 3
tüketicileri `default`, `fanout`, `badges` ve `maintenance` kuyruklarındadır,
yeni bir kuyruk eklenmedi.

Faz 2 ve Faz 3 ayar grupları (`.env.example` her birini varsayılanı ve
açıklamasıyla listeler):

| Grup | Ne ayarlanır |
| --- | --- |
| `CIRCUIF_SECURITY__*` | Giriş, kayıt ve yenileme hız sınırları, kimlik durumu önbelleğinin ömrü |
| `CIRCUIF_OUTBOX__*` | Relay aralığı, parti boyutu, deneme ve geri çekilme, commit sonrası tetik, saklama süreleri |
| `CIRCUIF_MEDIA__*` | Yükleme hız sınırı, piksel sınırı, en küçük kenar, türev boyutları |
| `CIRCUIF_VERIFICATION__*` | Sınıflandırıcı, dış referans (`mock`, `gbif`, `disabled` veya `paket.modul:Sinif`), içerik denetimi aşamaları, eşikler, kural ağırlıkları, kopya eşikleri, deneme ve geri çekilme |
| `CIRCUIF_HTTP__*`, `CIRCUIF_DATABASE__POOL_TIMEOUT_SECONDS` | Süreç başına eşzamanlı istek sınırı, 503 yanıtlarının `Retry-After` değeri, API sürecinin çöp toplayıcı eşikleri, havuz bekleme süresi |
| `CIRCUIF_GEO__HEATMAP_H3_RESOLUTIONS` | Isı haritası çözünürlükleri ({4, 5, 6} alt kümesi, 5 zorunlu) |
| `CIRCUIF_FEED__*` | Akış sıralama ağırlıkları ve özellik eklentileri, zaman çizelgesi sınırları ve ömürleri, ünlü eşiği, fan-out parti boyutu, anlık görüntü ve yeniden kullanım süreleri, sayfa boyutu |
| `CIRCUIF_MAP__*` | Isı haritası hücre sınırı, harita önbellek süreleri, nokta/küme eşikleri, "burada keşfedilebilir" ve yakındaki son gözlemler, harita ve akış okumalarının ortak hız sınırı |
| `CIRCUIF_CONTESTS__*` | Sonuçlandırma ek süresi, kazanan sayısı, liderlik tablosu önbelleği ve sınırı, bölge alan ve köşe sınırları, yaşam döngüsü aralığı |
| `CIRCUIF_BADGES__*` | Rozet kural eklentileri |
| `CIRCUIF_NOTIFICATIONS__*` | Okunmuş bildirimlerin saklama süresi, yarışma sonuç bildirimlerinin parti boyutu |

Bu ayarlar `docker-compose.yml` içindeki `x-backend-env` listesinde yoktur:
`.env` içinde değiştirildiklerinde yalnızca host üzerindeki çalıştırmaları
etkiler. Konteynerlerde değiştirmek için ilgili satırı `x-backend-env`
listesine ekleyin.

Yönetici komutları (`docker compose exec api python -m app.cli <komut>` veya
`backend/` dizininde `.venv/bin/python -m app.cli <komut>`):

| Komut | Açıklama |
| --- | --- |
| `bootstrap-storage` | Bucket'ları, erişim politikalarını ve yükleme yaşam döngüsü kuralını kurar |
| `outbox-requeue --dead [--event-type TÜR]` | Yayınlanamayıp `dead` olan olayları yeniden kuyruğa alır |
| `grant-role --email E --role user\|expert\|moderator` | Rolü değiştirir; hesabın oturumları biter |
| `grant-specialty --email E --category KOD` | Uzmana bir kategoriyi inceleme yetkisi verir |
| `revoke-specialty --email E --category KOD` | Yetkiyi geri alır |
| `heatmap-rebuild [--batch-size N]` | Isı haritası sayılarını katkı defterinden yeniden hesaplar (çalışan tüketiciyle güvenle birlikte çalışır) |
| `contest-finalize SLUG` | Bitmiş bir yarışmayı ek süreyi beklemeden sonuçlandırır (bitmemişse 4, bilinmeyen slug 3 koduyla çıkar) |

### Testleri host üzerinde çalıştırma

```bash
make test-local                              # cd backend && .venv/bin/pytest
make test-local args='-m "not integration"'  # yalnızca birim testleri (servis gerekmez)
```

Entegrasyon testleri çalışan servisler ister:

- PostgreSQL: adı `_test` ile biten bir test veritabanı (varsayılan
  `circuif_test`) ve `postgis`, `pg_trgm`, `citext`, `vector` eklentileri.
  Compose'daki PostgreSQL bunu ilk açılışta hazırlar. Test paketi şemayı
  migration'larla yeniden kurar ve adı `_test` ile bitmeyen bir veritabanına
  dokunmayı reddeder.
- Redis (db 15).
- RabbitMQ'da `circuif_test` vhost'u ve broker kullanıcısının bu vhost'taki
  izinleri. İşçi çalıştıran testler adı `_test` ile bitmeyen bir vhost'u
  reddeder. Compose'daki RabbitMQ için bir kez `make test-broker` çalıştırın;
  bilgisayarınızda kurulu bir RabbitMQ için:

  ```bash
  rabbitmqctl add_vhost circuif_test
  rabbitmqctl set_permissions -p circuif_test circuif '.*' '.*' '.*'
  ```

Varsayılanlar standart `localhost` portlarıdır; farklı portlar için test
adreslerini kabuk ortamından verin (test paketi bunları `.env`'den okumaz):

```bash
export CIRCUIF_TEST_DATABASE_URL=postgresql+asyncpg://circuif:circuif@localhost:15432/circuif_test
export CIRCUIF_TEST_REDIS_URL=redis://localhost:6379/15
export CIRCUIF_TEST_BROKER_URL=amqp://circuif:circuif@localhost:5672/circuif_test
# İsteğe bağlı: depolama testlerini moto'ya ek olarak gerçek bir S3 sunucusuna
# (ör. compose'daki RustFS) karşı da çalıştırır; testler geçici bucket kullanır.
export CIRCUIF_TEST_S3_ENDPOINT_URL=http://127.0.0.1:9000
```

### Kod kalitesi

```bash
cd backend
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/mypy app scripts
```

Aynı kontroller konteynerde `make lint` ve `make typecheck` ile çalışır.
Model değişikliğinden sonra `make makemigration m="..."` ile migration
üretilir; üretilen dosya gözden geçirilip depoya eklenir. Ardından
`make docs` ER belgesini yeniden üretir, `make docs-check` dokümanların kodla
tutarlı olduğunu doğrular (host üzerinde:
`.venv/bin/python scripts/docs_tool.py er` ve `... check`).

## Nesne depolama notu (RustFS)

Geliştirme yığınının S3 sunucusu [RustFS](https://rustfs.com)'tir (compose
servisi `rustfs`, imaj `rustfs/rustfs:1.0.7`). Seçimin gerekçesi ve
değerlendirilen seçenekler
[ADR-11](docs/architecture.md#adr-11-geliştirme-s3-sunucusu-rustfs)'dedir.
RustFS amd64 ve arm64 için yayımlanır, root olmayan `rustfs` kullanıcısıyla
çalışır ve verisini `rustfs-data` volume'unda tutar; logları
`make logs s=rustfs` ile izlenir.

İmaj `.env` içindeki `S3_IMAGE` değişkeniyle değiştirilebilir. Verilen imaj
kimlik bilgilerini aynı ortam değişkenlerinden (`RUSTFS_ACCESS_KEY`,
`RUSTFS_SECRET_KEY`) okumalı, `/health/ready` sağlık uç noktasını ve sağlık
kontrolü için `curl`'ü içermelidir. Bir sürüm yükseltmesinden önce depolama
testlerini yeni sürüme karşı çalıştırın (`make test`).

Uygulama RustFS'e bağlı değildir: herhangi bir S3 uyumlu depolama (ör. AWS S3,
Cloudflare R2) `CIRCUIF_STORAGE__*` ayarlarıyla kullanılabilir.
`CIRCUIF_STORAGE__PRESIGN_ENDPOINT_URL` istemcilerin S3'e eriştiği adresi,
`CIRCUIF_STORAGE__PUBLIC_BASE_URL` herkese açık görsellerin sunulduğu adresi
(üretimde CDN) belirler.

## Faz durumu

| Faz | Kapsam | Durum |
| --- | --- | --- |
| Faz 1 | Altyapı ve veri modeli: Docker Compose yığını, yapılandırma, veritabanı/Redis/nesne depolama katmanları, güvenlik primitifleri (Argon2id, parola politikası, JWT, refresh token üreteci ve özeti, RBAC, hız sınırlama), hata ve loglarda hassas veri maskeleme, Celery (kuyruklar, DLX, heartbeat), sağlık yoklamaları, 38 tablo ve ilk migration, testler | **Tamamlandı** |
| Faz 2 | Kimlik uç noktaları ve oturum yönetimi (katı refresh rotasyonu, yeniden kullanım tespiti, hız sınırları, rol ve uzmanlık komutları), şema düzeyinde hassas alan koruması, tür ansiklopedisi uç noktaları, medya yükleme ve işleme, gözlem oluşturma ve konum genelleştirme, olay kataloğu ve outbox relay, eklenti mimarili hibrit doğrulama hattı, uzman inceleme, reconcile görevi, uçtan uca testler | **Tamamlandı** |
| Faz 3 | 13. modül `feed` ve altı olay tüketicisi; keşif ajandası ve envanter özeti; `FeedScorer` ile sıralı ana ve keşfet akışı (Redis zaman çizelgeleri, hibrit fan-out, sıralama anlık görüntüsü); katkı defterli ısı haritası (km ızgarası, endemik gizlilik koruyucusu), harita noktaları, "burada keşfedilebilir" ve yakındaki son gözlemler; uygulama içi bildirimler; rozet kural motoru ve varsayılan katalog; yarışmalar, canlı liderlik tablosu, duyurular ve topluluk etkinlikleri ile moderatör uç noktaları; uzman onayında kopyaların sonuçlandırılması; aşırı yük koruması; migration 0004; uçtan uca, gecikme ve 500 kullanıcılı yük testleri | **Tamamlandı** |
| Faz 4 | Takip, paylaşım ve etkileşim uç noktaları, mesajlaşma, ayarlar, hesap yönetimi ve KVKK hesap silme, yardım, tohum verisi, ansiklopedi yönetimi | Planlandı |
| Faz 5 | Flutter mobil istemci (Prism & Caustics tasarım teması) ve uzman paneli, yük ve dayanıklılık testleri, üretim dağıtımı | Planlandı |

Ayrıntılı yol haritası: [docs/architecture.md](docs/architecture.md#11-faz-yol-haritası).

## Dokümantasyon

- [Mimari dokümanı](docs/architecture.md): seçilen mimari ve gerekçesi, kalite
  nitelikleri eşlemesi, modül sınırları, çalışma zamanı görünümü, gözlem ve
  doğrulama akışı, akış, harita, ajanda, bildirim, rozet ve yarışma
  tasarımları, olay teslim semantiği, konum gizliliği, güvenlik, performans
  ve ölçülen değerler, mimari karar kayıtları
- [API referansı](docs/api.md): uç noktalar (istek, yanıt, hata kodları,
  sayfalama, hız sınırları), Celery görevleri, alan olayları kataloğu ve
  operasyon komutları
- [Veri modeli ve ER diyagramları](docs/er-diagram.md): alan diyagramları, tablo
  kataloğu, FK silme politikası, kısıtlar ve indeksler, başlangıç verisi
  (kategoriler ve varsayılan rozet kataloğu)
- [`.env.example`](.env.example): tüm ortam değişkenleri ve açıklamaları
