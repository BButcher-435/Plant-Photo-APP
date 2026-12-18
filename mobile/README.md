# Circuif mobil uygulaması (demo)

Circuif, doğada gördüğün bitki, hayvan, böcek, ağaç ve kayaçları fotoğrafla
kaydettiğin; gözlemlerin doğrulandığı, haritada (gizlilik kurallarıyla)
gösterildiği ve toplulukla paylaşıldığı bir doğa gözlem uygulamasıdır. Bu
klasör, Faz 1-4 sunucusunun (`../backend`) Flutter ile yazılmış Android
istemcisidir. Arayüz tamamen Türkçedir.

Demoda çalışan başlıca akışlar:

- **Giriş ve kayıt:** giriş, kayıt, çıkış, tüm cihazlardan çıkış;
  dondurulmuş hesapta "Hesabı yeniden etkinleştir", yasaklı hesapta açıklama.
- **Akış:** "Senin için" ve "Keşfet" sonsuz listeleri, beğeni, kaydetme,
  iki seviyeli yorumlar, not ve fotoğraf gönderisi, kendi gönderini düzenleme
  ve silme, "İncelemede" etiketi.
- **Gözlem ekleme (Ekle sekmesi):** kamera veya galeri, cihaz konumu ya da
  fotoğraftaki EXIF konumu, haritadan elle konum seçme, tür seçici, yükleme
  ilerlemesi; "Gözlemlerim" ve gözlem ayrıntısı (durum takibi, görünürlük
  değiştirme, silme).
- **Keşif haritası:** ısı haritası, noktalar ve kümeler, kategori/tür/ay
  süzgeçleri, açıklama ve harita atfı. Hassas ve endemik türler yalnızca
  bölge ya da ısı haritası olarak görünür; hiçbir yerde koordinat yazılmaz.
- **Tür ansiklopedisi:** arama, kategori ve "Endemik" süzgeçleri, tür
  sayfası ("Haritada göster", "Bunu gözlemledim", tür kaydetme, türün
  herkese açık gözlemleri).
- **Profiller ve sosyal ilişkiler:** kendi profilin (gönderiler, ajanda,
  rozetler, kaydedilenler), başka kullanıcının profili, takip etme / takip
  isteği, takipçi ve takip edilen listeleri, engelleme, şikâyet etme
  (kullanıcı, gönderi, yorum, gözlem, mesaj) ve "Şikayetlerim".
- **Mesajlar:** gelen kutusu ve okunmamış rozeti, sohbet (metin, fotoğraf,
  gözlem kartı), okundu bilgisi, silme, sessize alma, arşivleme, sohbeti
  temizleme; canlı güncelleme yoklama (`GET /messages/sync`) ile.
- **Ayarlar ve hesap:** gizlilik, bildirim tercihleri, tema, profil
  düzenleme, profil fotoğrafı, şifre değiştirme, hesabı dondurma ve silme.
- **Bildirimler, yardım, destek, uzman paneli:** bildirim listesi ve rozeti,
  kullanım kılavuzu ve doğrulama kuralları, destek talepleri, uzmanlar için
  inceleme kuyruğu (onayla, türü düzelt, reddet). Ayrıca yarışmalar,
  duyurular ve etkinlikler (salt okunur).

Ayrıntılı ilerleme notları `ILERLEME.md`, API'de bulunmadığı için
gizlenen özellikler `API_EKSIKLERI.md` dosyasındadır.

## APK'yı kurmak

Hazır hata ayıklama (debug) APK'ları iki türdür:

| Dosya | Mod |
| --- | --- |
| `circuif-demo-sahte.apk` | Sahte mod: sunucu gerekmez, tüm veriler uygulamanın içinde |
| `circuif-demo-gercek.apk` | Gerçek sunucu modu: `http://10.0.2.2:8000` adresindeki sunucuya bağlanır |

**Android emülatörüne kurmak:** emülatörü başlat, APK dosyasını sürükleyip
emülatör penceresinin üzerine bırak. Kurulum bitince uygulama listesinde
"Circuif" görünür. Komut satırından da kurulabilir:

```sh
adb install -r circuif-demo-sahte.apk
```

**Telefona kurmak:** APK'yı telefona kopyala (USB, e-posta, bulut) ve dosya
yöneticisinden aç. Android "bilinmeyen kaynaklardan uygulama yükleme"
iznini isterse o kaynağa izin ver. Ya da telefonu USB hata ayıklama açık
şekilde bağlayıp `adb install -r <apk>` çalıştır. En düşük Android sürümü
8.0'dır (API 26).

Gerçek sunucu modundaki APK yalnızca emülatörde doğrudan çalışır, çünkü
`10.0.2.2` emülatörün bilgisayara ulaştığı adrestir. Telefonda gerçek sunucu
için APK'yı bilgisayarın ağ adresiyle yeniden derle (aşağıya bak).

