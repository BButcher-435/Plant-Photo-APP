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
  ve silme, "İncelemede" etiketi. İsteğe bağlı "Yakınımda" çipi: açıklama
  ve izinden sonra akış, konumun çözünürlük 6 H3 hücresine (`near`, yaklaşık
  36 km²) göre sıralanır; ham konum gönderilmez, hücre yalnız bellekte
  tutulur.
- **Gözlem ekleme (Ekle sekmesi):** kamera veya galeri, cihaz konumu ya da
  fotoğraftaki EXIF konumu (Android 10 ve sonrasında galeri fotoğrafları
  konumsuz gelir, aşağıya bak), haritadan elle konum seçme, tür seçici, yükleme
  ilerlemesi; "Gözlemlerim" ve gözlem ayrıntısı (durum takibi, görünürlük
  değiştirme, silme). Yükleme sürerken ilerleme paneli "Arka planda sürdür"
  ile küçültülebilir: uygulama Akış'a geçer, Ekle sekmesinin simgesinde
  ilerleme halkası (hata olursa kırmızı nokta) görünür, bitince "Göster"
  bağlantılı bir bildirim çıkar.
- **Bağlantı ve izinler:** cihazda ağ yokken sekmelerin altında
  "Çevrimdışısın" bandı görünür; bağlantı geri gelince ekrandaki listeler
  kendiliğinden yenilenir. Kamera ilk kez açılmadan önce "Neden kamera?",
  konum ilk kez sorulmadan önce "Neden konum?" açıklaması gelir; izin
  reddedilmişse ya da konum servisi kapalıysa "Ayarları aç" ile sistem
  ayarlarına gidilir, dönünce kamera yeniden açılır ve konum yeniden
  sorulur.
- **Keşif haritası:** ısı haritası, noktalar ve kümeler, kategori/tür/ay
  süzgeçleri, açıklama ve harita atfı. Hücreler cihazda `h3_flutter` ile
  hesaplanan H3 altıgenleri olarak çizilir; bir altıgene dokununca o
  hücredeki gözlem sayısı görünür. "Konumuma git" kamerayı kullanıcının
  çözünürlük 6 hücresinin merkezine götürür (nokta çizilmez) ve akıştaki
  "Yakınımda" seçeneğini açmaz; "Yakında neler var?" alt sayfasında "Burada
  keşfedilebilir" ve "Son gözlemler" listeleri ("Yakınımda" açıksa
  kullanıcının hücresine, değilse harita merkezine göre). Hassas ve
  endemik türler yalnızca bölge ya da ısı haritası olarak görünür; hiçbir
  yerde koordinat yazılmaz.
- **Tür ansiklopedisi:** arama, kategori ve "Endemik" süzgeçleri, tür
  sayfası ("Haritada göster", "Bunu gözlemledim", tür kaydetme, türün
  herkese açık gözlemleri).
- **Profiller ve sosyal ilişkiler:** kendi profilin (gönderiler, ajanda,
  envanter, rozetler, kaydedilenler), başka kullanıcının profili (gönderiler,
  ajanda, envanter, rozetler; sunucunun izin verdiği kadarı: ajanda ya da
  envanter görüntülenemiyorsa nedeni söylenmeden yalnız nötr bir metin),
  takip etme / takip isteği, takipçi ve takip edilen listeleri, engelleme, şikâyet etme
  (kullanıcı, gönderi, yorum, gözlem, mesaj) ve "Şikayetlerim".
- **Mesajlar:** gelen kutusu ve okunmamış rozeti, sohbet (metin, fotoğraf,
  gözlem kartı), okundu bilgisi, silme, sessize alma, arşivleme, sohbeti
  temizleme; canlı güncelleme ön plandayken WebSocket (`/messages/ws`)
  ile, soket kapalıyken yoklama (`GET /messages/sync`) ile.
