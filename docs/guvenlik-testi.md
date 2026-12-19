# Güvenlik testi raporu

Bu rapor Circuif'in Faz 5 güvenlik turunu anlatır: neyin, nasıl test
edildiğini, bulguları, düzeltmeleri ve testleri, tasarım gereği kabul edilen
davranışları, üretim için kalan riskleri ve testlerin yeniden nasıl
çalıştırılacağını. Tur `faz-5` dalında `d7603fb` işleminin üzerinde
yapıldı (2026-12-18). Kaynak her zaman koddur ve testlerdir; burada geçen
sayılar testlerin kendisinden alınmıştır, test değiştikçe değişir.

İçindekiler:

1. [Kapsam](#1-kapsam)
2. [Yöntem](#2-yöntem)
3. [Sonuçlar](#3-sonuçlar)
4. [Düzeltmeler ve testleri](#4-düzeltmeler-ve-testleri)
5. [Tasarım gereği davranışlar](#5-tasarım-gereği-davranışlar)
6. [Kalan riskler ve üretim önerileri](#6-kalan-riskler-ve-üretim-önerileri)
7. [OWASP API Security Top 10 (2023) eşlemesi](#7-owasp-api-security-top-10-2023-eşlemesi)
8. [OWASP MASVS eşlemesi (mobil)](#8-owasp-masvs-eşlemesi-mobil)
9. [Testleri yeniden çalıştırma](#9-testleri-yeniden-çalıştırma)

## 1. Kapsam

Tur bütün fazların ürününü kapsar, yalnızca Faz 5'te eklenenleri değil.

**Backend (Faz 1-4 ve Faz 5 değişiklikleri):**

- OpenAPI belgesindeki 148 HTTP işleminin tamamı
  ([docs/openapi.json](openapi.json)): kimlik, gözlem, doğrulama ve inceleme,
  medya, tür ansiklopedisi, harita, akış, ajanda, bildirimler, rozetler,
  yarışmalar, duyurular ve etkinlikler, sosyal grafik, gönderiler ve
  yorumlar, şikâyetler ve moderasyon, doğrudan mesajlar, ayarlar, hesap
  yaşam döngüsü, destek talepleri ve yönetim uç noktaları.
- Doğrudan mesaj WebSocket'i (`/api/v1/messages/ws`).
- Medya hattı: presigned POST formu, nesne deposu (RustFS, S3 uyumlu),
  fotoğraf çözme ve türev üretimi.
- Oturum: JWT access token'ları, refresh token aileleri, `token_version`,
  dondurma, yasaklama ve silme.
- HTTP katmanı: güvenlik başlıkları, CORS, hata gövdeleri, gövde boyutu
  sınırı, aşırı yük davranışı.
- Üretim yapılandırması (`Settings`), bağımlılıklar (`uv.lock`) ve üçüncü
  taraf yanıtlarının işlenmesi (GBIF).

**Mobil (Flutter, Android):** Android bildirimi (dışa açık bileşenler, yedek
ve cihazdan cihaza aktarım, açık metin trafiği), güvenli depolama, oturum ve
yenileme yarışı, çıkışta durumun temizlenmesi, günlükler, şifre alanları,
bağlantı açma, release yapısında https zorunluluğu, engelleme veya gizli
profil sonrası eski verinin gösterilmesi, moderatör paneli (rol kapısı ve
güvenli önizleme) ve paket sürümleri.

**Kapsam dışı:** canlı bir üretim ortamına sızma testi, TLS'i sonlandıran
ters vekil, CDN ve yedekleme altyapısı (bunlar henüz kurulmadı; öneriler
[bölüm 6](#6-kalan-riskler-ve-üretim-önerileri)'da), iOS yapısı, sosyal
mühendislik.

## 2. Yöntem

Çalışma altı pakete bölündü; her bulgunun kimliği paketini gösterir:
`AUTHZ` (yetkilendirme ve gizlilik matrisi), `S-INPUT` (girdi, statik analiz,
bağımlılıklar), `SMW` (medya ve WebSocket), `SSH` (oturum ve HTTP), `MOD`
(mobil moderatör paneli), `MH` (mobil güvenlik ve sağlamlık). Ardından
bağımsız bir inceleme paketlerin değişikliklerini düşmanca gözden geçirdi:
backend (`SRB`), OWASP kapsam eleştirisi (`SEC-CRIT`) ve mobil
(`MOB-SEC`). Her inceleme bulgusu önce kod okunarak ve test çalıştırılarak
çürütülmeye çalışıldı; hiçbiri çürütülemedi ve hepsi düzeltildi. Her
düzeltmenin testinin, düzeltme geri alınınca kırıldığı ayrı bir kopyada
denendi.

Testler gerçek servislere karşı çalışır: PostgreSQL (PostGIS), Redis,
RabbitMQ ve RustFS; WebSocket'in bir kısmı gerçek bir uvicorn sürecine
karşı. Her test paketi kendi veritabanını, vhost'unu ve Redis veritabanını
kullanır.

### 2.1 OpenAPI üzerinden yetkilendirme ve gizlilik matrisi

İşlem listesi uygulamanın kendi ürettiği OpenAPI belgesinden alınır ve
commit edilmiş [docs/openapi.json](openapi.json) ile birebir karşılaştırılır
([matrix.py](../backend/tests/integration/security/matrix.py)). Yeni bir
işlem, test değişmeden matrise girer; yeni bir herkese açık, isteğe bağlı
kimlikli veya yetkili işlem gözden geçirilip sabit listelere eklenene kadar
testleri kırar.

| Boyut | Kapsam | Vaka sayısı |
| --- | --- | --- |
| İşlemler | 148 işlem: 111 token zorunlu, 24 token isteğe bağlı, 13 herkese açık; 70 `GET`, 41 istek gövdeli | 148 |
| Kimlik doğrulama | Token zorunlu her işlem token yokken 401 `authentication_required`; token taşıyabilen her işlem 10 kullanılamaz token türüne (Basic şema, boş Bearer, JWT olmayan değer, iki token, 4096 bayttan uzun token, `alg=none`, yanlış imza, süresi dolmuş, başka `aud`, başka `iss`) 401 `invalid_token`; 6 etkin olmayan hesap durumuna (bilinmeyen, silinmiş, yasaklı, dondurulmuş kullanıcı, artırılmış `token_version`, değişmiş rol) 401 `token_revoked`; herkese açık ve isteğe bağlı işlemler anonim çağırana açık | 111 + 1350 + 810 + 37 |
| Roller (RBAC) | `ROLE_PERMISSIONS` = [mimari 8.4](architecture.md#84-yetkilendirme-rbac) tablosu; 148 işlemin her birinin bağımlılık ağacında doğru `require_<izin>` (ve başka hiçbir izin) olduğu; `/admin` ve `/review` altındaki 40 işlem × 3 rol (user, expert, moderator); düz kullanıcı yönetim dışındaki 95 kimlikli işlemde izin hatası almıyor | 148 + 120 + 95 |
| Sahiplik (IDOR) | B kullanıcısı A'nın nesnelerine: yolunda sahipli kimlik olan 31 işlem (gözlem, gönderi, yorum, konuşma, mesaj, bildirim, destek talebi, kaydedilen, taslak yarışma ve etkinlik); her çağrıdan sonra bütün uygulama tablolarının satır metni değişmemiş olmalı; başka konuşmanın mesaj kimliği; gövdede taşınan kimlikler (A'nın yüklemesi B'nin gözleminde, gönderisinde, mesajında ve avatarında; A'nın özel gözlemi mesaj kartında; başka gönderinin yorumu üst yorum olarak; görünmeyen gönderiye şikâyet); kimlik almayan 30'dan fazla okuma | 31 + 1 + 7 + 30+ |
| Konum gizliliği | 70 `GET` işleminin hepsi 4 çağıranla (kabul edilmiş takipçi, anonim, uzman, moderatör) hassas türün gözlem, ajanda, gönderi, yorum, gelen kutusu, senkronizasyon, şikâyet ve inceleme kimlikleriyle; ham nokta, rakım, EXIF işareti, orijinal anahtar veya çözünürlük 6'dan ince H3 hücresi hiçbir yanıtta yok; 14 kritik okuma 200 dönmeli ve gövdesinde gözlem bulunmalı; moderatör 4 şikâyet ayrıntısının hepsini okur; bir kontrol testi denetimin sızıntıyı yakaladığını gösterir | 280 + 4 |
| Engelleme ve gizli profil | 70 `GET` işleminin hepsi 4 çağıranla (kontrol olarak engelsiz bir yabancı, A'nın engellediği, A'yı engelleyen, A'nın profili gizliyken takip etmeyen); A'nın nesnesini yolunda taşıyan okuma 403/404, diğer her yanıtta A'nın kimliği yok; tasarım gereği gösterilenler sabit listede | 280 |

### 2.2 Girdi, oturum ve taşıma testleri

- **JWT:** gelecekteki `iat`, liste biçiminde `aud`, `kid`/`jku` başlık
  ipuçları ([test_token_claims.py](../backend/tests/unit/security/test_token_claims.py));
  `alg=none`, başka HMAC algoritmaları, eksik talepler, `iss`/`aud`/`exp`/`nbf`
  önceki fazların testlerinde.
- **Oturum:** refresh token yeniden kullanımında aile iptali, eşzamanlı
  yeniden kullanım, parola değişikliğinde, dondurma, yasaklama ve
  tüm oturumlardan çıkışta `token_version` ile geçersizleşme, giriş, kayıt ve
  yenileme hız sınırları, giriş ve yeniden etkinleştirmede kullanıcı
  numaralandırması (yanıt gövdesi ve zamanlama sınıfı)
  ([test_session_and_cursors.py](../backend/tests/integration/security/test_session_and_cursors.py)
  ve `tests/integration/auth`).
- **Girdi:** 41 istek gövdesinin hepsi bilinmeyen alanı reddeder
  (`additionalProperties: false`,
  [test_request_bodies.py](../backend/tests/unit/security/test_request_bodies.py));
  kayıtta rol, durum, `token_version`, kimlik ve sayaç alanları 422;
  eşlenmemiş Unicode vekilleri, 200 000 seviye iç içe JSON, bozuk JSON, 1 MiB
  üstü gövde (uzunluklu ve chunked)
  ([test_input_hardening.py](../backend/tests/integration/security/test_input_hardening.py));
  imzalı imlecin değiştirilmesi, başka listede ve başka kullanıcıda
  kullanılması; rozet ikon anahtarında yol aşımı
  ([test_key_traversal.py](../backend/tests/unit/security/test_key_traversal.py)).
- **Medya** (41 test,
  [test_media_hardening.py](../backend/tests/integration/security/test_media_hardening.py)):
  presigned POST politikası (anahtar, tür, boyut, süre) ve gerçek sunucunun
  politika dışı 7 formu ve süresi dolmuş formu reddetmesi; bildirilen türle
  uyuşmayan 9 gövde; 5 dev boyutlu başlık; 4 biçim × 5 amaç/görünürlükte
  EXIF, XMP, ICC ve sona eklenmiş yük taşıyan polyglot dosyaların türevleri
  (baytlar nesne deposundan okunur); orijinallerin anonim okunamaması.
- **WebSocket** (16 test,
  [test_ws_hardening.py](../backend/tests/integration/security/test_ws_hardening.py)):
  12 kullanılamaz token durumu, yasaklama ve silmede açık soketin kapanması,
  kullanıcılar arası teslim yalıtımı, büyük ve ikili çerçeveler, gerçek
  uvicorn'da `--ws-max-size` ve sıkıştırma bombası.
- **HTTP:** güvenlik başlıkları (beklenmeyen 500, 413, 503 ve CORS ön
  kontrolü dahil), üretimde https olmayan istemci adreslerinin reddi,
  üretimde `/docs` ve `/openapi.json` kapalı, hata gövdesinde iz (traceback)
  veya SQL yok, aşırı yükte gövde okunmadan 503
  ([test_security_headers.py](../backend/tests/unit/security/test_security_headers.py),
  [test_production_https.py](../backend/tests/unit/security/test_production_https.py),
  [test_middleware_order.py](../backend/tests/unit/security/test_middleware_order.py)).

### 2.3 Statik analiz

| Araç | Sürüm | Sonuç |
| --- | --- | --- |
| bandit (`uvx bandit -r app`) | 1.9.4 | 43 düşük önemli sonuç (36 B101 `assert`, 5 B105 parola benzeri dize, 2 B311 rastgele sayı), orta ve yüksek önemli yok; her biri gerekçelendirildi (S-INPUT-3) |
| ruff, güvenlik kuralları (`S`) dahil | 0.17.7 | Proje yapılandırmasıyla temiz (`S` kuralları `pyproject.toml`'da zaten açık) |
| mypy (`--strict`, `app` ve `scripts`) | 2.4.1 | 207 kaynak dosyada sorun yok |
| `flutter analyze` (mobil) | Flutter 3.50 (Dart 3.14) | 0 sorun |

### 2.4 Bağımlılık denetimi

- **Backend:** `uv export --frozen --no-hashes` ile kilit dosyasından
  çıkarılan 149 paket pip-audit 2.10.1 ile tarandı. İlk tarama orjson
  3.13.0'da düzeltmesi olmayan dört açık buldu (PYSEC-2026-4403, -4404,
  -4405, -4406); orjson projeden çıkarıldı (S-INPUT-1). Son tarama: bilinen
  açık yok. Başka hiçbir paketin sürümü değişmedi.
- **Mobil:** `flutter pub outdated`: güvenlik düzeltmesi içeren yama veya
  küçük sürüm yok, paket değiştirilmedi (MH-14).

### 2.5 Mobil inceleme

Kod incelemesi ve testlerle: Android bildirimi ve `data_extraction_rules.xml`,
`flutter_secure_storage` seçenekleri, bütün günlük çağrıları, şifre alanları,
pano ve WebView kullanımı, bağlantı açan bütün yerler, release yapısında
sunucu adresi denetimi, `sessionGenerationProvider` ile sıfırlanan
sağlayıcılar, paralel 401'lerde ve çıkış sırasında yenileme yarışı, 404 sonrası
eski veri, moderatör panelinin rol kapısı ve önizlemesi. Sonuçlar
[mobile/ILERLEME.md](../mobile/ILERLEME.md) dosyasının "İyileştirme: mobil
güvenlik ve sağlamlık", "İyileştirme: moderatör paneli" ve "Güvenlik turu:
son durum" bölümlerindedir. Mobil kapılar: `flutter analyze` 0 sorun,
`flutter test` 631 geçti, `check_forbidden` temiz; sahte modda ve gerçek
sunucuda entegrasyon testleri geçti.

## 3. Sonuçlar

65 bulgu: **24 düzeltildi**, **37 tasarım gereği**, **4 açık**. Kritik
bulgu yok; en yüksek önemli bulgu bağımlılıktaki bellek güvenliği açığıdır
(S-INPUT-1, düzeltildi). Açık kalan dördü düşük veya bilgi düzeyindedir ve
[bölüm 6](#6-kalan-riskler-ve-üretim-önerileri)'da ele alınır. İki
inceleyicinin aynı sorunu bildirdiği bulgular ve sonraki paketin kapattığı
bulgular tek satırda birleştirildi.

Önem: kritik, yüksek, orta, düşük, bilgi. Bağımsız incelemenin "major"
derecesi orta, "minor" derecesi düşük olarak yazıldı.

| ID | Önem | Kategori | Yer | Açıklama | Durum |
| --- | --- | --- | --- | --- | --- |
| AUTHZ-1 | bilgi | kimlik doğrulama | token taşıyabilen 135 işlem | Kullanılamaz her token 401 alır; geçersiz token hiçbir zaman anonim isteğe dönüşmez | tasarım gereği |
| AUTHZ-2 | bilgi | herkese açık yüzey | 13 herkese açık ve 24 isteğe bağlı işlem | Tokensız işlemler herkese açık okumalar ile giriş ve kayıttır; hiçbiri `/admin`, `/review`, `/me` veya `/account` altında değil | tasarım gereği |
| AUTHZ-3 | bilgi | RBAC | `/admin` ve `/review` altında 40 işlem | Uzman ve moderatör izinleri ayrık; her rol izni olmayan işlemde 403 `permission_denied` alır | tasarım gereği |
| AUTHZ-4 | bilgi | IDOR | 31 yol kimlikli işlem ve gövde kimlikleri | Başkasının nesnesi okunamaz ve değiştirilemez, hiçbir satır değişmez | tasarım gereği |
| AUTHZ-5 | bilgi | IDOR | `DELETE /posts/{post_id}/like`, `/bookmark` | Görünmeyen gönderide de 204 döner; yalnız çağıranın kendi satırını siler | tasarım gereği |
| AUTHZ-6 | bilgi | gizlilik | 70 `GET` işlemi | Hassas türün ham noktası, rakımı, EXIF'i veya ince hücresi hiçbir yanıtta yok | tasarım gereği |
| S-INPUT-1 | yüksek | bağımlılık açığı | orjson 3.13.0 (11 uygulama dosyası) | Düzeltmesi olmayan bellek taşması ve anahtar karışması açıkları; kullanıcı metni kütüphaneye ulaşıyordu | düzeltildi |
| S-INPUT-2 | orta | kaynak tüketimi | bütün HTTP uç noktaları | Gövde boyutu sınırı yoktu; tek istek süreç belleğini doldurabilirdi | düzeltildi |
| S-INPUT-3 | bilgi | statik analiz | `backend/app` | bandit'in 43 düşük önemli sonucu gerekçelendirildi | tasarım gereği |
| S-INPUT-4 | bilgi | oturum | `AccessTokenCodec.decode` | Gelecekteki `iat`, liste `aud`, `kid`/`jku` reddediliyor veya yok sayılıyor | tasarım gereği |
| S-INPUT-5 | bilgi | toplu atama | 41 istek gövdesi | Bilinmeyen alan 422; rol, durum ve sayaçlar gövdeyle atanamaz | tasarım gereği |
| S-INPUT-6 | bilgi | girdi | kayıt ve giriş | Vekil karakterler, derin ve bozuk JSON 4xx; gövdede iz veya SQL yok | tasarım gereği |
| S-INPUT-7 | bilgi | enjeksiyon | tür adı araması | Tek `LIKE` sorgusu `autoescape` ile korumalı; kullanıcı girdisinden ham SQL yok | tasarım gereği |
| S-INPUT-8 | bilgi | yapılandırma | `create_app`, `Settings` | Üretimde belge sayfaları kapalı, `*` CORS ve geliştirme sırları reddedilir | tasarım gereği |
| S-INPUT-9 / SSH-1 | düşük | HTTP başlıkları | bütün yanıtlar | `nosniff`, `Referrer-Policy`, `X-Frame-Options`, CSP ve HSTS yoktu | düzeltildi |
| S-INPUT-10 / SSH-2 | düşük | taşıma | `Settings._reject_insecure_defaults` | Staging ve üretim https olmayan istemci adreslerini kabul ediyordu | düzeltildi |
| SSH-3 | düşük | yol aşımı | `POST`, `PATCH /admin/badges` (`icon_key`) | `../` ve `./` parçalı anahtarlar önek denetimini geçiyordu | düzeltildi |
| SSH-4 | bilgi | numaralandırma | `POST /auth/reactivate` | Bilinmeyen e-posta ve yanlış parola bayt bayt aynı 401 | tasarım gereği |
| SSH-5 | bilgi | numaralandırma | `POST /auth/register` | Kayıtlı e-postada 409 `email_taken`; IP başına saatte 5 kayıt | tasarım gereği |
| SSH-6 | bilgi | imleç | sayfalanan listeler | İmleç listeye bağlı; başka kullanıcı yalnız kendi görünürlüğünde konumlanır | tasarım gereği |
| SSH-7 | bilgi | oturum | `/auth`, `/account`, dondurma, yasaklama | Yeniden kullanım tespiti, aile iptali, `token_version`, hız sınırları mevcut testlerle doğrulandı | tasarım gereği |
| SSH-8 | bilgi | başlık enjeksiyonu | `X-Request-ID` | Yanıta yansıyan tek istemci değeri kalıpla denetleniyor | tasarım gereği |
| SSH-9 | bilgi | yol aşımı | yardım içeriği, medya anahtarları | İstemcinin gönderdiği başka anahtar veya dosya adı yok | tasarım gereği |
| SMW-1 | bilgi | medya | `POST /media/uploads` | Form tek anahtara, türe, boyut aralığına ve süreye bağlı; sunucu dışındakini reddediyor | tasarım gereği |
| SMW-2 | bilgi | medya | `decode_image` | Bildirilen türde olmayan gövde depolanmadan reddediliyor | tasarım gereği |
| SMW-3 | bilgi | medya | `media.max_image_pixels` | Dev boyutlar piksel çözülmeden reddediliyor | tasarım gereği |
| SMW-4 | bilgi | medya | türev üretimi | Türevler yalın WebP; EXIF, XMP, ICC veya ek yük taşımıyor | tasarım gereği |
| SMW-5 | bilgi | medya | orijinaller kovası | Orijinaller anonim okunamaz; public kovada yalnız türevler | tasarım gereği |
| SMW-6 | bilgi | WebSocket | `hello` | 12 kullanılamaz token durumu 4401 ile kapanıyor; URL ve alt protokoldeki token yok sayılıyor | tasarım gereği |
| SMW-7 | bilgi | WebSocket | yasaklama, silme | Açık soket bir heartbeat içinde 4401 `token_revoked` ile kapanıyor | tasarım gereği |
| SMW-8 | bilgi | WebSocket | teslim | Soket yalnız kullanıcının kendi senkronizasyon günlüğünü taşıyor | tasarım gereği |
| SMW-9 | bilgi | WebSocket | çerçeve sınırları | `--ws-max-size` üstü 1009, uygulama sınırı üstü 1009, ikili çerçeve 1003 | tasarım gereği |
| SMW-10 | bilgi | WebSocket | uvicorn `--ws-per-message-deflate` | Bağlam devralmalı sıkıştırma kuramsal bir yan kanal (CRIME benzeri) | açık |
| MOD-1 | düşük | API eksiği | `POST /admin/users/{user_id}/ban`, `/unban` | Doğrudan yasaklamada gerekçe alanı yok | açık |
| MOD-2 | bilgi | API eksiği | `/admin/users` | Yasaklı hesapların listesi yok | açık |
| MOD-3 | bilgi | gizlilik | `GET /admin/reports/{report_id}` | Gözlem önizlemesi yalnız herkese açık konum gösterimini taşıyor; uygulama sayı da göstermiyor | tasarım gereği |
| MOD-4 | bilgi | yetkilendirme | mobil yönlendirici | İstemci rol kapısı yalnız deneyim içindir; asıl denetim sunucuda | tasarım gereği |
| MOD-5 | bilgi | ortam | gerçek sunucu | Paket sırasında gerçek sunucu kapalıydı; moderatör testi son turda gerçek sunucuda çalıştırıldı | düzeltildi |
| MH-1 | orta | eski veri | Ajanda ve Gönderiler sekmeleri | 404 sonrası (engelleme, gizli profil) eski kayıtlar ekranda kalıyordu | düzeltildi |
| MH-2 | orta | eski veri | S13 profil ekranı | 404 alan yeniden yüklemede eski profil gösteriliyordu | düzeltildi |
| MH-3 | düşük | sağlamlık | gönderi kartları | Süresi dolmuş imzalı görsel kırık görünüyordu | düzeltildi |
| MH-4 | orta | oturum | `SessionController` | Oturum kapandıktan sonra gelen yenileme yanıtı jetonu depoya geri yazıyordu | düzeltildi |
| MH-5 | düşük | oturum | `SessionController.authorized` | Paralel 401'lerde yenileme iki kez yapılıyordu | düzeltildi |
| MH-6 | orta | Android yedek | `AndroidManifest.xml` | Android 12+ cihazdan cihaza aktarım kapalı değildi | düzeltildi |
| MH-7 | bilgi | Android bildirimi | `AndroidManifest.xml` | Yalnız LAUNCHER dışa açık; derin bağlantı yok; release'te açık metin yok | tasarım gereği |
| MH-8 | bilgi | depolama | `token_store.dart` | Yalnız refresh token kalıcı; AES-GCM ve Keystore | tasarım gereği |
| MH-9 | bilgi | günlükler | `app_logger.dart` | Release'te günlük yok; token, e-posta ve koordinat günlüğe yazılmıyor | tasarım gereği |
| MH-10 | bilgi | hassas girdi | şifre alanları | Gizli, öneri ve otomatik düzeltme kapalı; pano ve WebView yok | tasarım gereği |
| MH-11 | bilgi | bağlantı açma | duyuru, tür, harita | Yalnız https bağlantıları ve kullanıcı dokunuşuyla dış tarayıcıda | tasarım gereği |
| MH-12 | bilgi | taşıma | `env.dart` | Release yapısı https olmayan sunucu adresini reddediyor | tasarım gereği |
| MH-13 | bilgi | çıkış | `sessionGenerationProvider` | Kullanıcı verisi tutan sağlayıcılar çıkışta sıfırlanıyor | tasarım gereği |
| MH-14 | bilgi | bağımlılıklar | `pubspec.lock` | Güvenlik düzeltmesi içeren güncelleme yok | tasarım gereği |
| MH-15 | düşük | sağlamlık | ajanda satırları, kayıtlı türler | Görsel hatasında yeniden isteme yok; bellek içi görsel önbelleği çıkışta temizlenmiyor | açık |
| SRB-1 | orta | test kapsamı | `test_role_matrix.py` | Rota izin denetimi hiçbir rotayı gezmiyordu (FastAPI rotaları tembel ekliyor); yanlış moderatör izni yakalanmıyordu | düzeltildi |
| SRB-2 / SEC-CRIT-2 | düşük | kaynak tüketimi | `app/main.py` | Gövde sınırı yük atıcının dışındaydı; dolu süreç chunked gövdeyi 1 MiB'a kadar okuyup sonra 503 veriyordu | düzeltildi |
| SRB-3 | düşük | test kapsamı | `test_privacy_sweep.py` | Ajanda ve senkronizasyon okumaları gözlemi içermiyordu; moderatör hiçbir şikâyet ayrıntısı okumuyordu | düzeltildi |
| SRB-4 | düşük | yapılandırma | `ContestSettings.region_max_vertices` | 27 000 köşeden büyük sınırda geçerli bölge 413 alıyordu | düzeltildi |
| SRB-5 / SEC-CRIT-1 | düşük | güvensiz tüketim | `jsoncodec.loads`, GBIF yanıtı | 4300 basamaktan uzun tamsayı düz `ValueError` veriyor, doğrulama çalışmasını düşürüyordu | düzeltildi |
| SEC-CRIT-3 | düşük | test kapsamı | `tests/integration/security` | Engelleme ve gizli profil için bütün okumaları gezen bir test yoktu | düzeltildi |
| MOB-SEC-1 | düşük | moderasyon | sahte sunucu şikâyet deposu | Sahte modda kullanıcı şikâyetleri ile moderatör kuyruğu ayrı depolardaydı | düzeltildi |
| MOB-SEC-2 | düşük | sağlamlık | gönderi ayrıntısı | Yeniden istenen kart taze ayrıntı yanıtını gölgeliyordu | düzeltildi |
| MOB-SEC-3 | düşük | yetkilendirme | moderatör kuyruğu | Yenilemede 403 gelince panel kapanmıyor, yüklenmiş şikâyetler kalıyordu | düzeltildi |
| MOB-SEC-4 | düşük | moderasyon | şikâyet önizlemesi | Mesajda `deleted` alanı yanlış yorumlanıyordu | düzeltildi |
| MOB-SEC-5 | orta | oturum | `SessionController`, güvenli depo | Jeton yazılırken oturum kapanırsa jetonlar belleğe dönüyordu | düzeltildi |
| MOB-SEC-6 | düşük | test temizliği | `test/real_backend/moderation_test.dart` | Gerçek sunucu testi açtığı oturumları kapatmıyordu | düzeltildi |

## 4. Düzeltmeler ve testleri

| ID | Düzeltme | Regresyon testi |
| --- | --- | --- |
| S-INPUT-1 | orjson kaldırıldı; yerine standart kütüphanenin C kodlayıcısı üzerine kurulu `app/core/jsoncodec.py` (aynı çıktı; NaN/Infinity, bozuk UTF-8 ve aşırı iç içelik reddedilir) | [test_json_codec.py](../backend/tests/unit/security/test_json_codec.py) (hiçbir uygulama modülünün orjson'a ihtiyaç duymadığını alt süreçte doğrulayan test dahil) |
| S-INPUT-2 | `app/core/body_limit.py`: `CIRCUIF_HTTP__MAX_REQUEST_BODY_BYTES` (1 MiB) üstü gövde 413 `payload_too_large`; uzunluklu gövde okunmadan, chunked gövde sınırı geçtiği anda | [test_input_hardening.py](../backend/tests/integration/security/test_input_hardening.py) |
| S-INPUT-9 / SSH-1 | `app/core/security_headers.py`: her yanıtta `nosniff`, `no-referrer`, `DENY`, CSP; https dağıtımda HSTS (`CIRCUIF_HTTP__HSTS_MAX_AGE_SECONDS`); beklenmeyen 500 de başlıkları taşır | [test_security_headers.py](../backend/tests/unit/security/test_security_headers.py), `test_session_and_cursors.py::test_real_api_answers_carry_the_security_headers` |
| S-INPUT-10 / SSH-2 | Staging ve üretim https olmayan `public_base_url`, istemci depolama adresi, `storage.public_base_url` ve CORS kaynaklarını açılışta reddeder | [test_production_https.py](../backend/tests/unit/security/test_production_https.py) |
| SSH-3 | `is_servable_icon_key` boş, `.` ve `..` yol parçalarını ve ters eğik çizgiyi reddeder (yazmada 422 `invalid_icon_key`, okumada `icon_url` boş) | [test_key_traversal.py](../backend/tests/unit/security/test_key_traversal.py) |
| SRB-1 | Rota denetimi `iter_route_contexts` ile etkin rotaları (yönlendirici bağımlılıkları dahil) gezer ve gezilen işlemlerin belgedeki 148 işleme eşit olduğunu doğrular; döngü bir daha boş kalamaz | [test_role_matrix.py](../backend/tests/integration/security/test_role_matrix.py) (destek yönetiminin iznini `report:handle` yapan değişikliği yakalar) |
| SRB-2 / SEC-CRIT-2 | `RequestBodyLimitMiddleware` yük atıcının içine alındı: dolu süreç gövdeden hiçbir şey okumadan 503 verir; 413 yine CORS başlıklarını taşır | [test_middleware_order.py](../backend/tests/unit/security/test_middleware_order.py): `create_app`'in kendi ara katman listesiyle kurulan yığında tek yuva doluyken chunked istek 503 alır ve `receive` hiç çağrılmaz |
| SRB-3 | Konum gizliliği taraması ajanda kaydını yazar, kartı takipçinin gelen kutusuna ve senkronizasyon günlüğüne koyar (önceden alınmış imleçle okunur), gözlem, gönderi, kart ve kullanıcı için şikâyet açar; 14 kritik okumanın gövdesinde gözlemin (uzmanda bekleyen gözlemin) bulunması zorunlu; moderatör dört şikâyet ayrıntısını da okur | [test_privacy_sweep.py](../backend/tests/integration/security/test_privacy_sweep.py) |
| SRB-4 | `Settings`, en büyük bölgesi (köşe başına 48 bayt ve diğer alanlar için 192 KiB) gövde sınırına sığmayan `CIRCUIF_CONTESTS__REGION_MAX_VERTICES` değerini açılışta reddeder; [API 1.8](api.md#18-aşırı-yük-503) ve `.env.example` | [test_region_body_limit.py](../backend/tests/unit/security/test_region_body_limit.py) (izin verilen en büyük bölgeli en uzun yarışma gövdesi 1 MiB'a sığar) |
| SRB-5 / SEC-CRIT-1 | `jsoncodec.loads` başka her `ValueError`'ı (tamsayı basamak sınırı) `JSONDecodeError`'a çevirir; GBIF'in böyle bir yanıtı "malformed response" kesintisi olur | `test_json_codec.py::test_malformed_documents_raise_decode_error`, `test_external.py::test_gbif_malformed_answers_are_outages` |
| SEC-CRIT-3 | Yeni engelleme ve gizli profil taraması | [test_visibility_sweep.py](../backend/tests/integration/security/test_visibility_sweep.py) (`can_view_profile`'dan engel denetimi çıkarılınca 10 okuma hata verir) |
| MH-1, MH-2 | `CursorPager.isUnavailable` ve `PagedListView.unavailable`: 404'te eski kayıtlar atılır, nötr durum gösterilir; S13'te 404 dalı veri dalından önce | `test/design_system/paged_list_unavailable_test.dart`, `test/features/social/profile_unavailable_test.dart` |
| MH-3, MOB-SEC-2 | Süresi dolmuş görselde gönderi bir kez yeniden istenir; ayrıntı yanıtı yeniden istenmiş kartın yerine geçer | `test/features/posts/post_image_refetch_test.dart` |
| MH-4, MH-5, MOB-SEC-5 | Oturum dönemi: çıkıştan sonra gelen yenileme yanıtı atılır; paralel 401'ler tek yenileme yapar; depo işlemleri sıralı, yazmadan sonra dönem yeniden denetlenir | `test/core/auth/session_refresh_race_test.dart`, `test/core/auth/sign_out_clears_state_test.dart` |
| MH-6 | `data_extraction_rules.xml`: bulut yedeği ve cihazdan cihaza aktarım kapalı | `test/app/android_manifest_test.dart` |
| MOB-SEC-1, -3, -4 | Tek sahte şikâyet deposu; kuyrukta 403 paneli kapatır; nötr "Silinmiş" çipi | `test/features/moderation` |
| MOB-SEC-6 | Gerçek sunucu testi açtığı oturumları kapatır | `test/real_backend/moderation_test.dart` (gerçek sunucuda oturum sayıları önce ve sonra aynı) |

## 5. Tasarım gereği davranışlar

Bunlar bulgu değildir; davranış belgelenmiştir ve testlerle sabitlenmiştir.

- **Herkese açık yüzey** (AUTHZ-2): 13 herkese açık ve 24 isteğe bağlı
  kimlikli işlem; [API 1.2](api.md#12-kimlik-doğrulama).
- **Kendi beğenisini veya kaydını silme her zaman 204** (AUTHZ-5):
  [API 14.4](api.md#144-beğeni-ve-kaydetme).
- **Kayıtta `email_taken`** (SSH-5): kayıt formunun kullanılabilirliği için
  belgelenmiş; IP başına saatte 5 kayıt sınırıyla
  ([API 2](api.md#2-kimlik-auth), [mimari 8.5](architecture.md#85-hız-sınırlama)).
- **İmleç kullanıcıya değil listeye bağlı** (SSH-6): imleç yalnız çağıranın
  gördüğü öğelerin sıralama anahtarlarını taşır
  ([API 1.4](api.md#14-sayfalama)).
- **Gizli profilin başlığı görünür** (`content_visible = false`), herkese açık
  gözlemi sahibine atfedilmeden bilimsel kayıt olarak okunur, gizli profil
  sohbet karşı tarafı ve bildirim aktörü olarak kalır
  ([API 15.1](api.md#151-profil-başlığı),
  [API 5.3](api.md#53-gözlem-ayrıntısı-get-observationsobservation_id),
  [API 17](api.md#17-doğrudan-mesajlar-messages),
  [API 8](api.md#8-bildirimler-notifications)). Engellemede sohbet geçmişi
  kalır ama karşı taraf `null`, gözlem kartı `unavailable` olur. Bu
  istisnalar `test_visibility_sweep.py` içinde `ALLOWED` sabitinde listelidir.
- **Sahibi bile hassas gözleminin genelleştirilmiş konumunu görür**
  (AUTHZ-6): gereğinden sıkı; ham nokta yalnız sunucuda.
- **Bekleyen gönderinin metni moderatöre olduğu gibi gösterilir**:
  moderatörün karar verebilmesi için gerekli
  ([API 16](api.md#16-şikâyetler-ve-moderasyon)); gözlem önizlemesi ham konum
  taşımaz (MOD-3).
- **Medya** (SMW-1..5): presigned form, içerik koklama, piksel sınırı, yalın
  türevler ve özel orijinaller [API 4](api.md#4-medya-media) ve
  `app/core/storage.py`, `app/modules/media/processing.py` belgelerinde.
- **WebSocket** (SMW-6..9): hello ile kimlik doğrulama, heartbeat'te yeniden
  denetim, kullanıcı başına senkronizasyon günlüğü, çerçeve sınırları
  ([API 18](api.md#18-mesaj-websocketi-messagesws)).
- **Mobil** (MH-7..14, MOD-4): rol kapısı istemcide yalnız deneyim içindir;
  yetki denetimi sunucudadır ([mimari 8.4](architecture.md#84-yetkilendirme-rbac)).

## 6. Kalan riskler ve üretim önerileri

**Açık bulgular:**

- SMW-10: uvicorn varsayılan olarak bağlam devralmalı permessage-deflate
  sıkıştırması kullanır. Saldırganın hem ağ trafiğini izleyip hem de
  kurbana mesaj gönderebildiği kuramsal bir yan kanal oluşturur. Öneri:
  uvicorn komutlarına `--ws-per-message-deflate false` (çerçeveler küçük,
  bant genişliği maliyeti düşük) ve `tests/unit/test_server_commands.py`'de
  sabitlemek.
- MOD-1, MOD-2: doğrudan yasaklamada gerekçe alanı ve yasaklılar listesi API
  eksiğidir (`mobile/API_EKSIKLERI.md`); gerekçe şimdilik şikâyet kararının
  notunda tutulur.
- MH-15: ajanda ve kayıtlı tür küçük resimlerinde görsel hatasında yeniden
  isteme yok; bellek içi görsel önbelleği çıkışta temizlenmez (anahtarlar
  yeni oturumun bilmediği imzalı adreslerdir).

**Üretim için öneriler** (Faz 5 yol haritasında planlanan maddeler,
[mimari 8](architecture.md#8-güvenlik)):

- **TLS:** TLS'i ters vekilde sonlandırın (TLS 1.2+, HTTP'den HTTPS'e
  yönlendirme). `CIRCUIF_PUBLIC_BASE_URL` https olmalıdır (staging ve
  üretimde açılış bunu zorunlu tutar); HSTS uygulama tarafından gönderilir,
  vekil de gönderiyorsa `CIRCUIF_HTTP__HSTS_MAX_AGE_SECONDS=0`. uvicorn'un
  `FORWARDED_ALLOW_IPS` ayarı yalnızca vekili listelemelidir; aksi halde
  IP başına hız sınırları vekilin adresine uygulanır. Nesne deposu ve CDN
  adresleri de https olmalıdır.
- **Sırlar:** JWT anahtarı, refresh token pepper'ı ve depolama anahtarları
  bir sır yöneticisinden gelmeli, `.env` dosyası üretimde kullanılmamalıdır;
  açılış geliştirme varsayılanlarını reddeder. JWT anahtarı değiştirildiğinde
  bütün access token'lar, pepper değiştirildiğinde bütün refresh token'lar
  geçersizleşir; döndürme bir bakım penceresinde planlanmalıdır.
- **Yedekler:** PostgreSQL için sürekli WAL arşivi ve zamana dönük geri
  yükleme, nesne deposunda sürümleme; yedekler şifreli ve ayrı hesapta
  tutulmalı, geri yükleme düzenli olarak tatbik edilmelidir (FOG-5 hedefi
  15 dk). Hesap silmede yedeklerdeki kopyalar yedek saklama süresi dolunca
  gider; bu süre gizlilik politikasında yazılmalıdır.
- **İzleme:** 401, 403, 413 (`request_body_too_large`), 429, 503
  (`request_shed`, `database_pool_exhausted`) oranları, refresh token
  yeniden kullanımı (aile iptali), WebSocket 4401 kapanışları, dead-letter
  kuyrukları ve `/health/ready` için uyarılar. Günlükler token, parola ve
  ham konum taşımaz; merkezi günlük deposuna erişim yine de sınırlı
  olmalıdır.
- **Hız sınırlarının ayarı:** varsayılanlar tek sunuculu demo içindir.
  Gerçek trafik ölçüldükten sonra giriş, kayıt ve yenileme
  (`CIRCUIF_SECURITY__*`), yazma (`CIRCUIF_SOCIAL__*_LIMIT__*`,
  `CIRCUIF_MESSAGES__*_LIMIT__*`, `CIRCUIF_OBSERVATIONS__WRITE_LIMIT__*`) ve
  harita ile herkese açık okuma (`CIRCUIF_MAP__REQUESTS_PER_WINDOW`)
  sınırları yeniden ayarlanmalı; NAT arkasındaki kullanıcılar için IP
  sınırlarının yanlış pozitifleri izlenmelidir. Ters vekilde
  bağlantı ve istek gövdesi sınırları (uygulamanın 1 MiB sınırıyla uyumlu)
  ve uvicorn `--limit-concurrency` ek koruma sağlar.
- **CDN temizleme:** herkese açık türevler CDN'de önbelleklenir. Bir gözlem
  veya gönderi gizlendiğinde, silindiğinde ya da hassas türe geçtiğinde API
  adresi artık vermez, ama CDN'deki kopya TTL dolana kadar eski adresten
  okunabilir. Görünürlük değişikliği olaylarına bağlı bir CDN temizleme
  görevi eklenmeli veya türevlerin TTL'i kısa tutulmalıdır.
- **İhlal edilmiş parola denetimi (HIBP):** parola politikası NIST SP
  800-63B'yi izler (uzunluk, yaygın parola listesi, tekrar, sıra ve e-posta
  denetimi); k-anonimlikli HIBP aralık sorgusu yoktur
  ([mimari 8.2](architecture.md#82-parolalar)). Kayıt ve parola
  değişikliğinde eklenmesi, servis kesintisinde açık kalacak (fail-open)
  biçimde değerlendirilmelidir.
- **Mobil:** sertifika sabitleme (pinning), kök tespiti ve kod gizleme
  yapılmadı (MASVS-RESILIENCE kapsam dışı). Yayın öncesinde release
  imzalama anahtarı ve Play Integrity değerlendirilmelidir.

## 7. OWASP API Security Top 10 (2023) eşlemesi

| Kategori | Durum | Nerede |
| --- | --- | --- |
| API1 Nesne düzeyinde yetkilendirme (BOLA) | test edildi | `test_ownership_matrix.py` (31 yol kimlikli işlem ve gövde kimlikleri), `test_session_and_cursors.py` (imleç tekrarı), `test_media_hardening.py` (anahtar sahibine bağlı), `test_ws_hardening.py` (kullanıcılar arası teslim), `test_visibility_sweep.py` (engelleme ve gizli profil); yönetici kapak gözlemi `eligible_cover_media` ile |
| API2 Kimlik doğrulama | test edildi | `test_authentication_matrix.py` (135 işlem × 10 geçersiz ve 6 iptal edilmiş token), `test_token_claims.py`, WebSocket hello'da 12 durum, yeniden etkinleştirmede numaralandırma; refresh yeniden kullanımı, hız sınırları ve giriş numaralandırması `tests/integration/auth` |
| API3 Özellik düzeyinde yetkilendirme | test edildi | `test_request_bodies.py` (41 gövdede `additionalProperties: false`), `test_input_hardening.py` (kayıtta ayrıcalıklı alanlar); e-posta, rol ve durum yalnız kendi yanıtlarında (`UserMe`, `AccountOut`); `test_privacy_sweep.py` konum, EXIF, H3 ve orijinal anahtar |
| API4 Sınırsız kaynak tüketimi | test edildi | Gövde sınırı ve yük atıcı sırası (`test_input_hardening.py`, `test_middleware_order.py`, `test_region_body_limit.py`), derin JSON, piksel bombaları, WebSocket çerçeve sınırları, hız sınırı testleri; sınırsız sorgu parametreleri (`bbox`, `near`, `resolution`) kodda doğrulanıyor |
| API5 İşlev düzeyinde yetkilendirme | test edildi | `test_role_matrix.py` (148 işlemin bağımlılık denetimi, 40 işlem × 3 rol) |
| API6 Hassas iş akışlarına sınırsız erişim | önceki testlerle | Akış başına hız sınırları (kayıt, giriş, yenileme, gönderi, yorum, takip, engelleme, şikâyet, mesaj, destek talebi, yükleme, konum ayarı, herkese açık okumalar): `auth/test_rate_limits.py`, `social/test_limits.py`; istemci IP'si yalnız `FORWARDED_ALLOW_IPS`'ten |
| API7 Sunucu taraflı istek sahteciliği (SSRF) | uygulanmaz | Tek dış HTTP çağrısı operatörün ayarladığı GBIF adresine; hiçbir istek URL taşımaz; istemcinin gönderdiği tek anahtar (`icon_key`) SSH-3 ile düzeltildi |
| API8 Güvenlik yanlış yapılandırması | test edildi | Güvenlik başlıkları (SSH-1), üretimde https (SSH-2), CORS ve üretimde kapalı belgeler (`tests/unit/test_app.py`), hata gövdesinde iz yok (S-INPUT-6); `/health/ready` ayrıntıları yalnız geliştirmede |
| API9 Envanter yönetimi | test edildi | `matrix.app_operations` uygulamanın belgesini `docs/openapi.json` ile karşılaştırır; belge dışındaki rotalar yalnız belge sayfaları (üretimde kapalı) ve `test_ws_hardening.py`'nin kapsadığı WebSocket |
| API10 API'lerin güvensiz tüketimi | test edildi | GBIF istemcisi: zaman aşımı, sınırlı gövde, yönlendirme yok, tipli ayrıştırma; uzun tamsayılı yanıt kesinti olur (SEC-CRIT-1): `test_external.py` |

## 8. OWASP MASVS eşlemesi (mobil)

| Kontrol grubu | Durum | Nerede |
| --- | --- | --- |
| MASVS-STORAGE | test edildi | Yalnız refresh token kalıcı ve `flutter_secure_storage` içinde (MH-8); yedek ve cihazdan cihaza aktarım kapalı (MH-6, `android_manifest_test.dart`); çıkışta sağlayıcılar sıfırlanır (MH-13, `sign_out_clears_state_test.dart`); çıkış sırasında yazılan jeton geri gelmez (MH-4, MOB-SEC-5) |
| MASVS-CRYPTO | incelendi | Özel kriptografi yok; AES-GCM anahtarı Android Keystore ile sarılı (MH-8) |
| MASVS-AUTH | test edildi | Yenileme yarışı ve tek yenileme (MH-4, MH-5, `session_refresh_race_test.dart`); moderatör ve uzman rotalarında rol kapısı, 403'te panelden çıkış (MOD-4, MOB-SEC-3); asıl yetki denetimi sunucuda |
| MASVS-NETWORK | test edildi | Release yapısı https dışı sunucu adresini reddeder (MH-12, `env_test.dart`); açık metin yalnız debug yapısında yerel adreslere (MH-7); sertifika sabitleme yok (bölüm 6) |
| MASVS-PLATFORM | test edildi | Tek dışa açık bileşen LAUNCHER, derin bağlantı yok (MH-7); bağlantılar yalnız https ve kullanıcı dokunuşuyla (MH-11); şifre alanları gizli, öneri ve düzeltme kapalı, pano ve WebView yok (MH-10, `password_field_test.dart`) |
| MASVS-CODE | incelendi | Paket sürümleri (MH-14); sunucu yanıtları tipli DTO'larla ve OpenAPI sözleşme testiyle okunur |
| MASVS-RESILIENCE | kapsam dışı | Kök tespiti, kod gizleme ve bütünlük denetimi yok (bölüm 6) |
| MASVS-PRIVACY | test edildi | Engelleme veya gizli profil sonrası eski veri atılır (MH-1, MH-2); günlüklerde token, e-posta ve koordinat yok (MH-9); moderatör önizlemesinde koordinat yok (MOD-3); konum gizliliği sunucuda zorlanır (AUTHZ-6) |

## 9. Testleri yeniden çalıştırma

Backend testleri kendi veritabanını, vhost'unu ve Redis veritabanını
kullanır (adlar `_test` ile bitmelidir). Compose ile:

```bash
make test args="tests/integration/security tests/unit/security"
make test                              # perf dışındaki bütün testler
make coverage                          # satır ve dal kapsamı (eşik %90)
make lint && make typecheck && make docs-check
```

Yerel sanal ortamla (`backend/` içinde; değerler örnektir):

```bash
export CIRCUIF_TEST_DATABASE_URL=postgresql+asyncpg://circuif:circuif@localhost:5432/circuif_test
export CIRCUIF_TEST_REDIS_URL=redis://localhost:6379/15
export CIRCUIF_TEST_BROKER_URL=amqp://circuif:circuif@localhost:5672/circuif_test
export CIRCUIF_TEST_S3_ENDPOINT_URL=http://127.0.0.1:9000   # nesne deposu testleri için
.venv/bin/pytest tests/integration/security tests/unit/security
.venv/bin/pytest -m "not perf" --cov --cov-report=term-missing:skip-covered
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy app scripts
.venv/bin/python scripts/docs_tool.py --repo-root .. check
```

Statik analiz ve bağımlılık denetimi (projeye bağımlılık eklemeden):

```bash
uvx bandit -r app
uv export --frozen --no-hashes --no-emit-project > /tmp/circuif-requirements.txt
uvx pip-audit -r /tmp/circuif-requirements.txt --no-deps --disable-pip
.venv/bin/ruff check --select S app       # S101 (assert) proje yapılandırmasında bilinçli olarak kapalı
```

Mobil (`mobile/` içinde):

```bash
flutter analyze
flutter test --concurrency=3
dart run tool/check_forbidden.dart
flutter pub outdated
```

Gerçek sunucu ve entegrasyon testlerinin komutları
[mobile/README.md](../mobile/README.md) dosyasındadır.