## Sahte mod ve gerçek sunucu modu

Yapılandırma yalnızca derleme anında `--dart-define` değerleriyle verilir
(`lib/app/env.dart`):

| Değer | Varsayılan | Anlamı |
| --- | --- | --- |
| `CIRCUIF_FAKE_API` | `false` | `true`: sahte sunucu (uygulama içi veri) |
| `CIRCUIF_API_BASE_URL` | `http://10.0.2.2:8000` | Gerçek sunucunun adresi; istemci sonuna `/api/v1` ekler |
| `MAP_TILE_URL` | OpenStreetMap döşemeleri | Harita döşeme şablonu (`{z}/{x}/{y}`) |
| `MAP_TILE_ATTRIBUTION` | OpenStreetMap atfı | Haritada gösterilen atıf metni |
| `MAP_TILE_ATTRIBUTION_URL` | OpenStreetMap telif sayfası | Atfa dokununca açılan adres |

### Sahte mod

Sunucu gerekmez. Kullanıcılar, türler, gözlemler, gönderiler, sohbetler,
bildirimler, destek talepleri ve yarışmalar uygulamanın içindeki sahte
sunucudan gelir; her istek 250-400 ms gecikmeyle yanıtlanır, gözlemler
zamanla "Doğrulanıyor"dan "Doğrulandı"ya geçer. Uygulama kapatılınca
veriler başa döner.

```sh
flutter run --dart-define-from-file=config/fake.json
flutter build apk --debug --dart-define-from-file=config/fake.json
```

Sahte modun demo hesapları (şifre olarak **en az 10 karakterli herhangi
bir metin** kabul edilir, örneğin `dogaseverim1`):

| E-posta | Rol / durum |
| --- | --- |
| `demo@example.com` | Kullanıcı; örnek içeriğin (gözlemler, gönderiler, sohbetler, bildirimler) sahibi |
| `uzman@example.com` | Uzman; "Uzman Paneli" ve inceleme kuyruğu |
| `elif.yildiz@example.com` | Kullanıcı |
| `can.demir@example.com` | Kullanıcı, gizli profil |

Ek kurallar: bilinmeyen bir e-postayla giriş boş bir hesap açar (`uzman`
ile başlayan e-postalar uzman, `moderator` ile başlayanlar moderatör olur);
`yasakli` ile başlayan e-postalar yasaklı hesap gibi davranır. Hesabı
Profil menüsü > Ayarlar > "Hesabı dondur veya sil" ile dondurup yeniden
giriş yaparak "Hesabı yeniden etkinleştir" akışı denenebilir. Profil
menüsü > "Uygulama ayarları" altındaki sahte sunucu panelinden çevrimdışı
durum, gecikme ve örnek verileri sıfırlama denenebilir.

### Gerçek sunucu modu

`CIRCUIF_FAKE_API` verilmezse uygulama gerçek sunucuya bağlanır.
Varsayılan adres `http://10.0.2.2:8000`: Android emülatöründe bu adres
bilgisayarın `127.0.0.1:8000` adresine gider, yani bilgisayarda çalışan
sunucuya ulaşılır.

```sh
# Emülatör, sunucu bilgisayarda 8000 portunda:
flutter build apk --debug --dart-define=CIRCUIF_API_BASE_URL=http://10.0.2.2:8000

# Ya da yapılandırma dosyasıyla:
cp config/local.json.example config/local.json
flutter run --dart-define-from-file=config/local.json

# Telefon: bilgisayarın yerel ağ adresiyle (sunucu bu adreste dinlemeli):
flutter build apk --debug --dart-define=CIRCUIF_API_BASE_URL=http://192.168.1.20:8000
```

Önemli noktalar:

- Hata ayıklama derlemesi yalnızca `localhost`, `127.0.0.1` ve `10.0.2.2`
  için şifresiz HTTP'ye izin verir. Yerel ağ adresi gibi başka bir
  adreste sunucu HTTPS ile sunulmalıdır.
- **Sunucunun depolama adresleri de `10.0.2.2` olmalıdır.** Fotoğraf
  yükleme formları (ön imzalı `POST`) ve görsel adresleri sunucunun depolama
  ayarından gelir; `127.0.0.1` içeren bir adres emülatörde emülatörün
  kendisini gösterir ve yükleme ile görseller çalışmaz. Emülatörle
  kullanırken sunucuyu örneğin şu değerlerle başlat (S3 uyumlu depolama
  `19400` portundaysa):

  ```sh
  CIRCUIF_STORAGE__PRESIGN_ENDPOINT_URL=http://10.0.2.2:19400
  CIRCUIF_STORAGE__PUBLIC_BASE_URL=http://10.0.2.2:19400/circuif-public
  ```

  Ön imzalı adresler imzaya dahil olduğundan uygulama bu adresleri
  değiştiremez; ayar sunucu tarafında yapılmalıdır.