- **Ayarlar ve hesap:** gizlilik, bildirim tercihleri, tema, profil
  düzenleme, profil fotoğrafı, şifre değiştirme, hesabı dondurma ve silme.
- **Bildirimler, yardım, destek, uzman paneli:** bildirim listesi ve rozeti,
  kullanım kılavuzu ve doğrulama kuralları, destek talepleri, uzmanlar için
  inceleme kuyruğu (onayla, türü düzelt, reddet). Ayrıca yarışmalar,
  duyurular ve etkinlikler (salt okunur).
- **Moderatör paneli** (yalnız `moderator` rolü; Profil menüsü >
  "Moderatör paneli"): şikâyet kuyruğu (bekleyenler önceliğe göre, işlem
  yapılanlar ve yok sayılanlar; hedef, neden ve kaynak süzgeçleri), şikâyet
  ayrıntısı ve hedefin güvenli önizlemesi (gönderi, yorum, kullanıcı, gözlem
  yalnız herkese açık konum türüyle, mesaj yalnız şikâyet edilen mesajla),
  karar (yok say, içeriği kaldır, kaldır ve hesabı yasakla; isteğe bağlı
  not) ve doğrudan işlemler (gönderi/yorum kaldırma ve yeniden yayımlama,
  hesabı yasaklama ve yasağı kaldırma), hepsi onay penceresiyle. Silinmiş
  bir mesaj ya da gözlem "Silinmiş" olarak gösterilir (kimin sildiği
  söylenmez); silinmiş gözlem için "İçeriği kaldır" kararı sunulmaz.
  Moderatör yetkisi bu sırada kalkarsa (sunucu 403 `permission_denied`
  döner) ilk yüklemede, sonraki sayfada ya da yenilemede liste ekrandan
  kalkar ve panel kapanır.

Görünüm: açılış, giriş ve kayıt ekranlarının zemininde tasarım sisteminin
"Prism & Caustics" ışık deseni (`CausticBackground`) hareket eder; boş
durumlarda aynı desenin durağan bir yuvarlağı (`CausticOrb`) görünür. Desen
GPU gölgelendiricisiyle (`shaders/caustics.frag`) çizilir; gölgelendirici
açılışta 2 saniye içinde yüklenemezse aynı renklerde daha basit bir çizim
kullanılır. Işık saniyede en çok 30 kare çizer; uygulama arka plandayken ve
ekranın üstünde başka bir sayfa ya da pencere açıkken durur. Telefonda
"Animasyonları kaldır" (erişilebilirlik) açıksa ya da Uygulama ayarları >
"Hareketi azalt" "Açık" seçiliyse desen hiç hareket etmez, sayfalar kısa
bir solmayla açılır ve alt sekme göstergesi anında değişir ("Sistem"
yalnız telefon ayarını izler; "Kapalı" telefon ayarını geçersiz kılmaz).

Çok fazla istek (429): akışta bekleme bütün sayfaya uygulanır; iki sekme de
`Retry-After` dolana kadar istek göndermez, hata metni saniye saniye geri
sayar ve "Tekrar dene" süre bitince açılır. Haritadaki bekleme bandı da
saniye saniye geri sayar ve sıfırda kaybolur.

Ayrıntılı ilerleme notları `ILERLEME.md`, API'de bulunmadığı için
gizlenen özellikler `API_EKSIKLERI.md` dosyasındadır.

## APK'yı kurmak

Hazır APK'lar depoda yer almaz; GitHub'daki
[Releases](https://github.com/BButcher-435/Plant-Photo-APP/releases)
sayfasından (sürüm `v5.0`) indirilir. Kendin derlemek için aşağıdaki
"Sahte mod ve gerçek sunucu modu" bölümündeki `flutter build apk` komutları
yeterlidir.

Hazır APK'lar (dördü de aynı paket adı `org.circuif.circuif`, en düşük
Android 8.0 / API 26):

