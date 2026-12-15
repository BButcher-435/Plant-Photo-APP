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

> **Durum:** Faz 1 (altyapı ve veri modeli) tamamlandı. API şu anda yalnızca
> sağlık yoklamalarını ve OpenAPI dokümanını sunar; özellik uç noktaları
> sonraki fazlarda eklenecektir (bkz. [Faz durumu](#faz-durumu)).

## İçindekiler

- [Özellikler](#özellikler)
- [Mimari özet](#mimari-özet)
- [Teknoloji yığını](#teknoloji-yığını)
- [Hızlı başlangıç](#hızlı-başlangıç)
- [Makefile hedefleri](#makefile-hedefleri)
- [Dizin yapısı](#dizin-yapısı)
- [Yerel geliştirme](#yerel-geliştirme)
- [Nesne depolama notu (RustFS)](#nesne-depolama-notu-rustfs)
- [Faz durumu](#faz-durumu)
- [Dokümantasyon](#dokümantasyon)

## Özellikler

Fonksiyonel gereksinimler (proje önerisi). Tüm gereksinimlerin veri modeli
Faz 1'de hazırdır; son sütun özelliğin uygulanacağı fazı gösterir.

| Kod | Özellik | Öncelik | Faz |
| --- | --- | --- | --- |
| FG-1 | Kayıt, giriş ve profil yönetimi | Yüksek | 2 |
| FG-2 | Fotoğraf, GPS koordinatı ve zaman bilgisiyle gözlem oluşturma | Yüksek | 2 |
| FG-3 | Hibrit doğrulama: görsel tanıma, dış referans, bölge uyumu, tekrar tespiti; gerektiğinde uzman/topluluk onayı | Yüksek | 2 |
| FG-4 | Doğrulanan gözlemin keşif ajandasına eklenmesi ve takipçi akışında gösterilmesi | Yüksek | 3 (ajanda), 4 (akış) |
| FG-5 | Haritada genel gözlemler için nokta, koruma altındaki endemik türler için km bazlı ısı haritası | Yüksek | 3 |
| FG-6 | Takip, fotoğraf/yazı paylaşımı, beğeni, yorum ve kaydetme | Orta | 4 |
| FG-7 | Duyurular, yarışmalar ve geçmiş etkinlikler | Orta | 4 |
| FG-8 | Tür sayısına ve yarışma sonuçlarına göre otomatik rozetler | Orta | 4 |
| FG-9 | Kullanıcılar arası mesajlaşma | Orta | 4 |
| FG-10 | Gizlilik ve konum hassasiyeti ayarları, hesap yönetimi, yardım ve kaydedilenler | Düşük | 4 |

Kapsam dışı: uygulama içi ticari satış, canlı video yayını ve üçüncü taraf
uygulamalara açık genel API.

## Mimari özet

- **Modüler monolit + olay güdümlü transactional outbox:** Tek kod tabanı ve
  tek imaj; API, Celery işçisi ve Celery beat ayrı süreçler olarak çalışır.
  İş mantığı kendi tablolarının sahibi olan 12 modüle bölünmüştür; modüller
  arası yan etkiler, durum değişikliğiyle aynı işlemde `outbox_events`
  tablosuna yazılan ve RabbitMQ üzerinden dağıtılan idempotent olaylarla
  tetiklenir (relay ve tüketiciler Faz 2–4).
- **Konum gizliliği:** Ham GPS noktası ve yüksekliği `deferred + raiseload`
  korumalı hassas sütunlardadır; herkese açık konum sunucuda H3 altıgen
  ızgarasıyla genelleştirilir (hassas türlerde çözünürlük en fazla 6 ≈ 36 km²,
  kullanıcı tercihinde 7 ≈ 5 km²). Hassas bir gözlemin kesin konumla ya da daha
  ince bir hücreyle saklanmasını veritabanı kısıtları engeller. Uzman paneli
  hassas türlerde ham konumu görmez; yalnızca H3 hücresini, bölge uyumu
  sonucunu ve uzaklığını görür.
- **Fotoğraflar:** Orijinaller özel bucket'tadır ve istemcinin yazdığı
  yükleme, kontrol edilmeden önce sunucunun değişmez bir kopyasına taşınır.
  EXIF'i temizlenmiş türevler herkese açık içerikte public bucket'a (CDN
  kaynağı), mesajlarda ve takipçilere özel/gizli içerikte özel bucket'a gider
  ve kısa ömürlü imzalı URL'lerle sunulur.
- **Hesap silme (KVKK):** Hesap anonimleştirilir; kullanıcı satırı kişisel
  verisi temizlenmiş bir tombstone olarak kalır, profil ve sosyal veri
  silinir, doğrulanmamış gözlemler silinir, doğrulanmış gözlemler anonim
  olarak envanterde korunur (tablo tablo eylemler ADR-04'te).

Ayrıntılar: [docs/architecture.md](docs/architecture.md) ve
[docs/er-diagram.md](docs/er-diagram.md).

## Teknoloji yığını

| Alan | Teknoloji |
| --- | --- |
| Dil ve web çatısı | Python 3.12 (en az 3.11), FastAPI, Pydantic v2, uvicorn |
| Veritabanı | PostgreSQL 16 + PostGIS + pgvector (`pg_trgm`, `citext` eklentileriyle) |
| Veri erişimi | SQLAlchemy 2 (async) + asyncpg, GeoAlchemy2, Alembic |
| Önbellek | Redis 7 (önbellek, hız sınırlama, token denylist) |
| Arka plan işleri | Celery 5; broker RabbitMQ, sonuç deposu Redis |
| Nesne depolama | S3 uyumlu (geliştirmede RustFS), aioboto3 |
| Konumsal | H3, Shapely |
| Güvenlik | Argon2id (argon2-cffi), JWT (PyJWT), NIST SP 800-63B parola politikası |
| Görüntü işleme | Pillow, pillow-heif (HEIC), ImageHash |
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
│   │   ├── api/              # Modüllere ait olmayan uç noktalar (sağlık yoklamaları)
│   │   ├── core/             # Yapılandırma, DB, ORM, Redis, depolama, güvenlik, hata, log;
│   │   │                     #   data/: parola engel listesi
│   │   ├── events/           # Transactional outbox ve idempotency modelleri
│   │   ├── modules/          # 12 iş modülü: auth, settings, species, media, observations,
│   │   │                     #   agenda, map, notifications, social, messages, contests, badges
│   │   ├── workers/          # Celery uygulaması, temel görev sınıfı ve heartbeat
│   │   ├── cli.py            # Operasyon komutları (bootstrap-storage)
│   │   ├── main.py           # ASGI uygulama fabrikası
│   │   └── model_registry.py # Tüm modelleri Base.metadata'ya kaydeder
│   ├── alembic/              # Migration ortamı ve sürümleri
│   ├── tests/                # unit/ ve integration/ (db, infra, workers)
│   ├── Dockerfile            # dev ve runtime hedefleri
│   ├── alembic.ini
│   ├── pyproject.toml
│   └── uv.lock
├── docs/                     # Mimari ve veri modeli dokümanları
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
  -Q default,verification,fanout,badges,outbox,maintenance,heartbeat
.venv/bin/celery -A app.workers.celery_app:celery_app beat -l INFO
```

Her işçi `heartbeat` kuyruğunu `-Q` listesinde olmasa da tüketir; işçiler ve
beat aynı `CIRCUIF_BROKER__*` ayarlarıyla (heartbeat aralığı, görev süre
sınırları) çalıştırılmalıdır.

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
| Faz 2 | Kimlik uç noktaları ve oturum yönetimi, şema düzeyinde hassas alan koruması, medya yükleme ve işleme, gözlem oluşturma ve konum genelleştirme, outbox relay, hibrit doğrulama hattı, uzman inceleme | Planlandı |
| Faz 3 | Keşif ajandası, harita noktaları ve ısı haritası, doğrulama bildirimleri | Planlandı |
| Faz 4 | Takip ve takipçi akışı, paylaşım ve etkileşim, duyuru/yarışma/etkinlikler, rozetler, mesajlaşma, ayarlar, hesap yönetimi ve KVKK hesap silme, yardım, tohum verisi | Planlandı |
| Faz 5 | Flutter mobil istemci (Prism & Caustics tasarım teması) ve uzman paneli, yük ve dayanıklılık testleri, üretim dağıtımı | Planlandı |

Ayrıntılı yol haritası: [docs/architecture.md](docs/architecture.md#11-faz-yol-haritası).

## Dokümantasyon

- [Mimari dokümanı](docs/architecture.md): seçilen mimari ve gerekçesi, kalite
  nitelikleri eşlemesi, modül sınırları, çalışma zamanı görünümü, olay akışı,
  konum gizliliği, güvenlik, performans, mimari karar kayıtları
- [Veri modeli ve ER diyagramları](docs/er-diagram.md): alan diyagramları, tablo
  kataloğu, FK silme politikası, kısıtlar ve indeksler
- [`.env.example`](.env.example): tüm ortam değişkenleri ve açıklamaları