- Giriş için sunucunun tohum (seed) hesaplarını kullan (sunucunun
  belgelerine bak).
- Gerçek sunucu modunda yenileme jetonu Android'de güvenli depolamada
  (Keystore) tutulur; hiçbir istek veya yanıt gövdesi, jeton ya da konum
  günlüğe yazılmaz.

## Geliştirme

Gerekenler: Flutter 3.50 (Dart 3.14), Android SDK (derleme araçları 36),
Linux masaüstü testleri için `xvfb`.

```sh
flutter pub get
flutter gen-l10n
flutter analyze
```

Metinler ARB parçalarındadır (`lib/l10n/parts/<birim>.arb`); bir parçayı
değiştirdikten sonra:

```sh
dart run tool/merge_arb.dart && flutter gen-l10n
```

`lib/l10n/app_tr.arb` elle düzenlenmez.

## Testler

```sh
# Birim ve widget testleri (ağ kullanmaz)
flutter test --concurrency=3

# Uçtan uca akış (sahte mod, Linux masaüstünde; ekransız ortamda xvfb ile)
xvfb-run -a flutter test integration_test/app_flow_test.dart -d linux \
  --dart-define=CIRCUIF_FAKE_API=true

# Gerçek sunucuya karşı uçtan uca akış (sunucu 127.0.0.1:8000'de çalışırken;
# tohum hesaplarının ortak şifresi koda yazılmaz, burada verilir)
xvfb-run -a flutter test integration_test/real_backend_test.dart -d linux \
  --dart-define=CIRCUIF_API_BASE_URL=http://127.0.0.1:8000 \
  --dart-define=CIRCUIF_REAL_BACKEND=true \
  --dart-define=CIRCUIF_REAL_BACKEND_PASSWORD=<tohum hesaplarının şifresi>

# Yasak içerik taraması (atıf, tamamlanmamış iş işaretleri, print,
# analiz bastırma, koordinata benzeyen sayılar ...)
dart run tool/check_forbidden.dart
```

`integration_test/app_flow_test.dart` şu akışı arayüz üzerinden yürütür:
giriş -> akış -> beğeni -> gönderi ayrıntısı ve yorum -> yeni gözlem (sahte
kamera ve konum) -> harita -> mesaj gönderme -> ayarlar -> çıkış. Bir
Android emülatöründe de `-d <emülatör-kimliği>` ile çalıştırılabilir.
Masaüstü uçtan uca testlerini aynı proje klasöründe aynı anda çalıştırma:
`build/` klasörü ortak olduğundan biri ötekinin uygulamasını başlatabilir.

`test/real_backend/` altındaki depo testleri yalnızca
`CIRCUIF_REAL_BACKEND_URL` ortam değişkeni verildiğinde çalışır; aksi
halde atlanır.

## Proje yapısı

```
lib/
  main.dart, app/          Açılış, Env, yönlendirici (go_router), kabuk ve sekmeler,
                           açılış ekranı, rota sabitleri (routes.dart)
  core/                    ApiClient (dio), oturum ve jeton yenileme, DTO'lar,
                           medya yükleme, EXIF, konum, hata mesajları
  design_system/           Renk/yazı belirteçleri, açık ve koyu tema, ortak bileşenler
  features/<özellik>/      Her özellik: data (HTTP), domain (modeller, arayüzler),
                           presentation (ekranlar), <özellik>_providers.dart
  fake_api/                Sahte sunucu: çekirdek dünya ve özellik başına sahte durum
  l10n/                    ARB parçaları, birleşik app_tr.arb, üretilen sınıflar
assets/                    Inter yazı tipi (OFL), fikstür görselleri
config/                    fake.json, local.json.example
integration_test/          Uçtan uca testler (sahte mod ve gerçek sunucu)
test/                      Birim ve widget testleri (özellik başına klasörler,
                           API sözleşme testi, gizlilik taramaları)
tool/                      merge_arb.dart, check_forbidden.dart, gen_fixture_images.dart
android/                   org.circuif.circuif, en düşük SDK 26, yedekleme kapalı
```

Özellikler: `auth`, `account`, `settings`, `feed`, `posts`, `upload`,
`observations`, `species`, `encyclopedia`, `map`, `messages`, `profile`,
`social_graph`, `notifications`, `help`, `support`, `review`, `hub`.

## Gizlilik

- Ekranda hiçbir yerde koordinat sayısı gösterilmez; konum yalnızca API'nin
  verdiği biçimde çizilir (gizli: "Konum gizli"; yaklaşık: bölge dairesi,
  iğne yok; hassas ve endemik türler: yalnızca bölge veya ısı haritası).
- Ham GPS yalnızca gözlem gönderirken (`POST /observations`) kullanılır,
  bellekte tutulur, diske ve günlüğe yazılmaz.
- Telemetri, analiz, reklam ve uzaktan yapılandırma yoktur.