| Dosya | Derleme | Mod | Nereye | Boyut |
| --- | --- | --- | --- | --- |
| `circuif-demo-sahte-x86_64-release.apk` | release, yalnız x86_64 | Sahte mod: sunucu gerekmez, tüm veriler uygulamanın içinde | Emülatör (x86_64 sistem görüntüsü) | ~28 MB |
| `circuif-demo-sahte-arm64-release.apk` | release, yalnız arm64-v8a | Sahte mod | Telefon (64 bit ARM, ör. Pixel 8) | ~27 MB |
| `circuif-demo-gercek.apk` | debug, tüm işlemci mimarileri | Gerçek sunucu modu: `http://10.0.2.2:8000` adresindeki sunucuya bağlanır | Yalnız emülatör | ~188 MB |
| `circuif-demo-sahte.apk` | debug, tüm işlemci mimarileri | Sahte mod | Emülatör ya da telefon (yedek) | ~188 MB |

Hangisini kurmalı:

- **Emülatörde, sunucusuz:** `circuif-demo-sahte-x86_64-release.apk`.
- **Emülatörde, bilgisayarda çalışan gerçek sunucuyla:**
  `circuif-demo-gercek.apk` (sunucunun depolama adresleri için aşağıdaki
  "Gerçek sunucu modu" notlarına bak).
- **Telefonda:** `circuif-demo-sahte-arm64-release.apk`. Telefonda gerçek
  sunucu için APK'yı bilgisayarın ağ adresiyle yeniden derlemek gerekir
  (aşağıya bak).
- `circuif-demo-sahte.apk` her yerde çalışan yedektir (ör. 32 bit ARM
  telefon); debug derlemesi olduğundan belirgin biçimde yavaştır.

Release APK'lar yalnız sahte moddadır: şifresiz HTTP (`http://`) yalnız
debug derlemesinde kullanılabilir. Release derlemesi sunucu adresi olarak
yalnız `https` kabul eder (`Env.validate`), demo sunucusu ise şifresiz
`http` ile çalışır; bu yüzden gerçek sunucu modu debug APK'dadır. Release
APK'lar Flutter'ın hata ayıklama anahtarıyla imzalıdır (depoya anahtar
deposu konmadı); mağazaya yüklenemez, kurulum için yeterlidir. Dört APK
aynı paket adını taşır ve aynı anda yalnız biri kurulu olabilir; sürüm
kodları farklı olduğundan (debug 1, release 2001 ve 4001) ya da başka bir
anahtarla imzalı eski bir kurulum varsa üstüne kurma reddedilebilir. Başka
bir Circuif APK'sı kuruluysa önce onu kaldır
(`adb uninstall org.circuif.circuif`).

**Android emülatörüne kurmak:** emülatörü başlat, APK dosyasını sürükleyip
emülatör penceresinin üzerine bırak. Kurulum bitince uygulama listesinde
"Circuif" görünür. Komut satırından da kurulabilir:

```sh
adb install -r circuif-demo-sahte-x86_64-release.apk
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

Telefonda ve emülatörde (Android) sahte modda da kamera ve galeri cihazın
kendisidir: gerçek fotoğraf çekilir ya da seçilir, fotoğraf yalnız
uygulamanın içindeki sahte sunucuya gider ve gözlemde, gönderide, mesajda ya
da profil fotoğrafında o gösterilir (uygulamanın geçici klasöründe tutulur,
uygulama yeniden açılınca sahte dünya ile birlikte silinir). Konum ise sahte modda demo
bölgesindeki sabit bir noktadır. Masaüstü (Linux) derlemesinde ve testlerde
kamera ve galeri yerine paketteki örnek fotoğraflar kullanılır.

```sh
flutter run --dart-define-from-file=config/fake.json
flutter build apk --debug --dart-define-from-file=config/fake.json

# Release, işlemci mimarisi başına ayrı APK (build/app/outputs/flutter-apk/
# altında app-arm64-v8a-release.apk, app-x86_64-release.apk, ...):
flutter build apk --release --split-per-abi --dart-define-from-file=config/fake.json
```

Sahte modun demo hesapları (şifre olarak **en az 10 karakterli herhangi
bir metin** kabul edilir, örneğin `dogaseverim1`):

| E-posta | Rol / durum |
| --- | --- |
| `demo@example.com` | Kullanıcı; örnek içeriğin (gözlemler, gönderiler, sohbetler, bildirimler) sahibi |
| `uzman@example.com` | Uzman; "Uzman Paneli" ve inceleme kuyruğu |
| `moderator@example.com` | Moderatör; "Moderatör paneli" ve örnek şikâyetler (girişte açılır) |
| `elif.yildiz@example.com` | Kullanıcı |
| `can.demir@example.com` | Kullanıcı, gizli profil |

Sahte modda şikâyetler tek bir depodadır: uygulamada (ör. `demo` hesabıyla)
gönderilen bir şikâyet `moderator@example.com` hesabının kuyruğuna düşer,
moderatörün kararı da şikâyet edenin "Şikayetlerim" listesinde durum ve
karar tarihi olarak görünür. Örnek şikâyetlerin üçünü `demo` hesabı
göndermiştir (biri "İnceleniyor" durumunda).

Ek kurallar: bilinmeyen bir e-postayla giriş boş bir hesap açar (`uzman`
ile başlayan e-postalar uzman, `moderator` ile başlayanlar moderatör olur).
`uzman@example.com` yalnız bitki, çiçek ve ağaç gözlemlerini inceler; girişte
açılan yeni uzman hesapları (ör. `uzman.hayvan@example.com`) bütün
kategorileri inceler, böylece hayvan, böcek, kayaç ve dağ gözlemleri de bir
uzman kuyruğuna düşer. `yasakli` ile başlayan e-postalar yasaklı hesap gibi
davranır. Hesabı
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

- Hata ayıklama (debug) derlemesi her `http` adresine bağlanabilir
  (emülatör için `10.0.2.2`, telefon için bilgisayarın yerel ağ adresi).
  Uygulamanın bütün trafiği (REST, mesaj WebSocket'i, görseller) Dart'ın
  `dart:io` katmanından geçer ve Android'in `network_security_config.xml`
  dosyası bu katmana uygulanmaz; o dosya yalnız yerel Android HTTP
  yığınları için geçerlidir. Release derlemesi ise sunucu adresi olarak
  yalnız `https` kabul eder (`Env.validate`).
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
  günlüğe yazılmaz. Uygulama verisi buluta yedeklenmez ve Android 12+
  cihazdan cihaza aktarımda da taşınmaz (`data_extraction_rules.xml`).
- Aynı anda 401 alan istekler jetonu bir kez yeniler; yenileme sürerken ya
  da yeni jeton kaydedilirken oturum kapanırsa yeni jeton ne bellekte ne
  depoda kalır, bekleyen istek de gönderilmez (çıkıştan sonra oturum geri
  gelmez). Güvenli depolamaya yazma ve silme işlemleri sırayla yapılır.
- Akış, profil ve kaydedilenlerdeki bir gönderinin görseli yüklenemezse
  (süresi dolmuş ön imzalı adres) gönderi bir kez yeniden istenir ve yeni
  adres gösterilir; liste yeniden yüklenene kadar ikinci deneme yapılmaz.
  Gönderi ayrıntısının ya da düzenlemenin yanıtı en yeni adresleri taşır:
  daha önce yeniden istenmiş kartın yerine geçer ve yeni bir deneme hakkı
  verir.
- Başka bir kullanıcının profili, gönderileri veya ajandası yenilemede 404
  dönerse eski veri ekrandan kalkar ve yalnız nötr "görüntülenemiyor"
  metni kalır (neden tahmin edilmez).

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

# Kostik gölgelendiricinin cihazda yüklenip çizildiği (masaüstü ya da
# emülatör)
xvfb-run -a flutter test integration_test/caustics_test.dart -d linux

# Yerel H3 kütüphanesinin (h3_flutter) başvuru vektörleriyle doğrulanması
# (masaüstü ya da emülatör; `flutter test` ana makinede kütüphaneyi
# yükleyemediği için birim testleri TestH3Service kullanır)
xvfb-run -a flutter test integration_test/h3_service_test.dart -d linux

# Yasak içerik taraması (atıf, tamamlanmamış iş işaretleri, print,
# analiz bastırma, koordinata benzeyen sayılar ...)
dart run tool/check_forbidden.dart
```

Gerçek sunucu testi moderatör panelini (`deniz.sahin@example.org`) yalnız
okur: kuyruğu ve bir şikâyetin ayrıntısını açar, karar vermez, sonunda
oturumu kapatır. Ekran görüntüleri `CIRCUIF_SCREENS_DIR` klasörüne yazılır
(`30_moderation_queue`, `31_moderation_detail` dahil).

`integration_test/app_flow_test.dart` şu akışı arayüz üzerinden yürütür:
giriş -> akış -> beğeni -> gönderi ayrıntısı ve yorum -> yeni gözlem (sahte
kamera ve konum) -> harita -> mesaj gönderme -> ayarlar -> çıkış. Bir
Android emülatöründe de `-d <emülatör-kimliği>` ile çalıştırılabilir.
Masaüstü uçtan uca testlerini aynı proje klasöründe aynı anda çalıştırma:
`build/` klasörü ortak olduğundan biri ötekinin uygulamasını başlatabilir.

`test/real_backend/` altındaki depo testleri yalnızca
`CIRCUIF_REAL_BACKEND_URL` ortam değişkeni verildiğinde çalışır; aksi
halde atlanır. Mesaj WebSocket'i denetimi
(`test/real_backend/messages_socket_test.dart`: bir hesap REST ile yazar,
öteki soketten alır) ayrıca `CIRCUIF_REAL_BACKEND_PEER_EMAIL` ister (aynı
şifre; ilk hesabın ona yazabilmesi gerekir, ör. Ayşe -> Can); gönderdiği
mesajları siler, sohbeti gönderen için temizler ve alıcıda oluşan mesaj
bildirimlerini okundu yapar. Moderatör panelinin salt okuma denetimi
(`test/real_backend/moderation_test.dart`) `CIRCUIF_REAL_BACKEND_MODERATOR_EMAIL`
ister (403 denetimi için isteğe bağlı `CIRCUIF_REAL_BACKEND_EMAIL`); açtığı
oturumları sonunda kapatır (`POST /auth/logout`).

**Canlı mesajlar.** Uygulama ön plandayken ve oturum açıkken
`ws(s)://<sunucu>/api/v1/messages/ws` adresine bağlanır; token adreste ya
da başlıkta değil ilk çerçevede (`hello`) gider. Soketten gelen `events`
yoklamayla aynı yoldan gelen kutusuna ve açık sohbete uygulanır, sonra
onaylanır (`ack`). Bağlantı koparsa 1-30 sn tam rastgele üstel bekleme ile
yeniden bağlanır (ilk denemede de 1-2 sn arası rastgele, böylece sunucu
yeniden başlayınca istemciler aynı anda gelmez), son uygulanan imleçten
devam eder. `ready`'den sonra 30 saniye canlı kalmadan kopan bağlantı da
başarısız sayılır; üç başarısız denemeden sonra yalnız 2 dakikada bir
dener. Soket canlı değilken
yoklama her zamanki gibi çalışır (sohbet açıkken 5 sn, değilse 30 sn).
Sahte modda soket sahte mesaj dünyasının eşitleme günlüğünden beslenir.

## Proje yapısı

```
lib/
  main.dart, app/          Açılış, Env, yönlendirici (go_router), kabuk ve sekmeler,
                           açılış ekranı, rota sabitleri (routes.dart)
  core/                    ApiClient (dio), oturum ve jeton yenileme, DTO'lar,
                           medya yükleme, EXIF, konum, hata mesajları,
                           ağ durumu (connectivity/), izin açıklamaları ve
                           sistem ayarları (permissions/)
  design_system/           Renk/yazı belirteçleri, açık ve koyu tema, ortak bileşenler
  features/<özellik>/      Her özellik: data (HTTP), domain (modeller, arayüzler),
                           presentation (ekranlar), <özellik>_providers.dart
  fake_api/                Sahte sunucu: çekirdek dünya ve özellik başına sahte durum
  l10n/                    ARB parçaları, birleşik app_tr.arb, üretilen sınıflar
assets/                    Inter yazı tipi (OFL), fikstür görselleri
shaders/                   caustics.frag (kostik ışık gölgelendiricisi)
config/                    fake.json, local.json.example
integration_test/          Uçtan uca testler (sahte mod ve gerçek sunucu)
test/                      Birim ve widget testleri (özellik başına klasörler,
                           API sözleşme testi, gizlilik taramaları)
tool/                      merge_arb.dart, check_forbidden.dart, gen_fixture_images.dart
android/                   org.circuif.circuif, en düşük SDK 26, yedekleme kapalı
```

Özellikler: `auth`, `account`, `settings`, `feed`, `posts`, `upload`,
`observations`, `species`, `encyclopedia`, `map`, `messages`, `profile`,
`social_graph`, `notifications`, `help`, `support`, `review`, `moderation`,
`hub`.

## Gizlilik

- Ekranda hiçbir yerde koordinat sayısı gösterilmez; konum yalnızca API'nin
  verdiği biçimde çizilir (gizli: "Konum gizli"; yaklaşık: H3 bölge
  altıgeni, iğne yok; hassas ve endemik türler: yalnızca bölge veya ısı
  haritası).
- "Yakınımda" ve "Konumuma git" yalnız kullanıcı istediğinde, kendi
  "Neden konum?" açıklamasından sonra konum okur; konum hemen çözünürlük 6
  hücresine çevrilir, yalnız hücre bellekte tutulur ve en fazla 5 dakikada
  bir, yalnız uygulama ön plandayken yenilenir. Önce düşük doğruluk
  istenir; ağ konumu olmayan cihazlarda (emülatör) son bilinen konum (en
  çok 10 dakikalık), o da yoksa tek bir hassas okuma kullanılır, ama yine
  yalnız hücre işlevden çıkar. Hücre `near` olarak yalnız akıştaki
  "Yakınımda" açıkken akış ve "Yakında neler var?" isteklerinde gider;
  "Konumuma git" yalnız haritayı taşır. Kalıcı reddedilen izinde ya da
  kapalı konum servisinde bildirimde "Ayarları aç" / "Konum ayarlarını aç"
  çıkar; konum bir kez alınamazsa "Yakınımda" kapanmaz, önceki hücre
  kullanılır.
- Galeri fotoğraflarının EXIF konumu: Android 10 ve sonrasında sistem,
  `ACCESS_MEDIA_LOCATION` izni çalışırken verilmemiş uygulamalara
  fotoğrafın konumunu silerek verir. Uygulama bu izni istemediği için
  telefonda galeriden seçilen fotoğraf konumsuz gelir ve konum haritadan
  seçilir (kamerayla çekilen fotoğrafta cihaz konumu kullanılır). Sahte
  modun örnek galeri fotoğrafı ve masaüstü testleri EXIF konumunu okur.
- Ham GPS yalnızca gözlem gönderirken (`POST /observations`) kullanılır,
  bellekte tutulur, diske ve günlüğe yazılmaz.
- Telemetri, analiz, reklam ve uzaktan yapılandırma yoktur.
