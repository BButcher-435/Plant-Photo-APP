# Circuif mobil demo: ilerleme

Bu dosya demo derlemesinin ilerleme kaydıdır. Her birim kendi bölümünü
dosyanın sonuna ekler.

## Kararlar

Tüm birimler için geçerli kararlar (DEMO_MODE.md ve görev özeti):

- **Kod üretimi yok.** freezed, json_serializable ve build_runner
  kullanılmıyor. DTO'lar elle yazılmış, değişmez `final class`lar;
  `fromJson` (yanıtlar) ve `toJson` (istekler) alan adları
  `openapi_phase4.json` ile birebir aynı. Yanıt enum'larında `unknown`
  üyesi var; zamanlar `DateTime.parse` ile okunuyor, UTC `Z` ile gönderiliyor.
- **Yapılandırma** yalnızca `lib/app/env.dart` içinde: `CIRCUIF_FAKE_API`
  (varsayılan `false`), `CIRCUIF_API_BASE_URL` (varsayılan
  `http://10.0.2.2:8000`, istemci `/api/v1` ekler), `MAP_TILE_URL`,
  `MAP_TILE_ATTRIBUTION`, `MAP_TILE_ATTRIBUTION_URL`; `config/fake.json` ve
  `config/local.json.example`.
- **"Yakınımda" akışı yok:** `near` hiç gönderilmiyor, cihazda H3 hücresi
  hesaplanmıyor; `GET /map/discoverable` ve `GET /map/recent` kullanılmıyor.
- **Sağlayıcılar özellik başına:** her özellik depo sağlayıcılarını
  `lib/features/<özellik>/<özellik>_providers.dart` içinde, sabit
  `Env.useFakeApi` değerine göre sahte ya da HTTP uygulamasını seçerek
  tanımlıyor.
- **Yerelleştirme:** her metin Türkçe ve ARB'den geliyor. Her birimin kendi
  parça dosyası var (`lib/l10n/parts/<sahip>.arb`, anahtarlar sahibin
  önekiyle başlıyor). `dart run tool/merge_arb.dart && flutter gen-l10n`
  parçaları `lib/l10n/app_tr.arb` dosyasında birleştiriyor; bu dosya elle
  düzenlenmiyor.
- **API işlemleri** yalnızca `ApiOperation` sabitleriyle tanımlanıyor; bir
  sözleşme testi bunları `openapi_phase4.json` ile karşılaştırıyor.
- Golden testi, tasarım kataloğu ekranı, caustic shader, H3 test vektörü
  yok; caustic arka plan yerine marka renklerinde durağan bir gradyan
  (`BrandBackground`) kullanılıyor.
- Sahte mod: çekirdek `FakeBackend` kullanıcıları, oturumları, türleri,
  gözlemleri ve medyayı tutuyor; her özellik kendi sahte durumunu
  `lib/fake_api/<özellik>/` altında tutuyor. Uygulamada sahte gecikme
  250-400 ms, testlerde 0.

Temel arayüz birimi (found-ui) kararları:

- **Flutter 3.50 ve `material_ui`:** Flutter 3.50 şablonu Material'ı
  `package:material_ui/material_ui.dart` üzerinden içe aktarıyor
  (`package:flutter/material.dart` kullanımdan kaldırıldı). Tüm uygulama
  kodu `material_ui` kullanıyor; `flutter gen-l10n` de
  `material_ui`'nin `GlobalMaterialLocalizations` sınıfını üretiyor.
  `MaterialUiCompatibilityBridge` kullanımdan kaldırılmış (deprecated)
  olduğu için eklenmedi; eski `flutter/material.dart` widget'larını
  kullanan paket bileşenleri (örneğin flutter_map'in hazır atıf
  widget'ı) yerine kendi widget'larımız tercih edilmeli.
- **Yazı tipi:** Inter 4.001 (SIL OFL 1.1) statik TTF'leri
  (Regular, Medium, SemiBold, Bold, Italic, SemiBoldItalic) Google Fonts
  CSS API üzerinden fonts.gstatic.com'dan indirildi ve
  `assets/fonts/` altına `OFL.txt` ile birlikte kondu. Lisans açılışta
  `LicenseRegistry` ile kaydediliyor. Çalışma anında yazı tipi indirilmiyor.
- **Tema:** DESIGN_SYSTEM.md belirteçleri (renkler, açık/koyu tema,
  tipografi, boşluk, köşe yarıçapları) `lib/design_system/tokens.dart` ve
  `theme.dart` içinde. Renk değerleri yalnızca bu iki dosyada. Ek belirteçler
  `CircuifColors` tema uzantısında (`CircuifColors.of(context)`): durum
  renkleri, ısı haritası durakları, harita katman renkleri, rozet halkaları,
  kategori renkleri ve simgeleri.
- **Tema modu:** `themeModeProvider` (sistem/açık/koyu) shared_preferences'ta
  saklanıyor; testlerde `sharedPreferencesProvider` boş (`null`) kalıyor ve
  hiçbir şey yazılmıyor.
- **Sayfalı listeler:** `CursorPager<T>` (Riverpod `Notifier`) ilk sayfayı
  yüklüyor, son 3 öğeye gelindiğinde sonraki sayfayı istiyor, kimliğe göre
  tekrarları atıyor, sonraki sayfa hatasında satır içi "Tekrar dene"
  gösteriyor, aşağı çekip yenilemede hata olursa eski veriyi koruyup
  çevrimdışı bandı gösteriyor. `PagedListView<T>` bu durumları
  `'<ekran>.loading'`, `'<ekran>.error'`, `'<ekran>.error.retry'`,
  `'<ekran>.loadMore.retry'` anahtarlarıyla çiziyor.
- **Yönlendirme:** `lib/app/routes.dart` demodaki her ekranın yolunu
  içeriyor. `lib/app/router.dart` oturum durumuna göre yönlendiriyor
  (bilinmiyor -> `/splash`, oturum yok -> `/login`/`/register`, oturum var ->
  kabuk; `/review` altı yalnızca uzmanlara). Kabuk
  `StatefulShellRoute.indexedStack` ile beş sekme: Akış `/feed`, Harita
  `/map`, Ekle `/capture`, Mesajlar `/messages`, Profil `/profile`. Kabuk
  dışındaki ekranlar kabuğun üstüne açılıyor (`context.push`). Her birim
  kendi rotalarını `router.dart` içindeki kendi adını taşıyan yorum
  bloğuna ekliyor; parametresiz bir yol, parametreli kardeşinden önce
  kaydedilmeli (`/observations/mine`, `/observations/:observationId`'den
  önce).
- **Okunmamış rozetleri:** `messagesUnreadCountProvider` (Mesajlar sekmesi)
  ve `notificationsUnreadCountProvider` (Profil sekmesi) sahibi birimler
  tarafından `set(sayı)` ile dolduruluyor; oturum değişince sıfırlanıyor.
  99'un üstü "99+".
- **Android:** `applicationId` `org.circuif.circuif`, etiket "Circuif",
  `minSdk 26`, izinler (INTERNET, CAMERA, konum, ACCESS_MEDIA_LOCATION),
  `allowBackup="false"` ve `fullBackupContent="false"`, `https` bağlantıları
  için `<queries>`, yalnızca debug derlemede `localhost`, `127.0.0.1` ve
  `10.0.2.2` için açık metin HTTP. Açılış arka planı açık temada `#F6F8F5`,
  koyu temada `#0B1512`. Marka renginde (`#1B5E43`) beyaz yapraklı basit bir
  uyarlanabilir başlatıcı simgesi eklendi (eski Android sürümleri için
  varsayılan PNG simgeler duruyor).
- **Fikstür görselleri:** `tool/gen_fixture_images.dart` (paket `image`)
  480x600, kalite 72 JPEG'ler üretiyor: 15 tür fotoğrafı
  (`species_<anahtar>.jpg`), 8 gönderi, 4 avatar, 6 etkinlik görseli ve
  yükleme fikstürleri `with_gps.jpg` (EXIF GPS, `DateTimeOriginal`
  2026:04:11 10:15:00, `OffsetTimeOriginal` +03:00) ve `without_gps.jpg`.
  Dosya adları `lib/fake_api/fixture_images.dart` içinde.
- **Yasak içerik taraması:** `dart run tool/check_forbidden.dart` proje
  dosyalarını (build ve araç klasörleri hariç) tarıyor: atıf terimleri
  (kaynakta ters yazılı), telemetri paketleri, gizli anahtarlar,
  tamamlanmamış iş işaretleri, analiz bastırma yorumları, `print`, `lib/`
  içinde koordinata benzeyen ondalık sayılar (fikstürler hariç) ve git
  geçmişi. Bulgu varsa çıkış kodu 1.

## found-ui: temel arayüz (2026-12-18)

**Yapılanlar**
- `l10n.yaml`, `tool/merge_arb.dart` (önek, yinelenen anahtar ve üst veri
  denetimi, sıralı ve atomik yazım), `lib/l10n/parts/common.arb` (genel
  düğmeler, hata/boş/yükleniyor durumları, sekme adları).
- Tasarım sistemi: belirteçler, açık/koyu tema, düğmeler, metin alanı
  (şifre göster/gizle), kart ve yanardöner kenarlık, bilgi/seçim çipleri
  ("Endemik", "Koruma altında"), Türkçe uyumlu baş harfli avatar, sayaç
  rozeti, boş/hata/yükleniyor durumları, `InlineErrorRow`, `OfflineBanner`,
  `CursorPager` + `PagedListView`, onay diyaloğu, alt sayfa ve snackbar
  yardımcıları, `RemoteImage` (`asset://`, ön imzalı URL'ler yalnızca
  bellekte, diğerleri disk önbelleğinde), `ScientificName`, göreli/mutlak
  zaman biçimleri, `BrandBackground`.
- Uygulama: `bootstrap.dart` (yazı tipi lisansı, `Env` denetimi, tercihler),
  `app.dart`, `routes.dart`, `router.dart`, kabuk (`HomeShell`), açılış
  ekranı S01 (geri yükleme hatasında "Tekrar dene"), yapılandırma hatası
  ekranı, tam ekran fotoğraf görüntüleyici S21.
- Sahipleri tarafından değiştirilecek en küçük ekranlar: `FeedScreen`,
  `MapScreen`, `CaptureScreen`, `InboxScreen`, `OwnProfileScreen` (çıkış
  düğmesiyle), `LoginScreen` (çalışan giriş formu), `RegisterScreen`.
- Android ayarları, uyarlanabilir simge, Linux pencere başlığı.
- Fikstür görselleri ve üretim aracı, yasak içerik tarama aracı.

**Kalite kapıları**
- Birimin dosyalarında `flutter analyze`: 0 sorun.
- Birimin testleri: 52 geçti, 0 başarısız (birleştirme aracı, yasak içerik
  aracı, açık/koyu tema ve bileşenler, `CursorPager`/`PagedListView`
  sayfalama ve yeniden deneme, yönlendirme kuralları, açılış ekranı, kabuk
  ve rozetler, fotoğraf görüntüleyici, fikstür dosyaları).
- Birim sonundaki tam çalıştırma: `flutter test --concurrency=2` 115 geçti,
  0 başarısız; tam `flutter analyze` yalnızca found-data'nın yazmakta olduğu
  bir test dosyasında 2 sıralama uyarısı gösterdi.
- `flutter build apk` çalıştırılmadı (özet kuralı); Android kaynakları
  `aapt2 compile` ile, bildirimler `xmllint` ile doğrulandı.
- `tool/check_forbidden.dart`: found-ui dosyalarında bulgu yok.

**Bilinen sınırlamalar**
- Cam (blur) yüzeyler, prizma çizgisi animasyonu ve hareket belirteçleri
  demo kapsamı dışında; yüzeyler düz renkli.
- Giriş ve kayıt ekranları en küçük sürümde; asıl ekranları w1-account
  yazıyor.

## found-data: Veri katmanı, oturum ve sahte sunucu (2026-12-18)

**Çalışanlar**
- `lib/app/env.dart`: `CIRCUIF_FAKE_API`, `CIRCUIF_API_BASE_URL` (varsayılan
  `http://10.0.2.2:8000`), `MAP_TILE_*` tanımları ve taban adres denetimi
  (`EnvProblem`: boş, biçimsiz, yayın sürümünde `http`). `config/fake.json`
  ve `config/local.json.example`.
- `lib/core/api/`: `ApiClient` (dio; `/api/v1`, `Accept-Language: tr-TR`,
  istek başına 32 hex `X-Request-ID`, yalnızca `AuthMode.required`
  işlemlerde Bearer), problem+json -> `ProblemException` (`code`, `status`,
  `errors`, `issues`, `retry_after`, `max_bytes`, `rule`), JSON olmayan hata
  gövdeleri yalnız duruma göre sınıflanır; `RetryPolicy` (ağ hatası, zaman
  aşımı, 500/502/503/504 için 1 s ve 3 s + %20 sapma, en çok 2 yeniden
  deneme; 429'da `Retry-After` 10 s'yi aşmıyorsa bekleme, aşıyorsa hata
  arayüze gider; yalnız GET/PUT/DELETE ve `retryable: true` işaretli
  POST'lar; `POST /auth/refresh` asla), `SafeLogInterceptor` (yalnız
  yöntem, yol şablonu, durum, süre, istek kimliği; yalnız debug),
  `CursorPage<T>`, `ApiOperation`, `CoreOperations`.
- `lib/core/auth/`: `SessionState` (`SessionUnknown(restoreError)`,
  `SessionSignedOut(reason)`, `SessionSignedIn(user)`),
  `SessionController` (`restore`, `signIn`, `register`, `reactivate`,
  `signOut`, `signOutEverywhere`, `endSessionLocally`, `refreshUser`,
  `replaceUser`, `adoptTokens`, `authorized`): tek uçuşlu yenileme, önce
  kalıcı yazma, monoton saatle süre, 60 s kala proaktif yenileme, 401'de bir
  kez yenile ve yeniden gönder, ikinci 401'de oturumu kapat;
  `refresh_token_reused` -> `sessionEndedSecurity`. 403 `account_frozen` /
  `account_banned` -> `AccountFrozenException` / `AccountBannedException`.
  `sessionGenerationProvider`, `currentUserProvider`, `TokenStore`
  (Android/iOS'ta güvenli depolama; sahte modda ve Linux test derlemesinde
  bellekte).
- `lib/core/models/`: `UserMe` (`isExpert`), `PublicUserOut`, `TokenPair`,
  `AuthResponse`, gözlem DTO'ları (`ObservationOut`, konum, hücre, medya,
  tür özeti, `ObservationCardOut`, `ObservationCreate`,
  `ObservationVisibilityUpdate`), tür DTO'ları (`CategoryOut`,
  `SpeciesSummary`, `SpeciesDetail`, `ReferenceImageOut`, `SpeciesQuery`),
  yükleme DTO'ları, ortak enum'lar (`unknown` üyeli), `json_read.dart`
  okuma yardımcıları.
- `lib/core/media/`: `MediaUploader` (niyet + ön imzalı form; depolama
  istemcisi ayrı, yetkisiz; 403'te bir kez yeni niyet; amaçlar
  `observation`, `post`, `message`, `avatar`), `ImageReencoder` (tür
  algılama, desteklenmeyen veya 15 MiB üstü dosyayı JPEG'e çevirme),
  `ExifReader` (GPS, `DateTimeOriginal`, `OffsetTimeOriginal`),
  `GalleryPicker`, `CameraCapture` (gerçek ve sahte). `RawGpsFix`
  `lib/core/location/` altında.
- `lib/core/l10n/`: `problemMessage` (SCREENS.md 0.7 ve uç nokta kodları),
  `weakPasswordMessages`, `isRetryable`, ortak enum etiketleri
  (`core.arb`, önek `core`).
- Depolar: `AuthRepository`, `SpeciesRepository` (kategoriler, liste/arama,
  ayrıntı, tür yer imi, türün herkese açık gözlemleri),
  `ObservationRepository` (gönder, benimkiler, ayrıntı, görünürlük, sil);
  HTTP ve sahte uygulamalar, sağlayıcılar `*_providers.dart` içinde
  `if (Env.useFakeApi)` ile seçiliyor.
- `lib/fake_api/`: `FakeBackend` (saat, gecikme 250 ms + 0-150 ms, testlerde
  0; `failNext`, `offline`, `reseed`, `advance`, `addResetListener`,
  `statusListeners`, `nextId`, `now`, kullanıcı/tür/gözlem okuma
  yardımcıları, `consumeMedia`), 4 kullanıcı (`demo@example.com`,
  `uzman@example.com` uzman, `elif.yildiz`, gizli profilli `can.demir`),
  7 kategori, 15 tür ("Ankara çiğdemi" endemik ve hassas, "Kızılçam"
  dahil), tüm durum ve konum görünürlüklerinde 31 gözlem, gönderim sonrası
  saatle ilerleyen yaşam döngüsü, `fakePage` opak imleç yardımcısı,
  `coreFakeOverrides(backend)` test geçersiz kılmaları.

**Kararlar**
- `ApiOperation` yolu `/api/v1` altındaki yoldur; kamuya açık işlemler
  `auth: AuthMode.none` ile işaretlenir. Sözleşme testi
  (`test/contract/api_operations_test.dart`) her sabiti yöntem, yol ve
  `security` bakımından `openapi_phase4.json` ile karşılaştırır ve
  kimliklerin benzersizliğini denetler.
- Sahte giriş: 10+ karakterli her şifre kabul edilir; bilinmeyen e-posta boş
  bir hesap açar (rol e-postanın başından: `uzman...` uzman, `moderator...`
  moderatör); `yasakli...` ile başlayan e-postalar yasaklı sayılır;
  dondurulmuş hesap `account_frozen` döner. Örnek kişisel içerik yalnız
  `demo@example.com` hesabında.
- Cihazda H3 yok: sahte sunucu genelleştirilmiş konumlar için kare ızgaraya
  dayalı sahte hücre kimlikleri ve hücre merkezi döndürür (çözünürlük 6
  hassas/bilinmeyen tür, 7 diğerleri). Yalnız sahte moda özgüdür.
- Sahte yüklemede dosya cihazdan çıkmaz; yayımlanan görsel bir fikstür
  görselidir (gözlemde türün görseli, gönderi/mesajda `post_N`, profil
  fotoğrafında `avatar_N`).
- `ApiClient` için 429 otomatik bekleme üst sınırı 10 s; daha uzun
  beklemeler geri sayımla arayüzde gösterilmek üzere hata olarak döner.
- Görsel bellek önbelleğinin oturum kapanışında temizlenmesi
  `sessionGenerationProvider` dinlenerek arayüz katmanında yapılmalıdır.

**Kalite kapıları**
- Birimin dosyalarında `flutter analyze`: 0 sorun; tam `flutter analyze`:
  0 sorun.
- Birimin testleri: 76 geçti, 0 başarısız (ApiClient başlık/yeniden
  deneme/problem ayrıştırma, oturum akışları ve tek uçuşlu yenileme, DTO
  ayrıştırma ve şema anahtarları, sahte giriş kuralları, yaşam döngüsü,
  konum gizliliği, P3 kaynak taraması, P5 günlük testi, sözleşme testi,
  yükleyici ve EXIF, hata mesajları, `Env`).
- Birim sonundaki tam çalıştırma: `flutter test --concurrency=2` 125 geçti,
  0 başarısız. `tool/check_forbidden.dart`: bulgu yok.

## w1-account: giriş, kayıt, ayarlar ve hesap (2026-12-18)

**Çalışanlar**
- S02 giriş (`LoginScreen`): alanlar boşken veya istek sürerken gönder
  kapalı; 401 `invalid_credentials` şifreyi temizliyor; 403
  `account_frozen` "Hesabın dondurulmuş" iletişim kutusunu açıyor,
  "Hesabı yeniden etkinleştir" `POST /auth/reactivate` ile oturum açıyor;
  403 `account_banned` açıklama gösterip girişte kalıyor; 429'da canlı geri
  sayım bitene kadar gönder kapalı; zorunlu çıkışın nedeni (oturum sona
  erdi, güvenlik, hesap kapatıldı) formun üstünde.
- S03 kayıt (`RegisterScreen`): istemci kuralları (e-posta, kullanıcı adı
  3-30 `[A-Za-z0-9_.]`, görünen ad en çok 80, şifre 10-256, şifre tekrarı);
  boş görünen ad gönderilmiyor; `invalid_email`, `email_taken`,
  `username_taken`, `weak_password` (her `issues` maddesi) ve
  `request_validation_failed` ilgili alanın altında; 429 geri sayımı.
- Ayarlar ana ekranı (`AppRoutes.settings`): profil düzenleme, şifre,
  dondur/sil, gizlilik, bildirimler, uygulama ayarları, çıkış ve tüm
  cihazlardan çıkış (onaylı).
- Gizlilik (`/settings/privacy`): profil görünürlüğü, kimler mesaj
  gönderebilir, yeni gözlemlerde konum (tam/yaklaşık/gizle) ve onaylı
  "Mevcut gözlemlerime de uygula" (`POST /settings/location-precision/apply`),
  sıralamalarda görünme, herkese açık günlük. Her değişiklik hemen
  `PATCH /settings` ile gidiyor, hata olursa eski değer geri geliyor.
- Bildirim tercihleri (`/settings/notifications`): bilinen 14 tür için
  uygulama içi anahtar (`PATCH /settings/notifications`, tek tür).
- Uygulama ayarları S25 (`/app-settings`): tema (sistem/açık/koyu,
  found-ui'nin `themeModeProvider`'ı), "Konum ve gizlilik" açıklaması,
  lisanslar, hakkında; sahte modda sahte sunucu paneli (çevrimdışı
  simülasyonu, gecikme 0/250/1000/2000 ms, "Örnek verileri sıfırla":
  dünyayı yeniden kurup oturumu kapatıyor).
- Profil düzenleme (`/account/edit`): görünen ad, kullanıcı adı, hakkımda,
  konum etiketi (tek satır, elle yazılan yer adı; GPS'ten türetilmiyor);
  yalnız değişen alanlar gönderiliyor, boş isteğe bağlı alan `null` ile
  temizleniyor; `username_taken` ve alan doğrulama hataları alanın altında.
  Profil fotoğrafı galeriden seçilip `avatar` amacıyla yükleniyor
  (`PUT /account/avatar`) ve kaldırılabiliyor (`DELETE /account/avatar`).
  Her başarılı değişiklik oturum kullanıcısını (`replaceUser`) da
  güncelliyor.
- Şifre değiştirme (`/account/password`): yanlış mevcut şifre (403
  `invalid_password`) oturumu kapatmadan "Şifre yanlış." gösteriyor;
  başarıda yeni jeton çifti `adoptTokens` ile saklanıyor.
- Hesabı dondur ve sil (`/account/close`): ikisi de şifre isteyen iletişim
  kutusuyla; silme ayrıca "anlıyorum" onayı istiyor; yanlış şifre kutuda
  kalıyor; başarıda yerel oturum `accountClosed` nedeniyle kapanıyor ve
  giriş ekranı "Hesabın bu cihazda kapatıldı." gösteriyor.

**Kararlar**
- Sahte mod: `lib/fake_api/settings/` (`FakeSettingsWorld`, her
  `FakeBackend` için bir tane, `reseed` ile temizleniyor). Sahte sunucu
  şifre saklamadığı için mevcut şifre 10+ karakterse doğru sayılıyor
  (sahte girişle aynı kural), daha kısaysa 403 `invalid_password`.
  Dondurma hesabı `frozen` yapıp tüm oturumları bitiriyor; sonraki girişte
  yeniden etkinleştirme akışı çalışıyor. Silme hesabı `deleted` yapıyor.
  Konum ayarının mevcut gözlemlere uygulanması sahte modda anında.
- Testlerde sahte depolar için `accountFakeOverrides(backend)`
  (`coreFakeOverrides` ile birlikte kullanılıyor).
- Sağlayıcılar: `settingsControllerProvider` (diğer birimler yeni
  gözlemlerin varsayılan konum hassasiyetini buradan okuyabilir),
  `notificationPreferencesProvider`, `accountControllerProvider`,
  `accountActionsProvider`. Yüklemeler Riverpod'un otomatik yeniden
  denemesini kapatıyor; ekranlarda "Tekrar dene" var.
- Tema yalnızca cihazda saklanıyor (S25); sunucudaki `theme` ve `language`
  ayarları demo arayüzünde değiştirilmiyor (yalnız Türkçe).
- Şifre gerektiren çağrılar (şifre, dondur, sil) otomatik yeniden
  gönderilmiyor.

**Gizlenen / dışarıda kalan**
- "Hareketi azalt" seçeneği (S25) yok: tasarım sisteminde hareket
  belirteçleri demo kapsamı dışında.
- `login.password.toggle` anahtarı yok: göster/gizle düğmesi found-ui'nin
  `CircuifTextField` bileşeninde ve anahtar almıyor (düğme çalışıyor).
- Ayarlar girişi profil menüsünden açılıyor; menü düğmesini w2-social
  ekleyecek (`AppRoutes.settings`). Bu dalgada uygulamada ayarlara giden
  başka bir yol yok.

**Kalite kapıları**
- `flutter analyze lib/features/auth lib/features/settings
  lib/features/account lib/fake_api/settings test/features/account`:
  0 sorun.
- Birimin testleri (`test/features/account/`): 43 geçti, 0 başarısız
  (DTO ayrıştırma, HTTP istek yolları ve gövdeleri, sahte depo kuralları,
  denetleyiciler, giriş/kayıt/ayarlar/gizlilik/bildirim/uygulama
  ayarları/profil/şifre/dondur-sil ekran testleri).
- Birim sonundaki tam çalıştırma: `flutter test --concurrency=2` 261 geçti,
  0 başarısız; tam `flutter analyze` yalnız başka birimlerin yazmakta
  olduğu test dosyalarında 5 sorun gösterdi (messages, posts).
  `tool/check_forbidden.dart`: bulgu yok.

## w1-messages: Mesajlar (D7) (2026-12-18)

**Çalışanlar**
- Mesajlar sekmesi (`InboxScreen`, temel iskeletin yerine): "Gelen kutusu"
  ve "Arşiv" bölümleri, sayfalı liste (`CursorPager` + `PagedListView`),
  aşağı çekip yenileme, satırda karşı taraf, son mesaj önizlemesi ("Sen:",
  "Fotoğraf", "Gözlem paylaşıldı", "Bu mesaj silindi"), göreli zaman,
  okunmamış sayısı ve sessiz simgesi. Uzun basınca sessize al / sesi aç ve
  arşivle / arşivden çıkar. "Yeni mesaj" düğmesi kullanıcı adını
  `GET /users/lookup` ile bulup sohbeti açar.
- Sohbet ekranı (`/conversations/:conversationId`): geçmiş en yeni altta,
  yukarı kaydırınca eski sayfalar (`limit` 30), metin gönderme (her yeni
  mesaja uuid v4 `client_message_id`, anında "Gönderiliyor…" balonu, sunucu
  yanıtı `client_message_id` ile eşleşince yerini alır; ağ hatasında balon
  "Gönderilemedi. Tekrar denemek için dokun." olur ve aynı kimlikle yeniden
  gönderilir), fotoğraf gönderme (galeri, yükleme amacı `message`, yükleme
  bittiyse yeniden denemede aynı `media_id`), kendi doğrulanmış
  gözlemlerinden birini kart olarak paylaşma (`GET /observations/mine`,
  kartta tür, fotoğraf ve tarih; konum hiç gösterilmiyor, karta dokununca
  gözlem ayrıntısı), okundu bilgisi ("Gönderildi" / "Görüldü",
  `counterpart_last_read_seq`), açılınca ve yeni mesaj gelince
  `POST .../read`, kendi mesajını silme (uzun bas, onay; "Bu mesaj silindi"
  olarak kalır), menüde profil, sessize al, arşivle, sohbeti temizle (onay).
  `can_send` false ise yazma alanı yerine "Bu kişiye mesaj gönderemezsin.".
  Silinmiş/kaybolmuş ekler nötr kutuyla; süresi dolan ön imzalı görselde
  mesaj bir kez yeniden çekiliyor (`GET .../messages/{message_id}`).
- `AppRoutes.conversationWithUser(userId)` (`ConversationWithUserScreen`):
  `POST /messages/conversations` ile sohbeti açar ya da oluşturur ve sohbet
  ekranını gösterir; `messaging_not_allowed`, `cannot_message_self`,
  `user_not_found` Türkçe mesajla. w2-social profil düğmesi bunu kullanabilir.
- Canlı güncelleme: `MessagesSyncController` (`messagesSyncProvider`)
  `GET /messages/sync` ile yoklar: önce imleç (gelen kutusu sayfasının
  `sync_cursor`'ı ya da imleçsiz çağrı), sonra sohbet açıkken 5 s, yalnız
  gelen kutusu açıkken 30 s; uygulama arka plandayken hiç
  (`AppLifecycleListener`). `has_more` bitene kadar devam eder; `message`,
  `read`, `conversation` öğeleri sırayla gelen kutusuna ve açık sohbete
  uygulanır; 410 `sync_cursor_expired` yerel durumu atıp yeniden yükler.
  Yeni öğe gelince `GET /messages/unread-count` ile Mesajlar sekmesi rozeti
  (`messagesUnreadCountProvider`, sessize alınmamış okunmamış mesaj sayısı)
  güncellenir. WebSocket yok.
- Sahte sunucu (`lib/fake_api/messages/`): demo kullanıcısının 3 sohbeti
  (uzmanla gözlem kartlı, Elif ile 2 okunmamış ve fotoğraflı, Can ile
  arşivde), sunucu kuralları (aynı `client_message_id` ile aynı içerik
  aynı mesajı döner, farklı içerik 409 `client_message_id_conflict`;
  yalnız kendi mesajı silinir 403 `not_message_sender`; kişi başına okuma
  işareti, sessiz, arşiv, temizleme; opak imleçli eşitleme günlüğü). Demo
  canlı görünsün diye karşı taraf (tohum kullanıcı) mesajı 3 s sonra okur,
  6 s sonra kısa bir yanıt yazar (sahte saatle; testlerde saat ilerlemedikçe
  olmaz). Testler için `messagesFakeOverrides()`.

**Kararlar**
- Sohbet durumu `ChatController` (`chatControllerProvider(conversationId)`,
  autoDispose): sunucu mesajları `seq`'e göre, bekleyen balonlar ayrı
  listede; eşitlemeden ya da POST yanıtından hangisi önce gelirse gelsin
  mesaj kimliği ve `client_message_id` ile tekilleşir.
- Gelen kutusu güncellemeleri saf bir işlevle (`inboxChangeFor`) satırı
  yerinde değiştirir, en üste taşır, çıkarır ya da listede olmayan bir
  sohbet için gelen kutusunu yeniden yükler.
- `content_rejected` alan metni balondan kaldırılır ve yazma alanına geri
  konur; diğer kalıcı hatalarda balon "Gönderilemedi" olarak kalır ve
  hata mesajı gösterilir.
- Mesaj metinleri ve görselleri günlüğe yazılmıyor; görseller yalnız
  bellekte (ön imzalı URL'ler `RemoteImage` kuralıyla diske yazılmıyor).
- Gerçek sunucuya karşı yalnız okuyan çağrılar denendi (gelen kutusu,
  arşiv, sohbet, geçmiş ve sayfalama, tek mesaj, okunmamış sayısı, eşitleme,
  kullanıcı adı arama): tüm DTO'lar ayrıştı (metin, fotoğraf ve gözlem kartı
  mesajları). Kontrol hesabıyla (`backend.check`, takipçisi yok) sohbet
  açma denemesi gerçek sunucuda 403 `messaging_not_allowed` döndü ve
  arayüzde "Bu kişi şu anda mesaj kabul etmiyor." olarak gösteriliyor; tohum
  verisini değiştirmemek için gönderme uçtan uca gerçek sunucuda denenmedi,
  istek gövdeleri şemaya karşı birim testlerinde doğrulandı.

**Entegrasyon notları (sahibi olmadığım dosyalar)**
- Mesajlar sekmesi rozeti şu an yalnız Mesajlar sekmesi bir kez
  açıldığında doluyor: go_router dalları tembel yükleniyor ve
  `lib/app/home_shell.dart` found-ui'nin. Rozetin açılıştan itibaren dolu
  olması için `HomeShell.build` içine tek satır
  `ref.watch(messagesShellSyncProvider);`
  (`package:circuif/features/messages/application/messages_sync.dart`)
  eklenmeli (30 s yoklama, yalnız ön planda).
- Sohbet menüsündeki "Profili görüntüle" `AppRoutes.userProfile`'a gider
  (S13 w2-social'da). Mesaj şikâyeti için w2-social'ın
  `showReportSheet` işlevi hazır olunca mesaj uzun basma menüsüne
  eklenebilir; şu an mesajlarda şikâyet girişi yok.
- D9 entegrasyon testi için anahtarlar: `nav.messages`,
  `inbox.item.<conversationId>`, `inbox.new`, `chat.input`, `chat.send`,
  `chat.message.<id>`, `chat.pending.<clientMessageId>`.

**Gizli / yapılmayanlar**
- Mesaj şikâyeti (yukarıda), gün ayraçları, yazıyor göstergesi,
  WebSocket.

**Kalite kapıları**
- `flutter analyze lib/features/messages lib/fake_api/messages
  test/features/messages`: 0 sorun.
- Birimin testleri: 47 geçti, 0 başarısız (DTO ayrıştırma, HTTP istekleri
  ve gövdeleri, sahte sunucu kuralları, eşitleme imleci/`has_more`/410/
  yoklama aralıkları, gelen kutusu değişiklikleri, sohbet denetleyicisi:
  iyimser gönderme, aynı kimlikle yeniden deneme, reddedilen içerik,
  yoklamayla gelen yanıt ve okundu, gözlem kartı, fotoğraf, silme, sessiz,
  arşiv, temizleme; ekran testleri: gelen kutusu ve rozet, sohbet ve
  gönderme, kullanıcıdan sohbet açma ve hata).
- Tam çalıştırma (birim sonunda): `flutter analyze` 0 sorun;
  `flutter test --concurrency=2` 288 geçti, 0 başarısız.
  `tool/check_forbidden.dart`: bulgu yok.

## w1-feed: Akış, gönderiler, yorumlar, beğeni ve kaydedilenler (2026-12-18)

**Çalışanlar**
- S05 Akış sekmesi (`FeedScreen`): "Senin için" (`GET /feed`) ve "Keşfet"
  (`GET /feed/explore`) sekmeleri bağımsız sonsuz listeler (`CursorPager`,
  sekmeler arası geçişte liste korunuyor), aşağı çekip yenileme, sonraki
  sayfada 410 `feed_expired` -> 1. sayfa yeniden + "Akış yenilendi"
  (`feed.refreshedSnackbar`), 422 `invalid_cursor` -> sessizce yeniden,
  liste sonu "Hepsi bu kadar" (`feed.listEnd`), boş durumlar (ev: "Gözlem
  ekle" düğmesi). Uygulama çubuğunda "Kaydedilenler" ve "Gönderi paylaş".
- Yeniden kullanılabilir bileşenler (`lib/features/posts/presentation/
  widgets/`): `PostCard` (yazar, göreli zaman, "düzenlendi", takipçilere
  özel etiketi, yazara "İncelemede"/"Kaldırıldı" + gerekçe, 4 satırda
  "Devamı", gözlem kartı veya kaydırılabilir 4:5 fotoğraflar -> S21,
  beğeni/yorum/kaydet), `ObservationCard` + `ObservationCardData`
  (`fromPost`, `fromCard` (`ObservationCardOut`), `fromObservation`;
  endemik/korumalı türde yanardöner kenarlık, "Endemik"/"Koruma altında",
  kategori adı, "Gözlem: <tarih>", konum yalnız metin: "Yaklaşık konum" /
  "Konum gizli"; harita ve koordinat yok; dokununca
  `AppRoutes.observationDetail`), `AuthorLine` (`null` kullanıcı: nötr
  "Kullanıcı", dokunulamaz; aksi halde `AppRoutes.userProfile`),
  `SavedItemsList` (profil ekranına konabilir).
- Beğeni ve kaydetme iyimser: sayı ve durum hemen değişiyor, hata olursa
  geri alınıp hata mesajı gösteriliyor. Gönderilerin son bilinen durumu
  `postCacheProvider` içinde; akış, ayrıntı ve kaydedilenler aynı durumu
  gösteriyor; silinen/404 gönderi listelerden düşüyor.
- Gönderi ayrıntısı (`/posts/:postId`): gönderi + iki seviyeli yorumlar;
  "Yanıtla" yalnız üst seviye yorumlarda, yanıtlar "Yanıtları göster (n)"
  ile açılıyor, alttaki yazma alanında yanıt hedefi ve iptali, `can_delete`
  ise onaylı silme. 422 `content_rejected` metni koruyup "Bu içerik
  topluluk kurallarına uymuyor." gösteriyor; 422 `invalid_parent` ayrı
  mesaj; 404 -> "Bu içerik artık mevcut değil." ve listeden çıkarma.
- Yeni gönderi (`/compose`): not veya fotoğraf (galeriden 1-4 fotoğraf,
  `UploadPurpose.post` ile yükleme, ilerleme metni), görünürlük (herkese
  açık / takipçiler). Yüklenen medya kimlikleri saklanıyor; `POST /posts`
  hatasında aynı listeyle yeniden deneniyor (sunucu aynı gönderiyi
  döndürür), 409 `media_already_used` olursa yeniden yükleniyor. Yeni
  gönderi ev akışının başına ekleniyor; `held` ise "Gönderin inceleniyor"
  bildirimi.
- Kendi gönderini düzenleme (`/posts/:postId/edit`, yalnız değişen alanlar,
  fotoğraf açıklaması boşaltılabilir) ve silme (kart menüsü, onay
  diyaloğu). Gözlem gönderileri düzenlenemiyor, silinebiliyor.
- Kaydedilenler (`/saved`, `GET /me/saved`): Tümü / Gönderiler / Türler
  filtresi, tür kartı -> `AppRoutes.speciesDetail`, artık görünmeyen öğe
  soluk ve "Kaldır" (`DELETE /me/saved/{bookmark_id}`).
- `PostRepository` ayrıca `GET /users/{user_id}/posts` (`userPosts`)
  sunuyor; w2-social profil gönderileri için kullanabilir.
- Sahte sunucu (`lib/fake_api/social/`): `FakeSocialStore.of(backend)`
  gönderileri, yorumları, beğenileri ve yer imlerini tutuyor; doğrulanmış
  herkese açık her gözlem için gözlem gönderisi (sonradan doğrulananlar
  dahil, `statusListeners`), 6 fotoğraf/not gönderisi, demo kullanıcının
  bir "İncelemede" notu, beğeniler ve iki seviyeli yorumlar; `reseed`
  ile sıfırlanıyor. Kurallar: `held`/`removed` yalnız yazara, bağlantı
  içeren metin `held`, yasaklı kelime (`kumar`, `bahis`) 422
  `content_rejected`, yanıta yanıt 422 `invalid_parent`, yorum silme
  yorum veya gönderi sahibine, idempotent beğeni/kaydetme/silme, aynı
  fotoğraf listesiyle tekrar gönderimde aynı gönderi. Testlerde
  `socialFakeOverrides(backend)` (`coreFakeOverrides` ile birlikte).

**Kararlar**
- Akış öğeleri (`FeedItemOut`) ve `PostCardOut` aynı alanlara sahip;
  tek DTO (`PostCardOut`) ikisini de okuyor.
- `near` hiç gönderilmiyor (BRIEF kararı).
- Sahte modda takip grafiği olmadığından ev akışı görünür tüm gönderileri
  yeniden eskiye gösteriyor; "takipçilere özel" gönderiler yalnız yazara
  görünüyor; Keşfet başkalarının gönderilerini beğeni/yorum puanına göre
  sıralıyor.
- Riverpod 3'ün otomatik yeniden denemesi gönderi ayrıntısı ve yanıt
  listelerinde kapalı (404 tekrarlanmasın; ekranlarda "Tekrar dene" var).
- Gerçek sunucuyla elle denendi (`backend.check` hesabı, iz
  bırakılmadan): not oluşturma, beğeni, kaydetme, yorum, yanıt, yanıta
  yanıt (422 `invalid_parent`), boş PATCH (422 `empty_update`), düzenleme,
  silme ve kaydedilenlerde `available: false`; yanıt biçimleri DTO'larla
  uyumlu.

**Gizlenen / eksik kalan**
- Akışta 429'da `Retry-After` geri sayımlı sayfa kilidi yok; satır içi
  hata ve "Tekrar dene" gösteriliyor.
- Süresi dolan önceden imzalı fotoğraf bağlantıları için otomatik
  yeniden çekme yok (yenileme veya ayrıntı yeni bağlantı getiriyor).
- Gönderiyi/yorumu şikâyet etme ve yazarı engelleme w2-social'ın
  `showReportSheet` bileşeni gelince karta eklenebilir; şimdilik kartta
  yok. Yorum düzenleme API'de yok (API_EKSIKLERI.md).
- Boş ev akışındaki "Gözlem ekle" düğmesinin kendi anahtarı yok
  (`EmptyView` düğmeye anahtar vermiyor); `feed.empty` anahtarı var.

**Kalite kapıları**
- Birimin dosyalarında `flutter analyze`: 0 sorun.
- Birimin testleri: 37 geçti, 0 başarısız (DTO ayrıştırma gerçek sunucu
  biçimiyle, HTTP depoları yöntem/yol/gövde ve `near` yok, sahte sunucu
  kuralları, akış ekranı beğeni/geri alma/`feed_expired`, gönderi
  ayrıntısı yanıt ve silme, reddedilen yorum, kayıp gönderi, not ve
  fotoğraf gönderisi, düzenleme, kaydedilenler).
- Birim sonundaki tam çalıştırma: `flutter analyze` 0 sorun;
  `flutter test --concurrency=2` 288 geçti, 0 başarısız.
  `tool/check_forbidden.dart`: bulgu yok.

## w1-capture: Gözlem ekleme, gözlemlerim ve gözlem ayrıntısı (D4) (2026-12-18)

**Çalışanlar**
- S07 "Ekle" sekmesi (`CaptureScreen`, kabuk iskeletinin yerine): A adımı
  kamera önizlemesi (sekme etkinken ve uygulama öndeyken açılır, sekme
  değişince veya uygulama arka plana geçince kapanır), deklanşör ve galeri;
  ekran açılınca tek seferlik hassas konum isteği başlar. Kamera fotoğrafında
  `device_gps` (doğruluk 0-100000 m'ye kırpılır, yükseklik yalnız geçerli
  dikey doğrulukla ve -11000..9000 m aralığında), galeride EXIF GPS
  (`exif`) ve `DateTimeOriginal`; EXIF zamanı yoksa dosya zamanı ve
  "zamanı kontrol et" uyarısı. Konum yoksa (izin yok, servis kapalı, EXIF
  yok) "Konum seç" zorunlu ve "Gönder" kapalı.
- B adımı (gözden geçirme): konum durumu (koordinat göstermeden), tarih ve
  saat düzenleme (gelecek reddedilir), kapalı gelen "Ek bilgiler":
  kategori çipleri, S26 tür seçici, not (sayaç "n/2000"), görünürlük
  (Herkese açık / Takipçiler / Yalnızca ben) ve konum hassasiyeti (varsayılan
  "Yaklaşık konum") ve uyarı metni.
- C adımı (ilerleme paneli): hazırlama (gerekirse JPEG'e çevirme),
  `POST /media/uploads`, ön imzalı depolama POST'u (ilerleme yüzdesi),
  `POST /observations`. Yeniden deneme kuralları: 4. adım ağ/5xx hatasında
  aynı gövde yeniden gönderilir (tek niyet); `upload_missing` olunca
  depolama POST'u bir kez otomatik tekrarlanır; `upload_invalid`,
  `upload_changed`, `media_not_found`, `media_already_used` ve depolama
  403'ünde bir kez otomatik yeni niyet; 429'da `Retry-After` geri sayımı ve
  "Tekrar dene" kilidi; `unsupported_content_type`/`upload_too_large`
  kalıcı hata; `invalid_observed_at` B adımında alanı işaretler; tür veya
  kategori hataları alanları temizler. Başarıda S09 açılır ve
  "Gözlemin alındı, doğrulanıyor." gösterilir. Taslak yalnız bellekte;
  oturum değişince atılır; geçici fotoğraf dosyaları başarı ve vazgeçmede
  silinir.
- S07a konum seçici (`/capture/location`): sabit merkez iğnesi, zoom
  düğmeleri, zoom 12'nin altında onay kapalı; sonuç yalnız bellekte
  `RawGpsFix` olarak döner (`manual`, belirsizlik yok). Konumum işareti ve
  koordinat yok; harita Türkiye'de (zoom 5) açılır.
- S26 tür seçici (`showSpeciesPicker`, w2-panel de kullanabilir): 350 ms
  gecikmeli arama (en az 2 harf/rakam: `q` ile tek sayfa, `limit=50`, imleç
  yok), göz atma modunda sayfalı liste, kategori çipleri ve isteğe bağlı
  kategori kilidi (uzman uzmanlıkları), endemik/korunan türlerde yanardöner
  çerçeve, bilgi simgesi S11'e gider.
- S08 Gözlemlerim (`/observations/mine`): durum çipleri, sayfalı liste,
  "(önerin)" ve "Tür belirlenmedi", herkese açık olmayanlarda simge,
  sola kaydırıp onaylayarak silme, bekleyen/incelenen öğe varken 15 sn'de
  bir 1. sayfanın kimliğe göre birleştirilerek yenilenmesi (en çok 10 dk,
  yalnız ekran görünürken).
- S09 gözlem ayrıntısı (`/observations/:observationId`): fotoğraf (S21'e
  açılır), tür (S11'e), durum çipi ve sahip metinleri, zaman çizelgesi,
  API_NOTES 9.3 sıklığında yoklama (1, 3, 5, 8, 12, 17, 25 sn, sonra 10 sn,
  2 dk'dan sonra 30 sn, 10 dk'da durur ve "beklenenden uzun sürüyor"
  yazar; ekran görünmezken istek atılmaz), otomatik doğrulamada "Güven: %87",
  istenen/uygulanan konum farkı, görünürlük değiştirme alt sayfası
  (`PATCH` yalnız değişen alanlarla), silme (404 de silinmiş sayılır),
  başkalarının gözlemlerinde menü ve zaman çizelgesi yok. Değişiklikler
  `observationChangesProvider` ile S08 listesine yansır.
- Konum gösterimi (`ObservationLocationView`, P6): gizli -> "Konum gizli";
  genelleştirilmiş -> API'nin hücre merkezi çevresinde çözünürlüğe göre
  boyutlanan yarı saydam daire, iğne yok, "Yaklaşık konum"; tam konum ->
  iğne; hassas/endemik/koruma altındaki veya türü bilinmeyen gözlemde
  yanıt "exact" dese bile iğne yok, yalnız "Yaklaşık konum" metni. Hiçbir
  yerde koordinat metni yok. Döşemeler `MAP_TILE_URL`'den, atıf metni
  dokununca `MAP_TILE_ATTRIBUTION_URL` açılır; testlerde
  `observationMapTilesEnabledProvider` ile döşeme yüklenmez.
- `lib/core/location/device_location.dart`: `DeviceLocationService`
  (geolocator; izin isteme, servis kapalı, zaman aşımı 15 sn) ve sahte
  modda sabit bir konum döndüren `FakeDeviceLocationService`. Sağlayıcı
  `lib/features/upload/upload_providers.dart` içinde.

**Gizlenenler / yapılmayanlar**
- "Arka planda devam et" (ilerleme panelini küçültme) ve kabukta
  `nav.uploadProgress` yok; yükleme sırasında panel ekranda kalır.
- İzin istekleri için özel Türkçe gerekçe diyaloğu yok; sistem diyaloğu
  kullanılıyor, reddedilince akış konum seçiciyle sürüyor.
- Konum hassasiyeti varsayılanı `generalized`; kullanıcının
  `/settings` içindeki `location_precision` değeri okunmuyor.
- S12'deki "Gözlemlerim" girişi w2-social'ın; o gelene kadar S08'e "Ekle"
  sekmesinin üst çubuğundaki simgeyle ulaşılıyor. S26 ve S09'daki tür
  bağlantıları w2-social'ın `AppRoutes.speciesDetail` rotasına, S09'daki
  kullanıcı satırı `AppRoutes.userProfile` rotasına gider.

**Kararlar**
- Hücre sınırı API'de olmadığı ve cihazda H3 hesaplanmadığı için
  genelleştirilmiş konum daire olarak çiziliyor (found-data'nın API eksiği
  maddesi).
- Görünürlükte Faz 4 ile "Takipçiler" seçeneği de sunuluyor.
- Yoklama süreleri saatten değil, art arda zamanlayıcı gecikmelerinden
  hesaplanıyor (testte sahte zamanla doğrulanabiliyor).

**Kalite kapıları**
- Birimin dosyalarında `flutter analyze`: 0 sorun.
- Birimin testleri: 36 geçti, 0 başarısız (yakalama denetleyicisi: istek
  sırası, varsayılan gövde, EXIF/elle konum, yeniden deneme kuralları,
  429 kilidi, oturum değişimi, geçici dosya silme; S07 ekran akışı ve
  S07-8; S07a-1; S26-1/2/3; S08-1/2/3; S09-1/2/3/4/5; görünürlük PATCH'i;
  yoklama takvimi; P6 kuralları; platform konum düzeltmeleri).
- Birim sonundaki tam çalıştırma: `flutter analyze` yalnız w1-feed'in
  `test/features/posts/http_post_repository_test.dart` dosyasında 3 bilgi;
  `flutter test --concurrency=2` 288 geçti, 0 başarısız.
  `tool/check_forbidden.dart`: bulgu yok.

## w2-map: Keşif haritası (D5) (2026-12-18)

**Çalışanlar**
- S06 "Harita" sekmesi (`MapScreen`, kabuk iskeletinin yerine):
  flutter_map, `MAP_TILE_URL` döşemeleri, her zaman görünen ve dokununca
  `MAP_TILE_ATTRIBUTION_URL` adresini açan atıf (`map.attribution`,
  url_launcher). Harita Türkiye'de (zoom 5) açılıyor, döndürme kapalı.
- Katmanlar (`map.layer.points`, `map.layer.heatmap`, ikisi de açık):
  `GET /map/heatmap` hücreleri yoğunluğa göre zümrüt -> camgöbeği ->
  kehribar renkli yarı saydam daireler (log ölçek, API_NOTES 12.5);
  hücreye dokununca "Bu bölgede {n} doğrulanmış gözlem"
  (`map.cellTooltip`). `GET /map/observations` `mode`'a göre: `points`
  -> tam konumlu noktalar tür küçük resimli yuvarlak işaret
  (`map.point.<id>`), genelleştirilmiş noktalar iğnesiz yarı saydam alan
  (`map.area.<id>`); `clusters` -> sayılı daire (`map.cluster.<h3>`),
  dokununca küme merkezine zoom + 2. Noktaya/alana dokununca alt kart
  (fotoğraf, tür adı, gözlem tarihi, "Yaklaşık konum" notu, "Detay" ->
  `AppRoutes.observationDetail`). Hiçbir yerde koordinat metni yok.
- Filtreler: kategori çipleri (`GET /species/categories`, "Tümü"), ay
  seçici (yalnız ısı haritası, `month`), tür filtresi (w1-capture'ın
  `showSpeciesPicker` seçicisi; etkin tür çipi ve kaldırma düğmesi).
  Hassas/endemik/korunan tür seçilince nokta isteği hiç gönderilmiyor ve
  "Bu tür hassas olduğu için yalnızca yoğunluk haritasında gösterilir."
  (`map.sensitiveInfo`) görünüyor.
- İstek disiplini (API_NOTES 12): kamera durduktan 500 ms sonra istek
  (araya giren hareket öncekini iptal eder), görünür alan her yönde %25
  genişletilip -180..180 / -85..85 aralığına kırpılıyor, dışa doğru 4
  ondalığa yuvarlanıyor; `zoom` tam sayı; 180 dereceden geniş ya da tarih
  çizgisini aşan görünümde istek yok, "Daha fazla yakınlaştır"
  (`map.zoomIn`); 422 `bbox_too_large` de aynı ipucu. Katman başına
  bellekte 20 girdilik LRU önbellek (ısı haritası 120 sn, noktalar 60 sn;
  aynı zoom ve önbellekteki genişletilmiş kutu yeni görünümü kapsıyorsa
  istek yok). 429'da çizili katmanlar kalıyor, `Retry-After` dolana kadar
  hiç harita isteği yok, bant (`map.rateLimited`) ve süre dolunca kendiliğinden
  yenileme. Diğer hatalarda satır içi hata ve "Tekrar dene"
  (`map.error.retry`). Eski görünüm için gelen yanıtlar atılıyor.
- Savunma katmanı (P6): endemik, korunan ya da konumu hassas türün noktası
  sunucu gönderse bile çizilmiyor; genelleştirilmiş noktalar asla iğne
  değil.
- Açıklama alt sayfası (`map.legendButton` -> `map.legend`) ve liste
  görünümü (`map.listToggle` -> `map.list`): ısı haritası özeti
  "{n} bölgede toplam {m} gözlem", noktalar (dokununca S09), kümeler
  (dokununca haritada küme), en yoğun 10 hücre; ek istek yok.
- Boş görünüm bandı "Bu alanda henüz doğrulanmış gözlem yok."
  (`map.empty`), yükleniyor çizgisi (`map.loading`).
- S11 için genel giriş: `showSpeciesOnMap(context, ref, SpeciesSummary)`
  (`lib/features/map/presentation/show_on_map.dart`) tür filtresini koyup
  haritayı Türkiye'ye sığdırarak Harita sekmesine geçer (w2-social'ın
  "Haritada göster" düğmesi bunu çağırabilir).
- Sahte sunucu (`lib/fake_api/map/`): `FakeMapRepository` çekirdek
  `FakeBackend` dünyasından sunucu kurallarıyla yanıt veriyor
  (doğrulanmış, herkese açık, gizli olmayan konumlar; ısı haritasında
  hassas türler de var, noktalarda yok; zoom'a göre çözünürlük 4/5/6;
  500'den fazla noktada kümeler; kategori/tür/ay filtreleri; geçersiz
  `bbox` 422). Testler için `mapFakeOverrides(backend)` (döşemeleri de
  kapatır).

**Kararlar**
- **H3 yok, daireler:** `h3_flutter` eklenmedi (Android derlemesi bu
  ortamda ortak CPU'yu uzun süre meşgul eder, `flutter test` yerel
  kütüphaneyi yükleyemez ve w1-capture S09'da da daire çiziyor). Hücreler
  API'nin verdiği hücre merkezi çevresinde, çözünürlüğün ortalama H3
  yarıçapıyla daire olarak çiziliyor; küçük yakınlaştırmada görünür kalsın
  diye en az 7 px (ısı haritası) / 11 px (gözlem alanı). Hücre
  çözünürlüğü yanıttaki `resolution` (ısı haritası) ya da H3 kimliğinin
  ikinci hanesinden (nokta hücresi) okunuyor.
- `GET /map/discoverable` ve `GET /map/recent` kullanılmıyor (BRIEF:
  `near` yok); alt sayfa ve "Konumuma git" yok, cihaz konumu haritada hiç
  okunmuyor.
- Harita işlemleri isteğe bağlı kimlik doğrulamalı; uygulama oturum açık
  olduğundan belirteci gönderiyor (sözleşme testi `security` dolu
  işlemleri böyle istiyor). Sahte sunucu belirteç denetlemiyor.
- Isı haritasının Faz 4 `sensitivity` filtresi kullanılmıyor (varsayılan
  `all`); hassas türler zaten yalnız bu katmanda.
- Tür filtresi kamera hareketleri gibi 500 ms gecikmeyle uygulanıyor
  (aynı anda kamera da kıpırdarsa tek istek çifti gider).

**Gizlenen / yapılmayanlar**
- Alt sayfa ("Burada keşfedilebilir" / "Son gözlemler"), "Bu bölge için
  göster" çipi ve "Konumuma git" (API_EKSIKLERI.md).
- 429 bandında saniye saniye geri sayım yok; bant ilk süreyi gösteriyor ve
  süre dolunca kendiliğinden kalkıyor.
- Altıgen çokgen yerine daire (yukarıdaki karar).

**Kalite kapıları**
- Birimin dosyalarında `flutter analyze`: 0 sorun.
- Birimin testleri (`test/features/map/`): 31 geçti, 0 başarısız (DTO
  ayrıştırma gerçek sunucu biçimiyle, `bbox` genişletme/yuvarlama/kırpma,
  tarih çizgisi, HTTP deposu yol/sorgu/`near` yok/Bearer/429, sahte depo
  kuralları (hassas türler yalnız ısı haritasında, filtreler, kümeler,
  422), denetleyici S06-1/2/5/6/8, `bbox_too_large`, hata ve yeniden
  deneme, hassas nokta düşürme, katman ve filtre değişimleri, önbellek;
  ekran: noktalar/alanlar/ısı haritası, nokta kartı -> S09, liste
  görünümü -> S09, hassas tür bilgisi ve filtre kaldırma, kategori çipi ve
  açıklama, çevrimdışı hata ve "Tekrar dene").
- `tool/check_forbidden.dart`: bulgu yok.
- Birim sonundaki tam çalıştırma (w2-panel ve w2-social o sırada
  sürüyordu): `flutter analyze` 166 sorun, hepsi w2-panel dosyalarında
  (`lib/features/review`, `support`, `notifications`, `help`: henüz
  üretilmemiş `panel*` ARB anahtarları ve 1 bilgi); `flutter test
  --concurrency=2` 389 geçti, 13 atlandı, 8 başarısız (hepsi w2-social'ın
  `test/features/social/social_screens_test.dart` dosyasında). Harita
  dosyalarında sorun yok.

## w2-social: Ansiklopedi, profiller ve sosyal grafik (D3, D6) (2026-12-18)

**Çalışanlar**
- S10 tür ansiklopedisi (`/species`, `SpeciesScreen`): 350 ms gecikmeli
  arama (en az 2 harf/rakam; daha kısa metinde istek yok ve "Aramak için en
  az 2 harf yaz"; aramada `q` ile tek sayfa, `limit=50`, hiç `cursor`
  yok), "Tümü" ile başlayan kategori çipleri (yerel kategori simgeleri),
  "Endemik" ve "Koruma altında" süzgeçleri, sayfalı liste, endemik/korunan
  türlerde yanardöner çerçeve, IUCN çipi (LC/NE hariç), boş göz atma ve boş
  arama metinleri, 422 `invalid_search_query` hata ekranı yerine ipucu.
- S11 tür ayrıntısı (`/species/:speciesId`): başvuru görselleri (birincil
  önce, kaydırmalı) ve "Fotoğraf: … (lisans)" + kaynak bağlantısı, adlar,
  kategori/Endemik/Koruma altında/IUCN çipleri, "Hassas tür: konumu
  genelleştirilir", endemik bölge, açıklama, boş alanları atlayan
  sınıflandırma, 12 aylık etkinlik şeridi, 5 adımlı nadirlik, GBIF
  bağlantısı (dış tarayıcı), tür kaydetme (`GET/PUT/DELETE
  /species/{id}/bookmark`, iyimser, hata olursa geri alınır) ve türün
  herkese açık gözlemleri (`GET /species/{id}/observations`, w1-feed'in
  `ObservationCard`'ı ile, konum yalnız metin). 404 -> "Tür bulunamadı.".
- S12 kendi profil (`OwnProfileScreen`, temel iskeletin yerine): `UserMe`
  ile ad/avatar, `GET /users/{id}` ile gönderi/takipçi/takip sayıları
  (takipçi ve takip edilen listelerine açılır), hakkımda ve konum etiketi,
  rol çipi, `GET /journal/summary` toplamları; "Gözlemlerim" (S08),
  "Profili düzenle" (`AppRoutes.accountEdit`), yalnız uzmana "Uzman
  Paneli"; bildirim zili (`notificationsUnreadCountProvider` rozetiyle).
  Menü (`profile.menu`): Ayarlar, Uygulama ayarları, Bildirimler, Takip
  istekleri, Engellenen hesaplar, Şikayetlerim, Tür ansiklopedisi, Tüm
  rozetler, Etkinlikler (`AppRoutes.hub`), Uzman Paneli (yalnız uzman),
  Yardım, Destek, Çıkış yap. Sekmeler: Gönderiler (`GET
  /users/{id}/posts`, `PostCard`), Ajanda (`GET /journal`, ay başlıkları,
  "İlk keşif" çipi, dokununca S09), Rozetler (`GET /badges/mine` + `GET
  /badges`: kazanılanlar önce, kazanılmayanlar soluk ve açıklama/ölçüt
  metniyle, yarışma adı S16'ya açılır, "x{n}"), Kaydedilenler (w1-feed'in
  `SavedItemsList`'i).
- S13 başka kullanıcının profili (`/users/:userId`): başlık ve sayılar,
  "Takip et" / "Takip ediliyor" (onaylı takibi bırakma) / "İstek
  gönderildi" (dokununca istek geri çekilir), "Seni takip ediyor",
  "Mesaj" (`AppRoutes.conversationWithUser`), menüde Engelle (onaylı;
  ardından "Bu kullanıcıyı engelledin." ve "Engeli kaldır", akış önbelleği
  yenilenir) ve Şikayet et. `content_visible: false` ise yalnız başlık,
  takip düğmesi ve "Bu hesap gizli…". 404 -> "Bu profil
  görüntülenemiyor.". Kendi kimliğiyle açılınca S12 gösterilir.
- Takipçiler / takip edilenler (`/users/:userId/followers|following`),
  kendi takipçilerinde onaylı "Çıkar" (`DELETE /me/followers/{id}`);
  takip istekleri (`/follow-requests`, kabul et / reddet); engellenen
  hesaplar (`/blocked-users`, engeli kaldır; hesabı kapanmış kullanıcı
  nötr "Kullanıcı"); "Şikayetlerim" (`/my-reports`, hedef türü, neden,
  durum çipi, tarihler); S14 rozet kataloğu (`/badges`, ölçüt metinleri,
  kazanılanlarda onay işareti).
- Yeniden kullanılabilir şikâyet alt sayfası:
  `showReportSheet(context, ReportTarget.user|post|comment|observation|message(id))`
  (`lib/features/social_graph/presentation/report_sheet.dart`): neden
  seçimi zorunlu, isteğe bağlı açıklama (en çok 2000), `POST /reports`,
  başarıda "Şikayetin alındı. Moderatörler inceleyecek." ve
  "Şikayetlerim" listesi yenilenir; hata alt sayfada gösterilir.
- Sahte sunucu (`lib/fake_api/graph/`, `FakeGraphWorld.of(backend)`,
  `reseed` ile sıfırlanır): demo kullanıcısı uzman ve Elif'i takip ediyor,
  ikisi de onu takip ediyor, gizli profilli `can.demir`'den bekleyen bir
  takip isteği ve "İnceleniyor" durumunda bir şikâyet var. Kurallar:
  herkese açık olmayan profile takip `pending`; engel iki yöndeki takibi
  siler ve iki tarafa da 404 `user_not_found`; içerik görünmüyorsa
  takip listeleri ve günlük 404; başkasının günlüğünde yalnız herkese
  açık doğrulanmış gözlemler; "ilk keşif" tür başına bir kez; rozetler
  günlük toplamlarından (6 rozetlik katalog, ikisinde `description_tr`
  boş: ölçüt metni sınanıyor). Testler için `graphFakeOverrides(backend)`.

**Kararlar**
- Gizli bir profilin sahibini engelledikten sonra API profil için 404
  döndüğünden "engelledin" durumu oturum boyunca yerel bir kümede
  (`sessionBlockedUsersProvider`) tutuluyor; kalıcı liste "Engellenen
  hesaplar" ekranında.
- Profil başlığındaki ad ve avatar kendi profilde `UserMe`'den geliyor
  (profil düzenleme sonrası hemen güncel); oturum kullanıcısı değişince
  `GET /users/{id}` yeniden çekiliyor.
- Başka kullanıcının rozet sekmesinde yalnız kazanılanlar gösteriliyor;
  kataloğun soluk gösterimi yalnız kendi profilde.
- S10 kartları ızgara yerine resimli liste satırı (daha basit, aynı
  bilgiler ve anahtarlar).

**Gizlenen / yapılmayanlar**
- S11'deki "Haritada göster" ve "Bunu gözlemledim" düğmeleri yok:
  harita (w2-map) ve yakalama (w1-capture) ekranları rota üzerinden tür
  parametresi almıyor.
- `nav.species` uygulama çubuğu düğmesi akış (w1-feed) ve harita (w2-map)
  ekranlarında yok (bu birimin dosyaları değil); ansiklopediye profil
  menüsündeki "Tür ansiklopedisi" ile ulaşılıyor. Sahipleri tek satırla
  `context.push(AppRoutes.species)` ekleyebilir.
- S12 "Envanter" sekmesi (kategori bazında tür dökümü) yok; toplamlar
  başlıkta gösteriliyor.
- Gönderi, yorum, gözlem ve mesaj kartlarında "Şikayet et" girişleri
  sahip birimlerin dosyalarında; `showReportSheet` hazır, bu birim yalnız
  kullanıcı şikâyetini bağladı.

**Kalite kapıları**
- `flutter analyze lib/features/encyclopedia lib/features/profile
  lib/features/social_graph lib/fake_api/graph test/features/social
  lib/app/router.dart`: 0 sorun.
- Birimin testleri (`test/features/social/`): 32 geçti, 0 başarısız (DTO
  ayrıştırma gerçek sunucu biçimleriyle, HTTP depoları yöntem/yol/gövde ve
  herkese açık rozet kataloğunda yetkisiz istek, sahte sunucu kuralları:
  gizli profile istek, kabul/ret, takipçi çıkarma, engel, şikâyet,
  günlük görünürlüğü, rozetler, `reseed`; ekran testleri: S12 menüsü ve
  uzman paneli, ajanda ve rozetler, S13 takip/gizli profil/engelle-kaldır/
  404, S10-1/2/3, S11 aylar ve kaydetme, 404, takip istekleri, takipçi
  çıkarma, engellenenler, şikâyet gönderme ve "Şikayetlerim", S14-1).
- Gerçek sunucuya karşı yalnız okuyan çağrılar (profil, takipçiler, takip
  edilenler, istekler, engeller, şikâyetlerim, günlük, özet, rozetler,
  katalog) HTTP depolarıyla ayrıştı; takip/geri alma ve olmayan isteği
  kabul (404 `follow_request_not_found`) kontrol hesabıyla iz bırakmadan
  denendi. Şikâyet gönderme gerçek sunucuda denenmedi (moderasyon
  kuyruğunu değiştirmemek için).

## w2-panel: Bildirimler, yardım, destek ve uzman paneli (D8) (2026-12-18)

**Çalışanlar**
- S22 Bildirimler (`/notifications`): en yeniden eskiye sayfalı liste,
  "Yalnızca okunmamışlar" anahtarı (`unread_only=true`), okunmamış satırda
  renkli arka plan ve nokta (`notifications.unread.<id>`), satıra dokununca
  iyimser `POST /notifications/{id}/read` (hata olursa geri alınıyor, 404
  satırı sessizce siliyor) ve hedef ekran, "Tümünü okundu işaretle"
  (`POST /notifications/read-all`). Metinler 14 türün hepsi için (`actor`
  varsa adıyla, yoksa adsız), bilinmeyen tür "Yeni bildirim". Hedefler:
  gözlem türleri S09, gönderi/yorum türleri gönderi ayrıntısı, mesaj
  sohbet, takip istekleri, yeni takipçi profil, rozet Profil sekmesi,
  yarışma sonucu S16, duyuru S15, destek yanıtı talep ayrıntısı. Hedef rota
  kayıtlı değilse (`findMatch` hatası) yalnız okundu işaretleniyor.
- Okunmamış rozeti: `notificationsShellSyncProvider`
  (`NotificationsBadgeController`) `GET /notifications/unread-count`'u kabuk
  açılınca, uygulama öne gelince, ön plandayken 60 sn'de bir ve S22 okundu
  işaretleyince çağırıyor; arka planda istek yok; yalnız oturum açıkken.
  Sayı found-ui'nin `notificationsUnreadCountProvider`'ına yazılıyor
  (Profil sekmesi ve w2-social'ın profil menüsü).
- `HomeShell` (`lib/app/home_shell.dart`, wave-1 raporundaki ek görev):
  `build` içinde `messagesShellSyncProvider` (w1-messages) ve
  `notificationsShellSyncProvider` izleniyor; Mesajlar rozeti de
  açılıştan itibaren doluyor.
- Yardım (`/help`): "Kullanım kılavuzu" (`GET /help/guide?lang=tr`,
  bölümler açılır kartlarda, basit Markdown: paragraf, `- ` madde, `1. `
  numara, `**kalın**`) ve "Doğrulama kuralları"
  (`GET /help/verification-rules?lang=tr`: adımlar ve ağırlıkları, eşikler,
  durumlar, ret nedenleri, konum gizliliği). Oturum boyunca önbellekte.
  Üst çubukta "Destek" girişi.
- Destek (`/support`, `/support/new`, `/support/tickets/:ticketId`):
  talep listesi (durum ve konu çipi, "Yanıt geldi"), yeni talep (konu
  çipleri, tek satır başlık 3-200, açıklama 10-5000, istemci doğrulaması;
  409 `too_many_open_tickets` Türkçe), ayrıntı (metin, ekip yanıtı ya da
  "Henüz yanıt yok", onaylı "Talebi kapat"; 409 `ticket_closed`, 404
  `ticket_not_found`).
- S23 Uzman paneli (`/review`, yalnız uzman; yönlendirme found-ui'de):
  "Tümü" + `UserMe.specialties` kategori çipleri (adlar
  `speciesCategoriesProvider`'dan), uzmanlığı olmayan uzmana not, satırda
  küçük resim, tahmin ve güven yüzdesi, kullanıcı önerisi, neden çipleri
  (bilinmeyen kod olduğu gibi), "Hassas", bekleme süresi. 403
  `permission_denied` profile döner ve `GET /auth/me` yeniler.
- S24 İnceleme ayrıntısı (`/review/:observationId`): yakınlaştırılabilir
  görsel (yüklenemezse ayrıntı bir kez yeniden çekiliyor), tahminler,
  toplam skor, dış referans (Eşleşti/Eşleşmedi/Belirsiz), habitat (alan
  içi / km uzaklık, mevsim), konum bölgesi (`location.region` daire olarak,
  iğne yok, "Konum bölgesi (yaklaşık 36 km²)"; `location.public` için
  w1-capture'ın `ObservationLocationView`'ı hassas kuralla), EXIF farkı
  yalnız km, bilgiler, benzer görseller ve doğrulama geçmişi (kapalı),
  1000 karakterlik not. Karar çubuğu: "Onayla" iki dokunuş (onay
  `reviewDetail.confirm`), "Türü düzelt" S26 (w1-capture'ın
  `showSpeciesPicker`, uzmanlık kilidi ve varsayılan kategori) + onay,
  "Reddet" neden (`reviewDetail.reason.<kod>`) + onay. Gövdede yalnız
  seçilen eylemin anahtarları; boş not gönderilmiyor; tür yoksa "Onayla"
  kapalı ve ipucu. Başarıda "Karar kaydedildi" (+ kopya sayısı), öğe
  kuyruktan çıkıyor ve sıradaki öğe açılıyor. Hatalar: 404/409
  `not_reviewable` çıkar ve sıradakine geçer, 403 `own_observation` geri
  döner, 409 `stale_version` ayrıntıyı yeniden çeker (not korunur, otomatik
  yeniden gönderim yok), 422 tür hataları Türkçe.
- Sahte sunucu (`lib/fake_api/panel/`): `FakePanelWorld` (ilk kullanımda
  ve `reseed` sonrasında tohumlanıyor): demo kullanıcısına 10 çeşit
  bildirim (doğrulandı, reddedildi, incelemede, rozet, yarışma sonucu,
  destek yanıtı, yeni takipçi, takip isteği, beğeni), uzmana iki bildirim;
  iki destek talebi (biri yanıtlı); yeni talebe 20 sn sahte zaman sonra
  ekip yanıtı ve bildirim; en çok 10 açık talep; yardım içeriği; uzman
  kuyruğu `FakeBackend`'in `expert_review` gözlemlerinden (kapsam:
  uzmanlık veya kategorisiz, kendi gözlemi hariç, eskiden yeniye),
  `version_id` kilidi, onay/düzeltme/ret gözlemi gerçekten değiştiriyor ve
  sahibine bildirim yazıyor. Testlerde `panelFakeOverrides()`.

**Kararlar**
- Bildirim referansları için kendi küçük sınıflarım
  (`NotificationBadgeRef`, `NotificationContestRef`,
  `NotificationAnnouncementRef`); hub/profil birimlerinin DTO'larıyla ad
  çakışması yok.
- Bölge altıgeni yerine daire (cihazda H3 yok; API_EKSIKLERI.md).
- Yardım içeriği her zaman `lang=tr` ile isteniyor.
- Destek yanıtı tek alan (`response`); yazışma API'de yok (API_EKSIKLERI.md).

**Gizlenen / yapılmayanlar**
- Destek talebinde yazışma ve talep düzenleme (API'de yok).
- S24'te türü düzeltme akışının ekran testi yok (S26 seçicisi w1-capture'da
  test edildi; gövde birim testinde doğrulandı).

**Kalite kapıları**
- `flutter analyze lib/features/{notifications,help,support,review}
  lib/fake_api/panel lib/app test/features/panel`: 0 sorun.
- Birimin testleri (`test/features/panel/`): 24 geçti, 0 başarısız (DTO
  ayrıştırma gerçek sunucu biçimiyle, bildirim metinleri ve hedefleri,
  karar gövdeleri, HTTP depoları yol/sorgu/gövde ve kararın yeniden
  gönderilmemesi, sahte sunucu kuralları, S04 rozet takvimi, S22/yardım/
  destek/S23/S24 ekran testleri).
- Birim sonundaki tam çalıştırma: `flutter analyze` 0 sorun;
  `flutter test --concurrency=2` 403 geçti, 14 atlandı, 0 başarısız;
  `tool/check_forbidden.dart --no-git`: bulgu yok.
- Gerçek sunucu (yalnız okuma): Ayşe'nin 50 bildirimi (tüm türler
  tanındı), Zeynep'in destek talepleri, Elif'in uzman kuyruğu ve inceleme
  ayrıntısı, kılavuz ve doğrulama kuralları DTO'larla sorunsuz ayrıştı;
  tohum verisini değiştirmemek için karar ve talep oluşturma gerçek
  sunucuda denenmedi (gövdeler birim testlerinde doğrulandı).
- Birim sonundaki tam çalıştırma: `flutter analyze` 0 sorun;
  `flutter test --concurrency=2` 403 geçti, 14 atlandı, 0 başarısız
  (w2-map bölümünde anılan `social_screens_test.dart` hataları, dosya
  yazılırken alınmış ara durumdu; giderildi). `tool/check_forbidden.dart`:
  bulgu yok.

## w2-hub: Yarışmalar, duyurular, etkinlikler ve gerçek sunucu denetimi (2026-12-18)

**Çalışanlar**
- S15 Etkinlikler (`AppRoutes.hub`, profil menüsündeki "Etkinlikler"
  girişinden ve bildirimlerden açılıyor): üç sekme. "Yarışmalar" Aktif /
  Yakında / Geçmiş bölümleriyle (`GET /contests?status=active|upcoming|past`,
  sayfalı liste): kapak, başlık, durum çipi, cihaz saatinden kaba süre
  ("3 gün kaldı", "5 gün sonra başlıyor", bitiş tarihi), katılımcı sayısı,
  bölge, "Yalnızca endemik türler", ödül rozeti simgesi. "Duyurular"
  (`GET /announcements`, API sırası, sabitlenene iğne simgesi, tür çipi,
  gövdenin ilk iki satırı). "Etkinlikler" Yaklaşan / Geçmiş
  (`GET /events?when=...`): tür ve durum çipi (iptal üstü çizili), tarih
  aralığı, yer adı. Tüm boş durum metinleri SCREENS.md'deki gibi.
- S16 yarışma ayrıntısı (`/contests/:slug`): geri sayım yalnız monoton
  saatle (`seconds_remaining` yanıt anından), sıfıra inince 5 sn sonra,
  durum değişene kadar 30 sn'de bir yeniden çekme; bitmiş yarışmada
  "Sonuçlar hesaplanıyor" / "Sonuçlar açıklandı". Puanlama, kategori adları
  (tür API'sinin kategorilerinden), bölge, kişi başı sınır, ödül rozeti
  kartı, açıklama, açılır "Katılım şartları". Katılınca `contest.me`
  (puan, sıra, gözlem sayısı, kazanan simgesi, "Gözlemlerim" ve "Liderlik
  tablosu"); katılmamış ve `scheduled`/`active` ise "Katıl"
  (`POST /contests/{slug}/join`, istek sürerken kapalı, ardından
  "Katıldın! ..." metni). 409 `contest_closed` mesajı gösterip ayrıntıyı
  yeniden çekiyor; 404 `contest_not_found` "Yarışma bulunamadı.".
- S17 liderlik tablosu (`limit=100`): "Canlı" / "Kesin sonuçlar",
  `user: null` için dokunulamayan "Gizli katılımcı", kullanıcının satırı
  vurgulu, listede değilse altta sabit "Senin sıran", kesinleşmemişken ekran
  açıkken 30 sn'de bir yenileme.
- S18 yarışmadaki gözlemlerim: küçük resim, tür adı, giriş durumu çipi,
  yalnız `counted` için "+n puan", gözlem tarihi; `observation: null`
  "Gözlem artık mevcut değil"; satır S09'u açıyor. Konum hiç gösterilmiyor.
- S19 duyuru ayrıntısı (`/announcements/:announcementId`): listeden `extra`
  ile gelen nesne, yoksa Faz 4'teki `GET /announcements/{announcement_id}`.
  Gövde düz metin, satır sonları korunuyor, yalnız `https://` bağlantıları
  dokunulabilir (dış tarayıcı); bağlı yarışma ve etkinlik düğmeleri.
- S20 etkinlik ayrıntısı (`/events/:slug`): kapak, tür/durum, tarih
  aralığı, yer adı, buluşma noktası için zoom 13'te etkileşimsiz küçük
  harita ve işaret (koordinat metni ve yol tarifi yok; döşemeler w1-capture'ın
  `ObservationTileLayer` ve atıf etiketiyle), açıklama, bağlı yarışma kartı,
  kazananlar (`winners_summary` yoksa blok gizli), 3 sütunlu arşiv
  galerisi `position` sırasıyla, dokununca S21.
- Sahte sunucu (`lib/fake_api/hub/`): `FakeHubWorld.of(backend)` dört
  yarışma (aktif, yakında, kesinleşmiş, arşivde; durum sahte saate göre
  hesaplanıyor), dört duyuru (biri sabit), üç etkinlik (buluşma noktalı
  arazi gezisi, iptal edilmiş çevrim içi atölye, galerili ve kazananlı
  tören). Kurallar: katılım idempotent, kapalı yarışmada 409
  `contest_closed`, bilinmeyen slug 404; gizli profiller liderlikte
  `user: null`; demo kullanıcısı kesinleşmiş yarışmanın kazananı (iki
  sayılan, bir sayılmayan giriş). `reseed` ile sıfırlanıyor; testler için
  `hubFakeOverrides(backend)`.

**Gerçek sunucu denetimi (BRIEF 8)**
- `test/real_backend/real_backend_test.dart`: `CIRCUIF_REAL_BACKEND_URL`
  yoksa atlanıyor. Hesaplar dosyada değil, ortam değişkenlerinde
  (`CIRCUIF_REAL_BACKEND_EMAIL`/`_PASSWORD`, isteğe bağlı
  `CIRCUIF_REAL_BACKEND_FROZEN_EMAIL` ve yazma için
  `CIRCUIF_REAL_BACKEND_WRITE_EMAIL`/`_PASSWORD`). Uygulamanın HTTP
  depolarını gerçek `ApiClient` ve `SessionController` ile çalıştırıyor.
- Okuma: oturum açma ve `me`, dondurulmuş hesapta tipli hata (yeniden
  etkinleştirilmeden), türler (kategoriler, liste, sayfa 2, arama, her
  türün ayrıntısı ve gözlemleri, yer imi durumu), gözlemlerim ve her
  gözlemin ayrıntısı, ev ve keşfet akışı (sayfa 2 dahil), gönderi ayrıntısı,
  yorumlar ve yanıtlar, kaydedilenlerin üç filtresi, kullanıcının
  gönderileri, ayarlar, bildirim tercihleri, hesap, gelen kutusu ve arşiv,
  sohbet, geçmiş, tek mesaj, okunmamış sayısı, eşitleme (imleçle iki tur),
  tüm yarışma/duyuru/etkinlik uç noktaları, kapalı yarışmaya katılımda 409.
- Yazma (kontrol hesabıyla, her şey geri siliniyor): not gönderisi (beğeni,
  kaydetme, yorum ve silme, düzenleme, silme), `post` amaçlı fotoğraf
  yükleme ve fotoğraf gönderisi, `avatar` amaçlı yükleme, profil fotoğrafı
  koyma ve kaldırma, tür yer imi ekleme/kaldırma, ayarlar / bildirim
  tercihi / profil için aynı değerle PATCH, yanlış şifrede
  `invalid_credentials`, `observation` amaçlı yükleme (EXIF GPS fikstürden
  okunuyor, dosyada koordinat yok), `POST /observations` (202 `pending`),
  ayrıntı, görünürlük PATCH'i ve silme.
- Sonuç: 8 tohum hesabının (kullanıcı, uzman, moderatör, gizli profil,
  dondurulmuş) hepsiyle okuma denetimi ve yazma denetimi geçti; dalga 1
  birimlerinin ve çekirdeğin HTTP katmanında DTO veya istek uyumsuzluğu
  bulunmadı. Mesaj gönderme, yarışmaya katılma ve kayıt tohum verisini
  değiştireceği için gerçek sunucuda denenmedi (birim testlerinde var).
- Düzeltme: `ObservationCreate.toJson` (çekirdek, `lib/core/models`)
  değeri olmayan isteğe bağlı alanları (`altitude_m`,
  `coordinate_uncertainty_m`, `category_code`, `suggested_species_id`,
  boş `note`) artık hiç göndermiyor (SCREENS.md S07-3); test
  `test/core/models/observation_create_body_test.dart`.

**Kararlar**
- Yarışma listesi `ContestPageOut` olarak ayrıştırılıyor, sayfalayıcıya
  `CursorPage` olarak veriliyor (`server_time` liste kartlarında
  kullanılmıyor; kaba süre cihaz saatinden, SCREENS.md S15).
- Sahte sunucuda sıra, liste içindeki konum (eşit puanda önce katılan
  önde); gerçek sunucu da konumsal sıra döndürüyor.
- `MeetingPointOut` yalnız haritadaki işaret için tutuluyor, `toString`
  koordinat yazmıyor.

**Kalite kapıları**
- `flutter analyze lib/features/hub lib/fake_api/hub test/features/hub
  test/real_backend`: 0 sorun.
- Birimin testleri: 26 hub testi (DTO ayrıştırma gerçek sunucu
  biçimleriyle, HTTP istek yolları/sorguları/gövdesiz katılım/409, sahte
  sunucu kuralları, S15-1/2/3, S16-1/2/3/4, S17-1/2, S18-1, S19-1, S20-1/2)
  ve 2 `ObservationCreate` gövde testi: hepsi geçti. Gerçek sunucu denetimi
  (ortam değişkenleriyle): 14 geçti.
- Tam çalıştırma: `flutter analyze` 0 sorun; `flutter test
  --concurrency=2` 403 geçti, 0 başarısız (14 gerçek sunucu testi ortam
  değişkeni olmadığı için atlandı). `tool/check_forbidden.dart`: bulgu yok.

## final-integration: bütünleştirme ve teslim (2026-12-18)

**Birimler arası bağlantılar (tamamlandı)**
- S11 tür sayfası: "Haritada göster" (`speciesDetail.showOnMap`,
  w2-map'in `showSpeciesOnMap` girişiyle Harita sekmesine tür süzgeciyle
  geçer; hassas/endemik türde yalnız ısı haritası) ve "Bunu gözlemledim"
  (`speciesDetail.observe`, Ekle sekmesini türü önceden seçili açar).
- Yakalama akışı: `CaptureController.preselectSpecies` /
  `clearPreselectedSpecies`; A adımında silinebilir "Tür: …" çipi
  (`capture.preselectedSpecies`); sonraki taslak türü ve kategorisini
  alır. İnceleme adımındayken çağrılırsa taslağın türü değişir.
- Yeni gözlemlerin konum hassasiyeti artık kullanıcının ayarından
  (`GET /settings` `location_precision`) geliyor:
  `newObservationLocationVisibilityProvider` (`upload_providers.dart`),
  Ekle ekranı açıkken ayarları yüklü tutuyor; ayar henüz yüklenmediyse
  ya da okunamadıysa varsayılan "Yaklaşık konum" (generalized). Sunucu
  varsayılanı "Tam konum" olduğundan sahte moddaki demo hesabında yeni
  gözlemler "Tam konum" ile başlar; hassas türleri sunucu yine
  genelleştirir.
- Akış ve Harita üst çubuklarında tür ansiklopedisi (`nav.species`) ve
  okunmamış rozetli bildirim zili (`nav.notifications`,
  `nav.unreadBadge`), ortak widget'lar `lib/app/nav_actions.dart`.
- "Şikayet et" (w2-social'ın `showReportSheet`'i): başkasının gönderi
  kartı menüsü (`<önek>.menu.<id>` -> `<önek>.menu.report.<id>`),
  başkasının yorumları (`postDetail.reportComment.<id>`; yorum eylemleri
  dar ekranda taşmasın diye `Wrap`), başkasının gözlemi (S09 menüsü
  `obsDetail.menu` -> `obsDetail.report`; sahip eylemleri yalnız sahibe) ve
  karşı tarafın mesajı (uzun bas -> `chat.report.<id>` -> şikâyet alt
  sayfası). Kendi içeriğinde şikâyet girişi yok.
- Doğrulananlar (değişiklik gerekmedi): S09'da tür adı S11'e, kullanıcı
  satırı profile gider (kendi kimliği S12'yi açar); S12'de "Gözlemlerim"
  girişi var; Mesajlar ve bildirim rozetleri `HomeShell` açılışından
  itibaren doluyor; profil menüsünün her girişi kayıtlı bir rotaya gidiyor;
  `routes.dart`'taki her ekran yolu arayüzden açılabiliyor, iskelet ekran
  kalmadı.
- `RegisterRequest.toJson` boş ya da `null` görünen adı artık hiç
  göndermiyor (testi `test/core/models/dto_parsing_test.dart`).
- Android: kamera eklentisinin video için eklediği `RECORD_AUDIO`,
  `WRITE_EXTERNAL_STORAGE` (ve ondan türeyen `READ_EXTERNAL_STORAGE`)
  izinleri `tools:node="remove"` ile kaldırıldı (uygulama yalnız
  `enableAudio: false` ile fotoğraf çekiyor, galeriye sistem seçicisiyle
  erişiyor). Kalan izinler: TASK.md 4.1'dekiler ve `connectivity_plus`'ın
  `ACCESS_NETWORK_STATE`'i.

**D9 uçtan uca test**
- `integration_test/app_flow_test.dart` (sahte mod, Linux masaüstü):
  giriş -> akış -> başkasının yayımlanmış bir gönderisini beğenme (sahte
  sunucuda doğrulanıyor) -> gönderi ayrıntısında yorum -> Ekle sekmesinde
  sahte kamera ve sahte konumla yeni gözlem (S09 ve "Gözlemin alındı")
  -> Harita (liste görünümünde ısı haritası özeti) -> gelen kutusundan
  sohbet açıp mesaj gönderme (sunucunun onayladığı balon) -> Profil menüsü
  -> Ayarlar -> Gizlilik (konum ayarı değiştirme) -> çıkış. Uygulamanın
  kendi sahte sunucusu gecikmesiz, kamera/galeri/konum/jeton deposu sahte,
  harita döşemeleri kapalı.
- Not: iki masaüstü testi aynı proje klasöründe aynı anda çalışırsa
  `build/` paylaşıldığı için birbirinin uygulamasını başlatabiliyor;
  masaüstü testleri sırayla çalıştırılmalı.

**Yeni testler**
- Yakalama: önceden seçili tür gövdeye gidiyor, seçim kaldırılabiliyor,
  konum hassasiyeti ayardan geliyor, ayar yüklenmemişse generalized ve
  ayar isteği atılmıyor.
- S11-2 "Haritada göster" hassas tür süzgeciyle haritaya geçiyor; "Bunu
  gözlemledim" yakalamaya türle geçiyor.
- Gönderi/yorum şikâyet girişleri (kendi yorumunda yok), S09 başkasının
  gözleminde yalnız şikâyet menüsü, sohbette karşı tarafın mesajını
  şikâyet, `nav.species` / `nav.notifications` ve rozet,
  `RegisterRequest` gövdesi.

## final-realbackend: gerçek sunucuyla uçtan uca deneme (2026-12-18)

**Ne yapıldı**
- `integration_test/real_backend_test.dart`: uygulamanın kendisi (gerçek
  HTTP depoları, gerçek `ApiClient` ve oturum) yerel Faz 1-4 sunucusuna
  karşı Linux masaüstünde arayüz üzerinden sürülüyor. Yalnız cihaz
  hizmetleri sahte (kamera, galeri `with_gps.jpg`, konum, bellek içi
  token deposu); harita döşemeleri yüklenmiyor. Define olmadan atlanıyor:
  `xvfb-run -a flutter test integration_test/real_backend_test.dart -d linux
  --dart-define=CIRCUIF_API_BASE_URL=http://127.0.0.1:8000
  --dart-define=CIRCUIF_REAL_BACKEND=true`
  (isteğe bağlı `--dart-define=CIRCUIF_SCREENS_DIR=<mutlak yol>`).
- 9 test, hepsi geçiyor (yaklaşık 3,5 dk): dondurulmuş hesap (burak)
  yeniden etkinleştirme penceresini gösteriyor, etkinleştirilmiyor; Ayşe ile
  ev ve keşfet akışı, beğen/geri al (sunucudaki sayı da eski haline dönüyor),
  gönderi ayrıntısında yorum ekleme ve silme, not gönderisi oluşturma ve
  silme; fikstür fotoğrafla gözlem (EXIF konumu, kategori Çiçek, tür yok)
  gönderimi, ayrıntı ekranı ve Gözlemlerim'de görünmesi, işçinin uzman
  incelemesine göndermesi; harita: Türkiye görünümünde ısı haritası, en
  yoğun hücreye zoom 10'da alan/noktalar; tür arama ve tür sayfası; kendi
  profil sayıları, takip listesinden Can Öztürk'ün profili, takipten çık ve
  yeniden takip et, mesaj, fotoğraf (amaç `message`) ve gözlem kartı
  gönderme, eşitlemeden sonra mesajın kalması, gelen kutusundan yeniden
  açma ve silme; kaydedilenler; bildirimler; destek talepleri listesi;
  gizlilik ayarında "Doğa günlüğüm herkese açık" değiştirme ve geri alma;
  çıkış; profil menüsündeki ajanda, rozetler, takip istekleri, engellenenler,
  şikâyetlerim, rozet kataloğu, etkinlikler, yardım, bildirim tercihleri ve
  profili düzenle ekranlarının hatasız yüklenmesi; yeni hesap kaydı, destek
  talebi oluşturma, açma ve kapatma, şifre değiştirme, hesabı silme ve
  silinen hesapla girişin reddedilmesi; uzman (elif) inceleme kuyruğu,
  bu çalıştırmanın gözleminin ayrıntısı ve reddi (yalnız bu gözlem; tohum
  gözlemine karar verilmiyor, kuyruk sonraki öğeyi açınca geri dönülüyor).
- Temizlik (`tearDownAll`, çalıştırma işaretiyle): yorum, gönderi,
  mesajlar (fotoğraf ve kart dahil), gözlem siliniyor, Can ile açılan sohbet
  Ayşe için temizleniyor, çalıştırma sırasında Ayşe'ye ve Can'a gelen
  bildirimler okundu yapılıyor, yarıda kalan kayıtlı hesap siliniyor.
  Doğrulandı: Ayşe'nin sayıları (7 takipçi, 5 takip, 13 gönderi), ilk
  gönderinin 6 beğeni / 4 yorumu, 59 okunmamış bildirim, Mehmet'le okunmamış
  sohbet ve uzman kuyruğundaki tohum gözlemi değişmeden kalıyor.
- Ekran görüntüleri (412x915 mantıksal piksel, 2x PNG, `RepaintBoundary`
  ile): ekip karalama klasöründeki `mob/screens/` altında 22 dosya
  (akış, keşfet, gönderi ayrıntısı, gözlem gözden geçirme, gözlem
  ayrıntısı, Gözlemlerim, harita (Türkiye ve yakın), tür sayfası, kendi
  profil, başka kullanıcı profili, kaydedilenler, rozetler, sohbet, gelen
  kutusu, bildirimler, ayarlar, gizlilik, etkinlikler, uzman kuyruğu,
  inceleme ayrıntısı, dondurulmuş hesap penceresi).

**Bulunan ve düzeltilen uyumsuzluklar**
- Harita (w2-map): telefon boyutunda (412x915) açılıştaki Türkiye
  görünümünde %25 dolgulu `bbox` sunucunun ısı haritası hücre sınırını
  aşıyordu (422 `bbox_too_large`); uygulama "Daha fazla yakınlaştır"
  gösterip hiçbir katman çizmiyordu (noktalar yanıtı da kayboluyordu).
  Artık `bbox_too_large` gelince aynı görünüm dolgusuz kutuyla bir kez daha
  isteniyor ve önbelleğe dolgusuz kutu yazılıyor (`MapBbox.forViewport`
  isteğe bağlı `padding`). Test: `test/features/map/map_controller_test.dart`
  ("a padded box over the cell limit is asked again without padding").
- Uzun 429 beklemeleri (çekirdek): günlük destek talebi sınırı
  `Retry-After` olarak yaklaşık 24 saat dönüyor; mesaj "84893 saniye sonra"
  diyordu. `rateLimitedMessage` 2 dakikanın altında saniye, 2 saatin
  altında dakika, üstünde saat gösteriyor (yeni anahtarlar
  `coreErrorRateLimitedMinutes`, `coreErrorRateLimitedHours`); giriş, kayıt
  ve harita bandı da bunu kullanıyor. Test:
  `test/core/l10n/problem_messages_test.dart`.
- Bunların dışında DTO veya istek uyumsuzluğu bulunmadı (w2-hub'ın
  `test/real_backend` depo denetimi yazma hesabıyla da 14/14 geçti).

**Notlar**
- Tohum türlerinin kapak görseli yok (`cover_image_url: null`); tür
  sayfası başlığı bu durumda genel "Fotoğraf hazırlanıyor" yer tutucusunu
  gösteriyor (kategori simgesi daha doğru olurdu; değiştirilmedi).
- İlk denemelerden Ayşe'nin destek listesinde 5 kapalı "Gerçek sunucu
  talebi" kaldı (talepler silinemiyor); Can ile sohbette Can tarafında
  silinmiş mesaj izleri duruyor. Test artık talebi yeni, sonra silinen
  hesapta açıyor.

**Diğer düzeltmeler**
- `test/features/upload/capture_screen_test.dart` S07-7: 429 metni
  final-realbackend'in yeni kuralıyla (2 dakikadan uzun beklemeler dakika
  olarak) uyumlu olsun diye 90 sn bekleme ve "90 saniye" bekleniyor.
- `test/features/upload/capture_controller_test.dart`: geçici fotoğrafın
  silinmesi eşzamansız; yük altında ara sıra kırmızıya düşen test artık
  silinmeyi kısa bir süre bekliyor.
- `integration_test/real_backend_test.dart`: ekran görüntüsü klasörünün
  varsayılanı yasak içerik taramasına takılan çalışma klasörü yolu yerine
  `${Directory.systemTemp.path}/circuif_screens` (başka klasör için
  `CIRCUIF_SCREENS_DIR`).
- `README.md` Türkçe olarak yeniden yazıldı (uygulama, APK kurulumu,
  sahte ve gerçek sunucu modu, emülatörde depolama adreslerinin de
  `10.0.2.2` olması, testler, proje yapısı, sahte modun demo hesapları).

**Kalite kapıları (final-integration sonu)**
- `flutter analyze`: 0 sorun.
- `flutter test --concurrency=3`: 415 geçti, 14 atlandı (ortam değişkeni
  olmadan gerçek sunucu testleri), 0 başarısız.
- `xvfb-run -a flutter test integration_test/app_flow_test.dart -d linux
  --dart-define=CIRCUIF_FAKE_API=true`: 1 geçti (yaklaşık 30 sn).
- `dart run tool/check_forbidden.dart`: bulgu yok;
  `dart run tool/merge_arb.dart`: 10 parça, 901 mesaj, hata yok.
- APK'lar (`flutter build apk --debug`): sahte mod
  (`--dart-define-from-file=config/fake.json`) ve gerçek sunucu modu
  (`--dart-define=CIRCUIF_API_BASE_URL=http://10.0.2.2:8000`), ikisi de
  yaklaşık 230 MB (debug, üç ABI). `aapt dump badging`: paket
  `org.circuif.circuif`, etiket "Circuif", `minSdk` 26, izinler INTERNET,
  CAMERA, ACCESS_COARSE_LOCATION, ACCESS_FINE_LOCATION,
  ACCESS_MEDIA_LOCATION (+ `connectivity_plus`'ın ACCESS_NETWORK_STATE'i
  ve androidx'in uygulama içi alıcı izni); `allowBackup` ve
  `fullBackupContent` false; ağ güvenliği yapılandırması yalnız debug'da.

## final-fixer: inceleme bulgularının düzeltilmesi ve son kapılar (2026-12-18)

İki bağımsız incelemenin 11 bulgusu tek tek kodla ve testle sınandı. Hiçbiri
çürütülemedi; 11'i de düzeltildi, her mantık değişikliği için regresyon testi
eklendi.

**Gizlilik**
- *Bayat cihaz konumu (privacy-stale-device-fix):* Ekle sekmesinde önceden
  başlatılan cihaz konumu artık en fazla 60 sn (`CaptureController.
  prefetchedFixMaxAge`) ve tek kullanımlık. Daha eski bir istek ya da
  başarısız sonuç (izin reddi, servis kapalı) yeniden kullanılmıyor;
  sekmeden çıkınca, uygulama arka plana geçince (`paused`), taslak
  atılınca ve galeriden fotoğraf seçilince ön istek bırakılıyor
  (`dropLocationPrefetch`). Testler: `capture_controller_test.dart`
  "device location prefetch" grubu (saat ilerletilince yeni `currentFix`
  çağrısı, reddedilen ön isteğin izin verildikten sonra tekrar sorulması,
  bırakma noktaları).
- *Geçici fotoğraflar Android'de silinmiyordu
  (privacy-temp-photos-not-deleted-android):* Android'de Dart'ın
  `Directory.systemTemp`'i `code_cache`; kamera ve image_picker ise
  `getCacheDir()` altına yazıyor, bu yüzden yol öneki denetimi kopyaları
  hiç silmiyordu. Yeni `lib/core/media/temporary_files.dart`
  (`TemporaryFiles`, `temporaryFilesProvider`): `systemTemp` ve
  `path_provider`'ın `getTemporaryDirectory()` köklerinden birinin altındaki
  dosyayı siler, kök dışındaki (masaüstü dosya iletişim kutusunun verdiği
  özgün dosya gibi) dosyaya dokunmaz, `..` içeren yolu reddeder. Temizlik
  artık her akışta: yakalama (taslak atılınca, gönderim bitince, yeni
  taslakta, galeri kopyası taslağa dönüşemezse), gönderi oluşturma (ekran
  kapanınca, fotoğraf kaldırılınca, yeniden kodlanan kopya yüklemeden
  sonra), sohbet (fotoğraf mesajı gönderilince ya da atılınca, sohbet
  kapanınca; yeniden kodlanan kopya yüklemeden sonra) ve profil fotoğrafı.
  Testler: `test/core/media/temporary_files_test.dart` (kök enjeksiyonuyla,
  `/tmp`'ye bağlı olmadan; `.dart_tool` altındaki sahte "önbellek"
  klasöründeki galeri kopyası atınca ve gönderince siliniyor),
  `chat_controller_test.dart` (gönderilen kopya siliniyor).
- *Mini harita zoom 11'i aşıyordu (privacy-minimap-zoom-over-11):* S09 ve
  S24'teki gözlem mini haritası `observationMiniMapMaxZoom = 11` ile
  sınırlı (`initialZoom` ve `maxZoom`). Test: `observation_screens_test.dart`
  "P9" (tam konum ve 5-10 çözünürlüklü hücrelerde kameranın gerçek zoom'u
  en fazla 11).
- *"Neden konum?" açıklaması yoktu (privacy-location-permission-no-rationale):*
  `DeviceLocationService.needsPermissionPrompt()` eklendi. İzin henüz
  sorulmadıysa Ekle sekmesi açılırken konum istenmiyor; deklanşöre
  basılınca fotoğraf çekiliyor, sonra "Neden konum?" alt sayfası
  (`capture.locationRationale`, metinler `capture.arb`) çıkıyor: "Devam"
  sistem iznini soruyor, "Şimdi değil" cihaza hiç sormadan taslağı "Konum
  izni verilmedi" ve harita seçicisiyle açıyor. Testler:
  `capture_screen_test.dart` "P11" (iki yol), denetleyicide
  `requestLocation: false`.

**Doğruluk ve kurallar**
- *RemoteImage `onError` derleme sırasında çağrılıyordu
  (remote-image-onerror-during-build):* geri çağrı artık çerçeveden sonra
  (`addPostFrameCallback`); S09'un yeniden yüklemesi ve S24'ün
  `ref.invalidate`'i çalışıyor, kırmızı hata kutusu yok. Test:
  `test/design_system/remote_image_test.dart` (eski kodla iki test de
  kırmızıydı).
- *Gönderi önbelleği taze veriyi gölgeliyordu (post-cache-shadows-fresh-data):*
  Akış, profil gönderileri ve kaydedilenler sayfaları yüklenince/yenilenince
  önbellekteki gönderiler sunucunun son hâliyle değişiyor
  (`refreshingPostCache`, `PostCache.rememberLoaded`); beğeni/kaydetme
  isteği sürenler iyimser hâlini koruyor (`PostActions.isPending` artık
  gerçekten doğru anahtarlara bakıyor). Test:
  `test/features/posts/post_cache_test.dart`.
- *Takson basamağı İngilizceydi (taxon-rank-english):* S11'de "Basamak"
  değeri Türkçe (Âlem, Şube, Sınıf, Takım, Familya, Cins, Tür, Alttür,
  Varyete, Form; `social.arb`), bilinmeyen değerde satır gizli. Testler:
  `social_screens_test.dart`.
- *Bildirim yanlış sekmeyi açıyordu (notification-tap-wrong-tab):* duyuru
  bildirimi S15'i "Duyurular" sekmesinde açıyor
  (`AppRoutes.hubAnnouncements` = `/hub?tab=announcements`,
  `HubScreen.initialTab`); rozet bildirimi kazanılan rozetleri işaretli
  gösteren rozet kataloğunu (`AppRoutes.badges`) açıyor. Testler:
  `panel_models_test.dart`, `hub_screens_test.dart`.
- *Korumasız galeri seçimi (unguarded-gallery-pick):* sohbet fotoğraf eki
  ve profil fotoğrafı değiştirme `pick()` hatasını yakalayıp Türkçe
  snackbar gösteriyor.
- *Boş işleyiciler (forbidden-empty-handlers):* harita ay süzgeci artık
  gerçek bir çip (dokununca ay menüsünü açar, `map_screen_test.dart`
  "the month chip ..."); uzman paneli çıkışı `refreshUser().ignore()`.
- *Testte tohum şifresi (secret-seed-password-in-integration-test):*
  `integration_test/real_backend_test.dart` şifreyi
  `--dart-define=CIRCUIF_REAL_BACKEND_PASSWORD` ya da aynı adlı ortam
  değişkeninden okuyor, yoksa grubu atlıyor; README komutu güncellendi.
  (`check_forbidden`'ın şifre kuralını `integration_test/`'e genişletmek
  denendi; sahte modun "en az 10 karakter" demo şifresini de yakaladığı
  için geri alındı.)

**Demonun kapsadığı**
Sahte modda (sunucusuz) ve gerçek Faz 1-4 sunucusuyla: giriş/kayıt,
dondurulmuş ve yasaklı hesap; akış (Senin için/Keşfet), beğeni, kaydetme,
iki seviyeli yorum, not/fotoğraf gönderisi, düzenleme/silme; kamera veya
galeriyle gözlem (cihaz/EXIF/elle konum, tür seçici, yükleme ilerlemesi),
Gözlemlerim, gözlem ayrıntısı ve görünürlük değiştirme; keşif haritası
(ısı haritası, noktalar/kümeler, süzgeçler, gizlilik kuralları); tür
ansiklopedisi; kendi ve başka profiller, takip/istek, engelleme, şikâyet;
mesajlar (metin, fotoğraf, gözlem kartı, yoklama ile canlı güncelleme);
ayarlar ve hesap işlemleri; bildirimler, yardım, destek, uzman paneli;
yarışmalar, duyurular, etkinlikler (salt okunur).

**Dışarıda kalanlar**
API'de olmadığı için gizlenenler `API_EKSIKLERI.md`'de (yorum düzenleme,
kullanıcı arama, destek yazışması, hücre sınırları vb.). Ayrıca: "yakınımda"
özellikleri (`near`, `/map/discoverable`, `/map/recent`) ve cihazda H3
hesabı yok; WebSocket yerine yoklama; Android emülatörü bu ortamda
olmadığından APK'lar cihazda çalıştırılarak denenmedi (Linux masaüstünde
uçtan uca testlerle doğrulandı); rozet bildirimi profilin rozet sekmesi
yerine rozet kataloğunu açıyor.

**Kalite kapıları (final-fixer sonu)**
- `flutter analyze`: 0 sorun.
- `flutter test --concurrency=3`: 434 geçti, 14 atlandı (ortam değişkeni
  olmadan gerçek sunucu depo testleri), 0 başarısız.
- `xvfb-run -a flutter test integration_test/app_flow_test.dart -d linux
  --dart-define=CIRCUIF_FAKE_API=true`: 1 geçti.
- `integration_test/real_backend_test.dart` (127.0.0.1:8000, şifre
  `--dart-define` ile): 9 geçti, 0 başarısız (yaklaşık 3 dk).
- `test/real_backend/` (ortam değişkenleriyle, yazma hesabı dahil): 14 geçti.
- `dart run tool/check_forbidden.dart`: bulgu yok; `merge_arb`: 10 parça,
  915 mesaj.
- APK'lar README'deki komutlarla yeniden derlendi (sahte:
  `--dart-define-from-file=config/fake.json` -> `circuif-demo-sahte.apk`;
  gerçek: `--dart-define=CIRCUIF_API_BASE_URL=http://10.0.2.2:8000` ->
  `circuif-demo-gercek.apk`), ikisi de yaklaşık 230 MB debug; yeni kod
  (ör. "Neden konum?") ikisinin çekirdeğinde de var.

## İyileştirme: bağlantı durumu, arka planda yükleme ve izin açıklamaları (i-ux, 2026-12-18)

**Ağ durumu (`lib/core/connectivity/`)**
- `ConnectivityService` (`connectivity_plus`; paket zaten
  `pubspec.yaml`'daydı, yeni paket eklenmedi): Android ve iOS'ta sahte
  modda da sistemin raporu kullanılır (ağ durumu cihazın gerçeğidir);
  masaüstü ve host testlerinde `AlwaysOnlineConnectivityService`. Eklenti
  hataları "çevrimiçi" sayılır, böylece bozuk bir rapor içeriği gizlemez.
- `onlineProvider` (`OnlineController`): ilk denetim + değişiklik akışı;
  ilk denetimden önce gelen değişiklik kazanır.
- Kabuk (`HomeShell`, küçük ekleme): cihaz çevrimdışıyken alt gezinme
  çubuğunun hemen üstünde tasarım sisteminin `OfflineBanner`'ı
  (`shell.offlineBanner`, "Çevrimdışısın. Gösterilen bilgiler güncel
  olmayabilir."). Sekme yapısı değişmez, sekme durumu korunur.
- Bağlantı geri gelince ekrandaki listeler yenilenir: `PagedListView`
  çevrimdışı -> çevrimiçi geçişinde, yalnız görünürse (`TickerMode` açık:
  gizli sekmeler ve üstü kapalı sayfalar yenilenmez) 1. sayfayı yeniden
  ister; ilk yüklemesi hata vermiş liste de yeniden dener. Kabuk bandı
  görünürken listenin kendi "yenileme başarısız" bandı tekrarlanmaz
  (`OfflineBannerScope`); kabuğun üstüne açılan sayfalarda liste bandı
  eskisi gibi.

**Arka planda yükleme (Ekle sekmesi)**
- Gönderim paneline "Arka planda sürdür" (`capture.minimize`, yalnız
  kabuk içindeyken ve hata yokken) eklendi: Akış sekmesine geçilir, yükleme
  sürer (denetleyici zaten sekmeden bağımsızdı).
- Ekle sekmesinin simgesi (`UploadTabIcon`): yükleme sürerken ilerleme
  halkası (`nav.capture.progress`, yüzde bilinirse belirli; erişilebilirlik
  etiketi "Gözlem yükleniyor, yüzde N"), gönderim hatada durursa kırmızı
  nokta (`nav.capture.failed`). Değer `uploadActivityProvider`'dan, tam
  yüzdeye yuvarlanmış (kabuk en çok 100 kez yeniden çizilir).
- Bitiş: Ekle sekmesi görünürse v1 davranışı (S09 açılır, "Gözlemin
  alındı" bildirimi). Görünmüyorsa gezinme yapılmaz; "Gözlemin alındı,
  doğrulanıyor." bildirimi "Göster" (`upload.showObservation`, S09'u
  açar) bağlantısıyla çıkar. Hata olursa "Gözlemin gönderilemedi."
  bildirimi "Aç" (`upload.showCapture`) ile Ekle sekmesine götürür; orada
  "Tekrar dene" / "Düzenle" eskisi gibi.

**İzin açıklamaları (`lib/core/permissions/`)**
- `showLocationRationale` (imza ve davranış aynı) ilk iş olarak
  `capture_screen.dart`'tan `permission_rationale.dart`'a taşındı; i-h3
  buradan kullanabilir.
- "Neden kamera?": kamera eklentisi izin daha önce sorulmuş mu söyleyemediği
  için açıklama cihazda bir kez, ilk kamera açılışından önce gösterilir
  (`CameraRationale`, shared_preferences anahtarı `camera_rationale_shown`;
  yalnız Android/iOS gerçek modda; sahte modun kamerası izin sormadığından
  orada ve masaüstünde gösterilmez). Önizleme alanında satır içi kart
  (`capture.cameraRationale`), galeri düğmesi açık kalır; "Kamerayı aç"
  (`capture.cameraRationale.continue`) sistem iznine geçer. Yeni sabit
  alt sayfa açılmaz, sekmeye her girişte rahatsız etmez.
- Kalıcı ret ve ayarlar (`SystemSettingsOpener`, geolocator
  `openAppSettings` / `openLocationSettings`): kamera izni reddedilince
  (eklentinin `CameraAccessDenied*` kodları) önizleme alanında açıklama,
  "Ayarları aç" (`capture.cameraSettings`) ve "Tekrar dene"; uygulamaya
  dönülünce kamera kendiliğinden yeniden açılır. Android ilk ret ile kalıcı
  reddi eklenti üzerinden ayıramadığı için düğme her retteki açıklamada
  var. Konum kalıcı reddedilmişse (`deniedForever`) gözden geçirme adımında
  "Konum izni kapalı..." ve "Ayarları aç", konum servisi kapalıysa "Konum
  ayarlarını aç" (`capture.locationSettings`); dönünce cihaz konumu yeniden
  istenir (`CaptureController.retryDeviceLocation`, yalnız henüz konumu
  olmayan kamera fotoğrafında; izin hiç sorulmadıysa önce "Neden konum?").
  "Şimdi değil" ile verilmeyen izin (`denied`) için ayarlar düğmesi yok.
  Ayarlar açılamazsa "Ayarlar açılamadı..." bildirimi.
- Mevcut "Neden konum?" akışı (final-fixer) değişmedi.

**Metinler:** yeni ARB parçaları `lib/l10n/parts/permission.arb`
(`permission*`) ve `lib/l10n/parts/upload.arb` (`upload*`).

**Testler**
- `test/core/connectivity/connectivity_test.dart`: eklenti sonucunun
  eşlenmesi, eklenti hatalarının çevrimiçi sayılması, `onlineProvider`
  geçişleri ve yarış durumu, masaüstünde her zaman çevrimiçi.
- `test/core/permissions/permissions_test.dart`: kamera açıklamasının bir
  kez gösterilmesi ve saklanması, platform/tercih yokken hiç
  gösterilmemesi, ayar açıcı sayaçları, taşınan `showLocationRationale`'ın
  iki yolu.
- `test/design_system/paged_list_reconnect_test.dart`: görünür liste
  yeniden bağlanınca yenileniyor, gizli liste yenilenmiyor, hatalı ilk
  yükleme yeniden deneniyor, kabuk bandı varken liste bandı yok.
- `test/app/home_shell_offline_test.dart`: kabukta bant görünüp kayboluyor,
  sekme korunuyor.
- `test/features/upload/capture_ux_test.dart`: "Neden kamera?" ve
  "Kamerayı aç"; reddedilen kamerada "Ayarları aç" ve "Tekrar dene";
  kalıcı konum reddinde ayarlar ve dönüşte yeniden konum; servis kapalıyken
  konum ayarları; geçici retde düğme yok; küçültme, sekme halkası,
  bağlantılı bitiş bildirimi; arka planda hata (kırmızı nokta, sekmeye
  dönüş); sekmede kalınca v1 davranışı.
- `capture_test_helpers.dart`: `CaptureHarness.create` isteğe bağlı
  `uploader`, `camera` ve `overrides` aldı (eski testler değişmedi).

**Kalite kapıları (i-ux sonu)**
- `flutter analyze` (tüm proje): 0 sorun.
- `flutter test --concurrency=2` (tüm proje): 486 geçti, 17 atlandı, 0
  başarısız.
- `integration_test/app_flow_test.dart` (sahte mod, Linux, özel kopyada):
  1 geçti.
- `dart run tool/check_forbidden.dart`: bulgu yok.
- Yerel kod, `pubspec.yaml` ve gölgelendiriciye dokunulmadı (APK derlemesi
  gerekmedi); HTTP katmanı değişmedi.

## İyileştirme: kostik arka plan (i-caustics, 2026-12-18)

v1'deki durağan marka gradyanı (`BrandBackground`) yerine DESIGN_SYSTEM.md
7.1'deki "Prism & Caustics" ışık deseni geldi.

**Yapılanlar**
- `shaders/caustics.frag`: tasarım belgesindeki gölgelendirici (aynen);
  `pubspec.yaml`'da `flutter: shaders:` altında.
- `lib/design_system/components/caustic_shader.dart`:
  `loadCausticProgram()` programı yükler ve 8 x 8 bir resme bir kez çizerek
  ısıtır (Skia'da ilk karenin derleme takılmasını önler, Impeller'da da
  çizimin çalıştığını doğrular). Hata ya da 2 sn'yi aşan yükleme `null`
  döner; oturum boyunca çizim yedeği kullanılır, kullanıcıya hata
  gösterilmez. `causticRuntimeProvider` (program + animasyon izni) ve
  uygulamanın `RouteObserver`'ı (`routeObserverProvider`) burada.
- `bootstrap()` tercihlerle aynı anda programı yükler ve
  `CausticRuntime(program, animationAllowed: true)` ile sağlayıcıyı
  doldurur. Bootstrap'tan geçmeyen ortamlar (widget testleri, uçtan uca
  testler) durağan kare ve çizim yedeği alır; `pumpAndSettle` ve ekran
  görüntüleri bu yüzden değişmedi (DESIGN_SYSTEM.md 13).
- `router.dart`: `GoRouter(observers: [routeObserverProvider])` (tek satır).
- `caustic_painter.dart`: ortam ışığı (açık/koyu temaya göre iki radyal
  ışık, bir kez çizilip `RepaintBoundary` ile önbellekte), gölgelendirici
  ressamı (tek `Paint`, uniform'lar `setFloat` ile, kare başına ayırma yok)
  ve yedek `CausticPainter` (9 halka, 2 parıltı, `MaskFilter.blur` yok).
- `caustic_background.dart`: `CausticBackground` (`CausticMotion.auto` /
  `still`, `intensity`), `CausticQuality`, `CausticOverrides` (test için
  çizim yedeği / durağan kare), `CausticOrb` (120 dp durağan yuvarlak,
  ortada 40 dp `primary` simge). Animasyon 30 kare/sn (33 ms'den kısa
  aralıkta yeniden çizim yok); `uTime = (geçen sn x 0,35) % 600`.
  Duraklama: uygulama `resumed` değilken (`AppLifecycleListener`) ve sayfa
  en üstte değilken (`RouteAware`: `didPushNext` durdurur, `didPopNext`
  sürdürür; açılan iletişim kutusu da sayılır), `TickerMode` kapalıyken
  (sekme dışı). Işık durduğu yerden sürer. Sistem "Animasyonları kaldır"
  (`MediaQuery.disableAnimations`) açıkken ve `still` istenince ticker hiç
  çalışmaz, `uTime = 12` sabit kare çizilir. Desen anlam taşımadığı için
  `ExcludeSemantics` içinde.
- Kullanım: açılış (S01), giriş ve kayıt (`AuthLayout`) ekranları hareketli
  arka plan; `EmptyView` simgesi `CausticOrb` içinde (durağan, liste
  ekranlarında da hareket yok). `BrandBackground` ve kullanılmayan
  `brandGradient` belirteci silindi.

**Bilerek dışarıda kalanlar**
- Uygulama içi "Hareketi azalt" ayarı (Sistem/Açık/Kapalı) ve
  `PerformanceGovernor` (kare süresi ölçümüyle `constrained` kademesi) yok;
  yalnız sistem ayarı uygulanıyor. Hareketli arka plan yalnız kaydırılmayan
  üç ekranda olduğundan yük düşük.
- `ErrorView` simgesi hata sınıfı rengini korumak için düz simge kaldı.

**Testler**
- `test/design_system/caustic_background_test.dart` (18 test): yükleyici
  hata atınca ve zaman aşımında `null` (yedek yol), paketli gölgelendirici
  test ortamında derlenip yükleniyor ve çiziliyor; kalite ve duraklama
  kuralları; bootstrap'sız durağan kare ve ticker yok; 30 kare/sn sınırı;
  azaltılmış harekette ve `still`'de ticker yok; üstüne iletişim kutusu
  açılınca duruyor (sayfa sahnede kaldığı için yalnız `RouteObserver`
  durdurabilir), kapanınca kaldığı yerden sürüyor; uygulama arka plana
  geçince duruyor, dönünce sürüyor; program varken gölgelendirici, yokken
  ya da `CausticOverrides(forcePainter)` ile yedek ressam, koyu tema
  paleti; anlamsal ağaçtan dışlanma; `CausticOrb` boyutu ve `EmptyView`.
- `integration_test/caustics_test.dart`: gerçek yükleyiciyle programın
  cihazda yüklenip açık ve koyu temada hareketli karelerin hatasız
  çizildiği. Linux masaüstünde (özel kopyada, `xvfb-run -a flutter test
  integration_test/caustics_test.dart -d linux`) geçti.
- `flutter build apk --debug --dart-define-from-file=config/fake.json`
  (v1 + yalnız bu birimin değişiklikleri, özel kopyada): derlendi,
  `assets/flutter_assets/shaders/caustics.frag` APK'nın içinde. Emülatör
  olmadığından Android'de çalıştırılarak denenmedi.

**Kalite kapıları (birim sonu, ortak klasör)**
- `flutter analyze`: bu birimin dosyalarında 0 sorun (son çalıştırmada
  i-h3'ün yeni `test/features/feed/feed_nearby_test.dart` dosyasında 1
  bilgi notu).
- `flutter test --concurrency=2`: 489 geçti, 17 atlandı, 0 başarısız.
- `dart run tool/check_forbidden.dart`: bu birimin dosyalarında bulgu yok
  (i-h3'ün `lib/core/location/coarse_location.dart` dosyasında 2
  "coordinate" bulgusu var).

## İyileştirme: H3 ve "yakınımda" (i-h3, 2026-12-18)

**Paket denetimi (20 dk sınırı, yaklaşık 3 dk sürdü)**
- `h3_flutter` 0.8.0 (`h3_ffi`, `h3_common`, `h3_web`, `geojson2h3` 0.8.0
  ile) eklendi. Paket H3 C kaynaklarını kendi içinde taşıyor; derleme
  GitHub'dan bir şey indirmiyor. Kurulu NDK 28.2 ve CMake 3.22.1 ile ekip
  karalama klasöründeki özel kopyada `flutter build apk --debug` (libh3.so
  arm64-v8a, armeabi-v7a, x86_64 APK'da) ve `flutter build linux --debug`
  (bundle/lib/libh3.so) başarılı. Lisans Apache-2.0; ağ isteği, analiz yok.
- Gerçek kütüphane Linux masaüstünde API_NOTES.md 11.4 vektörlerine karşı
  doğrulandı: `integration_test/h3_service_test.dart` (5/6/7 çözünürlük
  hücreleri, merkezler, sınır 1e-6 toleransla, ebeveyn, disk, geçersiz
  girdi), 1/1 geçti.

**Ne yapıldı**
- `lib/core/h3/h3_service.dart`: `H3Service` (TASK.md 6.7: `latLngToCell`,
  `cellToCenter`, `cellToBoundary`, `resolutionOf`, `cellToParent`,
  `gridDisk`, `isValidCell`; hücreler küçük harfli hex dizgisi, geçersiz
  girdide istisna yerine `null`/`false`). `NativeH3Service` h3_flutter
  üzerinde, sınırlar 5000 girdilik LRU önbellekte (yalnız hücre
  geometrisi). Kütüphane yüklenemezse `UnavailableH3Service`: uygulama v1
  gibi daire çizer ve `near` üretmez (masaüstü dışı `flutter test` bu yolu
  kullanır). `h3ServiceProvider` (`h3_providers.dart`); sahte modda
  `LayeredH3Service(yerel, FakeGridH3Service)`: sahte dünyanın kare ızgara
  hücreleri (`fake_cells.dart`, değişmedi) altıgen olarak çizilir, gerçek
  H3 hücreleri yerel kütüphaneden gelir.
- `NearCell` (`lib/core/location/near_cell.dart`, P1): tek giriş
  `parse`/`tryParse`, `isValidCell` ve `resolutionOf == 6` denetimi;
  `forPoint` doğrudan çözünürlük 6'da hesaplar (ebeveyn yolu yok);
  `toString` hücreyi göstermez.
- `CoarseLocationService` (`coarse_location.dart`, P2): `LocationAccuracy.low`,
  konum aynı fonksiyonda `NearCell`'e çevrilip atılıyor; genel arayüzde
  koordinat türü yok. İzin denetimi `DeviceLocationService.
  needsPermissionPrompt()` ile. Sahte uygulama
  `lib/fake_api/fake_coarse_location.dart` (Spil Dağı fikstürü).
- `nearbyProvider` (`nearby.dart`): "yakınımda" onayı ve hücre yalnız
  bellekte; en fazla 5 dakikada bir yeniden okunur, uygulama öne gelince
  eskiyse yenilenir; oturum değişince, kapatılınca ya da izin sonradan
  geri alınınca (sistem penceresi açılmadan) silinir. `requestNearby`:
  izin henüz sorulmadıysa önce i-ux'un ortak "Neden konum?" alt sayfası
  (`showLocationRationale`), sonra sistem penceresi; hata snackbar'ı
  (`nearby.failure`). Kullanıcı açıkça istemeden konum sorulmaz/okunmaz.
- Akış (w1-feed): üstte "Yakınımda" çipi (`feed.near`). Açılınca iki
  sekmenin ilk sayfası `near` ile yeniden yüklenir (sonraki sayfalar
  sunucunun anlık görüntüsünü izlediği için `near` taşımaz); kapatınca
  `near` gönderilmez. `FeedRepository.page` yeni `NearCell? near`
  parametresi; sahte akış onu yok sayar.
- Harita (w2-map): ısı haritası hücreleri ve genelleştirilmiş gözlem
  alanları H3 altıgeni (`PolygonLayer`, renkler v1'deki gibi); altıgen
  çizilemeyen hücrede v1 dairesi. Hücreye dokunma artık dokunulan noktanın
  hücresiyle eşleşiyor. Sağ alt köşede "Konumuma git" (`map.myLocation`:
  açıklama + izin, sonra kullanıcının çözünürlük 6 hücresinin merkezine
  zoom 10, nokta çizilmez) ve "Yakında neler var?" (`map.nearbyButton`)
  düğmeleri. Alt sayfa (`map.sheet`) iki sekmeli: "Burada keşfedilebilir"
  (`GET /map/discoverable?near&limit=20`, ay başlığı, "Yakında N gözlem",
  "Yaşam alanı uygun", endemik/koruma çipleri, dokununca S11) ve "Son
  gözlemler" (`GET /map/recent?near&limit=20`, küçük resim, kullanıcı,
  göreli doğrulama zamanı, dokununca S09; konum çizilmez). "Yakınımda"
  açık değilse harita merkezinin hücresi kullanılır ve "Konum izni olmadan
  harita merkezine göre gösteriliyor." yazar; açıksa kullanıcının hücresi,
  harita merkezi bir hücreden uzaktaysa "Bu bölge için göster" çipi.
  Alt sayfa açmak konum sormaz. Yeni DTO'lar `DiscoverableOut`,
  `DiscoverableSpeciesOut`, `RecentObservationsOut`, `RecentObservationOut`;
  işlemler `map.discoverable`, `map.recent`.
- Sahte harita: `discoverable` `near` merkezinin 60 km çevresindeki
  doğrulanmış, herkese açık türleri sayıya göre sıralar; `recent` 25 km
  içindeki hassas olmayan türlerin gözlemlerini en yeni doğrulamadan
  verir (sahte dünyanın tarihleri sabit olduğu için 30 gün sınırı yok).
- Gözlem ayrıntısı (w1-capture) ve uzman inceleme bölgesi (w2-panel):
  `ObservationLocationView` genelleştirilmiş hücreyi altıgen çiziyor;
  hassas türde çözünürlük 6'dan inceyse çözünürlük 6 ebeveyni (P6);
  inceleme bölgesi `keepCellResolution` ile API'nin hücresini olduğu gibi
  çizer. Sınır yoksa v1 dairesi.

**Testler**
- `test/privacy/near_cell_privacy_test.dart`: P1 (`NearCell` geçersiz
  dizgileri ve 0-9 arasındaki 6 dışı her çözünürlüğü reddediyor; hücre
  doğrudan çözünürlük 6), P2 (servis yalnız `NearCell` döndürüyor, genel
  arayüzde `double`/`LatLng`/`Position`/`RawGpsFix` yok, `low` doğruluk;
  denetleyici onaydan önce okumuyor, 5 dk içinde yeniden okumuyor, sonra
  okuyor, izin geri alınınca kapanıyor), P1/P5 (akış, keşfet, discoverable,
  recent istekleri yalnız `near` + `limit`/`cursor` taşıyor, koordinat yok;
  `SafeLogInterceptor` günlüğünde hücre ve `near` yok).
- `test/features/feed/feed_nearby_test.dart`: S05-6 (onay yokken `near` yok
  ve konum okunmuyor; çip -> açıklama -> devam -> ilk sayfalar
  `863f6460fffffff` ile; "Şimdi değil" ve ret durumunda `near` yok).
- `test/features/map/map_nearby_test.dart`: DTO ayrıştırma, S06-4 (ısı
  haritası çokgenleri hücrelerin H3 sınırları), "Konumuma git" (açıklama,
  hücre merkezi, zoom 10), alt sayfa (onaysız harita merkezi, onaylı
  kullanıcı hücresi, son gözlemden S09'a geçiş), sahte discoverable/recent.
- `test/features/observations/observation_hexagon_test.dart`: P6 altıgen,
  hassas türde çözünürlük 6 ebeveyni, inceleme bölgesi.
- `test/helpers/test_h3_service.dart`: `TestH3Service` (API_NOTES.md 11.4
  vektörleri tablodan, diğer her şey sahte ızgaradan).
- `test/real_backend/real_backend_test.dart`'a salt okunur "near" testi:
  gerçek sunucuda (127.0.0.1:8000, Ayşe) iki akış `near` ile, discoverable
  ve recent 200 döndü, DTO'lar ayrıştı (salt okunur, tohum değişmedi).

**Kararlar ve sınırlar**
- "Yakınımda" onayı kalıcı değil (yalnız bellekte); uygulama yeniden
  açılınca kapalı başlar. Harita açılışı yine Türkiye görünümü (konum
  yalnız "Konumuma git" ile kullanılır).
- `GridDisk` "bir hücreden uzak" denetimi için kullanılıyor; hücre kimliği
  hiçbir yerde yazı olarak gösterilmiyor ve günlüğe yazılmıyor.
- API_EKSIKLERI.md'deki "hücre sınırı yok" ve "keşfedilebilir/son
  gözlemler kullanılamıyor" maddeleri istemci tarafında kapandı (aşağıdaki
  bölüm).

## İyileştirme: canlı mesajlar WebSocket ile (i-ws, 2026-12-18)

**Ne çalışıyor**
- Mesajlar artık ön plandayken ve oturum açıkken sunucunun yalnız teslim
  eden WebSocket'inden (`/api/v1/messages/ws`, docs/api.md bölüm 18)
  canlı geliyor. Adres API kökünden türetiliyor (`http` -> `ws`, `https`
  -> `wss`); token adreste ya da başlıkta değil, ilk çerçevede
  (`hello {token, cursor}`) gidiyor. `ready` gelince soket canlı sayılıyor,
  okunmamış rozeti `ready.unread`'den doluyor ve yoklama duruyor.
- `events` çerçeveleri yoklamayla **aynı yoldan** (`MessagesSyncController`
  -> `MessagesSyncItems`) gelen kutusuna ve açık sohbete uygulanıyor, sonra
  imleç onaylanıyor (`ack`). İki kanal tek imleç paylaşıyor: soket son
  uygulanan imleçten başlıyor, soket düşünce yoklama son onaylanan
  imleçten devam ediyor. Aynı öğe iki kez gelirse sohbet ve gelen kutusu
  kimliğe ve `client_message_id`'ye göre tek kez gösteriyor (kendi
  mesajının POST yanıtı ve soket yankısı dahil).
- `ping` -> `pong`; iki kalp atışı ve 10 sn boyunca hiçbir çerçeve
  gelmezse bağlantı ölü sayılıp kapatılıyor; `ready` 10 sn içinde
  gelmezse deneme başarısız. Token süresi dolmadan 50 sn önce oturumdan
  taze token alınıp `reauth` gönderiliyor (`reauthed` ile yeniden
  zamanlanıyor).
- Kapanışlar (docs/api.md 18.4): 1-30 sn tam rastgele üstel bekleme ile
  yeniden bağlanma; 4401'de bir sonraki denemede yenilenmiş token (oturum
  kapısının 401 akışıyla; yenilenemeyen oturum diğer çağrılardaki gibi
  sonlanıyor); 4410 ve 4422'de önce yeni imleç alınıyor, sonra yerel
  mesaj durumu sıfırlanıp yeniden yükleniyor; `ready`'ye ulaşmayan üç
  denemeden sonra soket yalnız 2 dakikada bir deneniyor. Soket canlı
  olmadığı her an yoklama eskisi gibi çalışıyor (sohbet açıkken 5 sn,
  değilse 30 sn); arka planda ne soket ne yoklama var, ön plana dönünce
  hemen bağlanıyor.
- Sahte mod: `FakeMessagesSocketConnector` sahte mesaj dünyasının eşitleme
  günlüğünden besleniyor (protokolün sunucu tarafı: `hello`, 4401/4410/
  4422/4400, `ready`, en fazla 4 onaysız `events`, `ping`, `reauth`);
  bağlantı bir sahte çağrı sayılıyor (`messages.socket`: gecikme,
  çevrimdışı ve `failNext` geçerli). Sahte kullanıcının 6 sn sonraki
  yanıtı artık yoklama beklemeden soketten geliyor.

**Kararlar**
- Yeni paket yok: `dart:io` `WebSocket` (Android ve masaüstü).
- WebSocket openapi'de olmadığından `ApiOperation` değil; yolu
  `MessagesOperations.socketPath`, adresi `messagesSocketUri`.
- Çerçeve içerikleri (metin, token, imleç) günlüğe yazılmıyor; yalnız
  hata türleri.
- Testlerde `messagesFakeOverrides()` varsayılanı soketsiz (eski yoklama
  testleri aynen geçerli); soketli testler
  `messagesFakeOverrides(socket: FakeMessagesSocketConnector.new)` ile.

**Testler**
- `test/features/messages/messages_socket_test.dart` (13): sunucu
  çerçevelerinin ayrıştırılması, istemci çerçevelerinin tam alanları,
  adres; bağlantı: `hello` token ve imleç, `ready`, uygula-sonra-onayla,
  `pong`, kopunca 1 sn sonra uygulanan imleçten yeniden bağlanma, geri
  çekilme sınırları ve 3 hatadan sonra 2 dk, 4401'de yenilenmiş token,
  4410/4422'de sıfırlama, `ready` zaman aşımı, sessiz bağlantı, okunamayan
  çerçeve, `reauth`, bağlanırken durdurma.
- `test/features/messages/messages_live_test.dart` (9): sahte dünya ve
  sahte soketle kabuk tutucusu soketi açıyor ve yoklama duruyor, rozet
  `ready`'den; kendi mesajı POST ve soketten gelse de bir kez; yanıt
  yoklamasız geliyor ve okundu oluyor, yeniden teslim edilen olaylar bir
  şey değiştirmiyor; soket düşünce yoklama devralıyor ve soket geri
  geliyor (yanıt iki kez uygulanmıyor); reddedilen bağlantıda yoklama;
  sahte sunucunun 4401, 4422 ve `invalid_ack` kapanışları.
- `test/real_backend/messages_socket_test.dart` (3, gerçek sunucu):
  geçersiz token 4401 `invalid_token`, geçerli `hello` -> `ready`; Ayşe'nin
  REST ile gönderdiği mesaj Can'ın uygulamasına soketten geliyor (yoklama
  kapalıyken), silinmesi de canlı geliyor ve Can'ın okunmamış sayısı
  eski haline dönüyor; arka plana alınıp geri gelince arada gelen mesaj
  teslim ediliyor. Temizlik: mesajlar silindi, sohbet Ayşe için
  temizlendi, Can'da oluşan iki mesaj bildirimi okundu yapıldı; Ayşe'nin
  gelen kutusu (Mehmet ile 1 okunmamış), 59 okunmamış bildirimi ve Can'ın
  okunmamış mesaj sayısı (0) değişmedi. Can tarafında, önceki gerçek
  sunucu denemelerinde olduğu gibi, "Bu mesaj silindi" izleri kalıyor.

**Kalite kapıları (i-ws sonu)**
- `flutter analyze`: 0 sorun; `flutter test --concurrency=2`: 519 geçti,
  18 atlandı (ortam değişkeni olmadan gerçek sunucu testleri), 0
  başarısız; `dart run tool/check_forbidden.dart`: bulgu yok.
- Özel kopyada `integration_test/app_flow_test.dart` (sahte mod, soket
  açık): 1 geçti; `integration_test/real_backend_test.dart` (gerçek
  sunucu, uygulamada soket açık): 9 geçti.
- `test/real_backend/messages_socket_test.dart` (gerçek sunucu): 3 geçti.
- Yerel kod, `pubspec.yaml` ve gölgelendiricilere dokunulmadı; APK yeniden
  derlenmedi.

## İyileştirmeler: son durum (improve-fixer, 2026-12-18)

Dört iyileştirme biriminin (i-h3, i-caustics, i-ws, i-ux) ardından iki
bağımsız inceleme 17 bulgu bildirdi (ikisi aynı sorunun iki raporu). Her
bulgu önce kodla çürütülmeye çalışıldı; hiçbiri çürütülemedi. 16'sı kodda
düzeltildi ve mantık içerenlere regresyon testi eklendi; biri (A4) yalnız
belgelendi. Hiçbir iyileştirme v1 davranışına geri alınmadı.

**Her iyileştirmenin getirdiği**
- i-h3: `h3_flutter` ile cihazda H3; harita, gözlem ayrıntısı ve inceleme
  bölgesinde altıgenler (H3 kütüphanesi yüklenemezse v1 daireleri);
  akışta "Yakınımda" (`near`, yalnız çözünürlük 6 hücresi, yalnız
  bellekte); haritada "Konumuma git" ve "Yakında neler var?" alt sayfası
  (`/map/discoverable`, `/map/recent`). Sahte mod kare ızgara hücrelerini
  altıgen olarak çiziyor.
- i-caustics: açılış, giriş ve kayıt ekranlarında GPU gölgelendiricili
  "Prism & Caustics" arka planı (yüklenemezse yedek ressam, 30 kare/sn,
  arka planda ve üstü kapalıyken duruyor, sistemin "Animasyonları kaldır"
  ayarında durağan); boş durumlarda `CausticOrb`.
- i-ws: mesajlar ön plandayken WebSocket ile canlı (token ilk çerçevede,
  events -> ack, ping/pong, reauth); soket kapalıyken eski yoklama.
- i-ux: çevrimdışı bandı ve geri gelince ekrandaki listelerin yenilenmesi;
  yüklemenin arka planda sürmesi (sekme simgesinde ilerleme, bitince
  bağlantılı bildirim); "Neden kamera?" açıklaması, izin reddinde
  "Ayarları aç".

**Bu turda düzeltilenler**
- PRIV-1 (izin açıklaması): `showLocationRationale` bir amaç alıyor
  (`LocationPurpose.capture`, `nearbyFeed`, `nearbyMap`). "Yakınımda" ve
  "Konumuma git" kendi metinlerini gösteriyor (`nearby.arb`:
  `nearbyRationaleFeedBody`, `nearbyRationaleMapBody`; yalnız yaklaşık 36
  km²'lik bölge, ne zaman gönderildiği); gözlem ekleme metni değişmedi.
  Kalıcı ret ve kapalı konum servisi bildiriminde artık "Ayarları aç" /
  "Konum ayarlarını aç" eylemi var (`systemSettingsOpenerProvider`).
  Testler: `feed_nearby_test.dart`, `map_nearby_test.dart`.
- PRIV-2 / map-mylocation-enables-feed-near: "Konumuma git" artık
  `NearbyController.locate()` ile yalnız hücreyi okuyor; akışın
  "Yakınımda" bayrağını (`enabled`) yalnız akış çipi (`enable()`) açıyor.
  Test: akış kabukta açıkken "Konumuma git" sonrası akış yeniden
  yüklenmiyor ve hiçbir istek `near` taşımıyor.
- PRIV-3: `enable()` ve `locate()` 5 dakikadan genç hücreyi yeniden
  kullanıyor; iki "Konumuma git" dokunuşu tek okuma.
- PRIV-4: `current()` uygulama ön planda değilken cihazı okumuyor (eldeki
  hücreyi ya da hiçbirini döndürüyor); yenileme öne gelişte yapılıyor.
- nearby-refresh-failure-optout: arka plandaki yenileme konum bulamazsa
  "Yakınımda" kapanmıyor, önceki hücre kalıyor ve 5 dakika yeniden
  denenmiyor; konum servisi kapalıysa hücre gönderilmiyor ama seçenek
  açık kalıyor; yalnız geri alınan izin kapatıyor. Akış isteği yenilemeyi
  beklemiyor: elde hücre varsa o gönderiliyor, yenisi arka planda okunuyor.
  Kapatma sırasında süren okumanın sonucu atılıyor.
- PRIV-5 / sensitive-hexagon-centred-on-fine-cell: hassas türün hücresi
  çözünürlük 6 ebeveynine kabalaştırılınca mini harita da ebeveynin
  merkezine ortalanıyor (ince hücrenin merkezi ne çerçevede ne döşeme
  isteklerinde görünüyor). Test: `observation_hexagon_test.dart`.
- h3-fake-heatmap-tap: ısı haritası dokunuşu artık çizilen altıgenlerin
  içinde nokta testiyle bulunuyor (`polygonContains`); sahte modda cihazda
  yerel H3 gerçek hücre döndürse de hücre bilgisi açılıyor. Test: yerel
  kütüphane gibi her noktaya gerçek hücre veren H3 ikamesiyle.
- ws-backoff-reset-on-ready: başarısızlık sayacı `ready` ile değil,
  bağlantı 30 sn canlı kaldıktan sonra sıfırlanıyor; daha kısa süren
  bağlantı başarısız sayılıyor. Bekleme ilk yeniden bağlanmada da tam
  rastgele (1-2 sn), sonra 1-4, 1-8 ... 30 sn; üç başarısızlıktan sonra
  2 dakika. Testler: `messages_socket_test.dart` (art arda `ready`
  sonrası kopmalarda bekleme büyüyor), `messages_live_test.dart`.
- test-res6-directly-not-verified: P1 testi artık kayıt tutan bir H3
  ikamesiyle `latLngToCell`'in yalnız çözünürlük 6 ile bir kez
  çağrıldığını ve `cellToParent`'in hiç çağrılmadığını denetliyor.
- A1: APK'lar güncel ağaçtan yeniden derlendi (aşağıda).
- A2: kamera izni reddedilince sistem penceresinin kapanmasıyla gelen
  "resumed" kamerayı yeniden istemiyor; yalnız "Ayarları aç"tan dönüşte ya
  da "Tekrar dene" ile açılıyor. Test: `capture_ux_test.dart`.
- A3: kaba konum önce düşük doğrulukla (8 sn) okunuyor; gelmezse (ağ
  konumu olmayan emülatör, kapalı ağ konumu) en çok 10 dakikalık son
  bilinen konum, o da yoksa tek bir yüksek doğruluklu okuma (12 sn).
  Hangi doğrulukla okunursa okunsun konum aynı işlevde hücreye çevriliyor
  ve yalnız hücre çıkıyor; P2 testi düşük doğruluğun önce istendiğini
  denetliyor. Test: `test/core/location/geolocator_location_test.dart`
  (sahte `GeolocatorPlatform`).
- A5: Android `checkPermission` kalıcı reddi `denied` bildirdiği için
  kalıcı ret süreç boyunca hatırlanıyor (`LocationPermissionMemory`);
  "Neden konum?" boşuna yeniden çıkmıyor, izin verilince unutuluyor.
- A6: README'deki şifresiz HTTP notu düzeltildi: uygulamanın trafiği
  `dart:io` üzerinden ve `network_security_config.xml` ona uygulanmıyor;
  debug her `http` adresine gidebiliyor, release `Env.validate` ile
  yalnız `https` kabul ediyor. Hata ayıklama bildirimi ve XML yorumları da
  buna göre düzeltildi.
- A4 (v1'den kalma, belgelendi): `ACCESS_MEDIA_LOCATION` çalışırken
  istenmiyor; Android 10 ve sonrasında galeriden seçilen fotoğrafın EXIF
  konumu sistem tarafından siliniyor ve konum haritadan seçiliyor. İzni
  istemek yeni bir eklenti ya da yerel kanal ve cihazda deneme gerektirdiği
  için yapılmadı; README'de yazıyor.

**Dışarıda kalanlar**
- Emülatör olmadığından APK'lar Android'de çalıştırılmadı; A2 ve A3
  düzeltmeleri kamera/geolocator kaynakları okunarak ve testlerle
  doğrulandı.
- Sahte dünyanın gözlem hücreleri kare ızgara olarak kaldı; "Yakınımda"
  onayı kalıcı değil (yalnız bellek); uygulama içi "Hareketi azalt"
  ayarı ve kare süresine göre kalite düşürme yok; çevrimdışı bandı
  yalnız sekme köklerinde; sayfalı olmayan ekranlar bağlantı gelince
  kendiliğinden yenilenmiyor; bağlantı dönüşündeki liste yenilemesi
  uygulama arka plandayken de çalışabiliyor (konum okumadan).
- Android kamera eklentisi ilk reddi kalıcı retten ayırmadığı için
  "Ayarları aç" her kamera reddinde görünüyor.

**Kapılar**
- `flutter analyze`: 0 sorun. `flutter test --concurrency=3`: 534 geçti,
  18 atlandı (gerçek sunucu testleri ortam değişkeni olmadan), 0
  başarısız. `dart run tool/check_forbidden.dart`: bulgu yok.
  `merge_arb` + `gen-l10n` yeniden çalışınca fark yok.
- Özel kopyada (xvfb, Linux): `integration_test/app_flow_test.dart` (sahte
  mod) 1/1; `integration_test/real_backend_test.dart` (127.0.0.1:8000,
  şifre yalnız `--dart-define` ile) 9/9. Gerçek sunucu testine yeni
  adımlar eklendi: kostik arka planlı giriş ekranı, "Yakınımda"
  açıklaması ve `near` ile akış (sonra kapatılıyor), "Konumuma git"
  (akış seçeneği kapalı kalıyor) ve "Yakında neler var?" alt sayfası.
  Tohum denetimi: Ayşe'nin takipçi/takip/gönderi sayıları, 59 okunmamış
  bildirim, Mehmet'le okunmamış sohbet, 12 gözlem, 4 kayıtlı öğe, ilk
  gönderinin 6 beğeni / 4 yorumu, Can'ın okunmamış mesajı 0, uzman
  kuyruğunda 1 gözlem: değişmedi; çalıştırmadan kalan gönderi, yorum,
  gözlem ya da mesaj yok. (Ayşe'nin akışında iki tohum gönderisinin sırası
  zamana bağlı puanla yer değiştirdi.)
- Ekran görüntüleri ekip karalama klasöründe `mob/screens/` altında
  yenilendi; yeni dosyalar: `23_login` (kostik arka plan), `24_nearby_rationale`,
  `25_feed_nearby`, `26_map_my_location` (altıgenler), `27_map_nearby_sheet`.

**APK'lar** (ekip karalama klasöründe `mob/apk/`)
- `circuif-demo-sahte.apk` (debug, sahte mod) 220,0 MiB ve
  `circuif-demo-gercek.apk` (debug, `http://10.0.2.2:8000`) 220,0 MiB: üç
  ABI'de (arm64-v8a, armeabi-v7a, x86_64) `libflutter.so` ve `libh3.so`,
  `shaders/caustics.frag` içeride.
- `circuif-demo-sahte-x86_64-release.apk` 26,9 MiB (emülatör) ve
  `circuif-demo-sahte-arm64-release.apk` 25,5 MiB (telefon):
  `flutter build apk --release --split-per-abi
  --dart-define-from-file=config/fake.json`; Flutter'ın hata ayıklama
  anahtarıyla imzalı (depoda anahtar deposu yok), 16 KB hizalama denetimi
  geçti. R8 çalıştı, ek proguard kuralı gerekmedi (JNI ile aranan
  `com.github.dart_lang.jni.*` ve pigeon sınıfları eklentilerin kendi
  kurallarıyla korunuyor). Release APK'lar yalnız sahte modda: release
  derlemesi `http` sunucu adresini reddediyor.
- aapt: paket `org.circuif.circuif`, minSdk 26, targetSdk 36; izinler
  INTERNET, CAMERA, ACCESS_COARSE_LOCATION, ACCESS_FINE_LOCATION,
  ACCESS_MEDIA_LOCATION, ACCESS_NETWORK_STATE (ve AndroidX'in kendi
  `DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION` izni).

## İyileştirme: profil envanteri (r-profile, 2026-12-18)

**Çalışanlar**
- S12 ve S13'e "Envanter" sekmesi (`profile.tab.inventory`,
  `userProfile.tab.inventory`; Ajanda ile Rozetler arasında). Veri
  `GET /journal/summary` ve `GET /users/{user_id}/journal/summary`
  (mevcut `ProfileOperations.mySummary` / `userSummary` sabitleri, başlıktaki
  toplamlarla aynı `journalSummaryProvider`, yani tek istek).
- Kategori başına açılır bölüm (`inventory.category.<code>`), API'nin
  sırasıyla (etkin kategoriler katalog sırasında, kalkmış olanlar kodla);
  ilki açık gelir. Başlıkta kategori simgesi, adı ("Çiçek"; adı `null`
  dönen kalkmış kategori "Diğer") ve "2 tür · 3 gözlem". Satırlar
  (`inventory.species.<code>.<speciesId>`): Türkçe ad, bilimsel ad,
  "İlk: 15 Haziran 2026", "{n} gözlem", gerekiyorsa "Endemik" / "Koruma
  altında" çipi; dokununca S11 tür sayfası açılır. API kategori başına en
  çok 500 tür döndürdüğünden `unique_species` daha büyükse bölüm sonunda
  "ve {n} tür daha".
- Durumlar: yükleniyor, boş (kendi: "Doğrulanan gözlemlerindeki türler
  burada kategori kategori listelenecek.", başkası: "Görüntülenebilecek
  doğrulanmış tür yok."), hata + "Tekrar dene", aşağı çekip yenileme
  (yenileme başarısızsa eski veri kalır ve hata bildirimi çıkar).
- Gizlilik: başka kullanıcının envanteri yalnız API'nin döndürdüğü
  (görüntüleyenin görebileceği gözlemler üzerinden). 404 `user_not_found`
  gelirse yalnız "Bu kullanıcının envanteri görüntülenemiyor." (nedeni
  tahmin edilmiyor, tekrar dene düğmesi yok). Konum hiç gösterilmiyor.
- Aynı nedenle başka kullanıcının Ajanda sekmesi 404'te "Kullanıcı
  bulunamadı." yerine "Bu kullanıcının ajandası görüntülenemiyor."
  gösteriyor (gerçek sunucuda Ayşe, takip ettiği Zeynep'in profilini
  görüyor ama ajandası ve envanteri 404).
- Sahte mod: `FakeGraphWorld.summary` kategorileri artık sunucu gibi
  görüntüleme sırasında döndürüyor (önce katalog sırası, sonra kodla);
  türler en eskiden yeniye, sayılar sahte ajandayla birebir, başkasının
  envanteri yalnız onun görebildiği herkese açık doğrulanmış gözlemlerden.
- S13 sekme çubuğu dört sekmeyle kaydırılabilir oldu (dar ekranlarda
  sekme adları kesilmesin).

**Testler** (`test/features/social/inventory_test.dart`, 15 test)
- DTO: gerçek sunucunun biçimiyle (Ayşe'nin yanıtından), `null` adlı
  kategori ve 500 sınırı.
- HTTP deposu: kendi/başkası yolları, sorgu parametresi yok, Bearer, 404.
- Sahte dünya: görüntüleme sırası, türlerin sırası ve sayıların ajandayla
  tutarlılığı, başkasının görebildiği kadarı, gizli profilde 404.
- Ekran: bölüm sırası ve ilk bölümün açık gelmesi, satır içerikleri,
  "ve 2 tür daha", satırdan S11'e gidiş, boş, hata + tekrar dene, başkası
  için 404 (nötr durum) ve kendi 404'ü (hata), aşağı çekip yenileme;
  sahte modda S12 sekmesi ve S11'e gidiş, S13 sekmesi, S13'te envanter ve
  ajanda 404'leri.
- `profile_screens_test.dart`: Rozetler sekmesi artık kaydırılabilir
  sekme çubuğunda görünür kılınıp dokunuluyor.

**Gerçek sunucu (salt okuma, Ayşe)**
- `test/real_backend/real_backend_test.dart`'a "profile: inventory of the
  caller and of followed users" eklendi: kendi envanteri ve takip ettiği
  herkesinki HTTP deposuyla ayrıştırılıyor, toplamlar kategorilerle,
  türlerin sırası ve 500 sınırı denetleniyor; 404 yalnız
  `user_not_found` olabilir. 10/10 geçti (dondurulmuş hesap testi ortam
  değişkeni olmadan atlandı).
- `integration_test/real_backend_test.dart`: profil menüsü adımına
  Envanter sekmesi eklendi (Ajanda'dan sonra, bölümler hatasız yüklenmeli;
  ekran görüntüsü `28_inventory`). Özel kopyada (xvfb, Linux) bu test
  geçti; Ayşe'nin envanteri: 7 kategori, 12 gözlem, 12 tür. Çalıştırma
  sonrası Ayşe'nin `/journal/summary` yanıtı bayt bayt aynı; hiçbir şey
  yazılmadı.
- Ekran görüntüsü ekip karalama klasöründe `mob/screens/28_inventory.png`.

**Dışarıda kalanlar**
- Envanter satırlarında tür görseli yok (API'de `cover_image_url` yok) ve
  500'ü aşan türler sayfalanamıyor: `API_EKSIKLERI.md`.
- Kategori satırından ajandayı o kategoriye süzme (TASK.md M6 akışı) bu
  turda yapılmadı; ajanda sekmesinde kategori çipleri hâlâ yok.

## İyileştirme: hareketi azaltma ve 429 geri sayımları (r-polish, 2026-12-18)

**Yapılanlar**
- "Hareketi azalt" (S25, `Key('appSettings.motion')`): Uygulama ayarlarında
  Sistem / Açık / Kapalı; tema gibi cihazda (`shared_preferences`,
  `reduce_motion`) saklanıyor, yeniden açılışta okunuyor
  (`reduceMotionProvider`, `lib/app/preferences.dart`).
- DESIGN_SYSTEM.md 9.3'e göre: hareket, sistemin "Animasyonları kaldır"
  ayarı açıkken YA DA ayar "Açık" iken azalıyor; "Kapalı" sistem ayarını
  geçersiz kılmıyor (yalnız uygulama ek azaltma yapmıyor).
  `lib/design_system/motion_policy.dart`: `ReduceMotion`, `MotionPolicy.of(
  context).reduced`, `MotionPolicyScope` (`MaterialApp.builder` içinde;
  azaltılmışken `MediaQuery.disableAnimations` açılıyor ve sayfa geçişleri
  150 ms solmaya dönüyor). Ağacın biçimi iki durumda aynı; ayar değişince
  açık sayfalar baştan kurulmuyor.
- Bağlananlar: kostik arka plan (durağan kare, ticker yok), sayfa geçişleri
  (kayma/yakınlaşma yerine 150 ms solma), alt sekme göstergesi (anında).
  Belgenin listesindeki öteki öğeler (dönen yanardöner kenar, iskelet
  parıltısı, `Hero`, basma ölçeği, işleniyor simgesinin dönmesi) uygulamada
  hareketli olarak yok; ilerleme göstergeleri ve geri sayımlar belgeye
  uygun olarak azaltılmış harekette de çalışıyor.
- Akış 429 (S05): `feedRateLimitProvider` sayfa düzeyinde kilit. Bir 429
  (`Retry-After`, yoksa 30 sn) iki sekmeyi de kilitliyor; süre dolana kadar
  ilk sayfa, sonraki sayfa, yenileme, "Tekrar dene" ve bağlantı dönüşü
  yenilemesi istek göndermiyor (yerelde kalan süreli 429). Hata metni
  `rateLimitedMessage` ile saniye saniye geri sayıyor ("x saniye sonra
  tekrar dene"), "Tekrar dene" düğmeleri süre bitene kadar kapalı; bitince
  "Bekleme süresi doldu. Şimdi tekrar deneyebilirsin." ve düğme açık.
  Öğeler yüklüyken yenileme 429 alırsa çevrimdışı bandı yerine geri sayan
  satır (`Key('feed.rateLimited')`) çıkıyor. Kilit her girişte sıfırlanıyor.
- Harita 429 bandı (`Key('map.rateLimited')`): saniye saniye geri sayıyor ve
  sıfırda kayboluyor; katmanlar denetleyicinin zamanlayıcısıyla yeniden
  yükleniyor (davranış değişmedi).
- Ortak: `CountdownBuilder` (tasarım sistemi; değer değiştiği anda uyanan
  tek atımlık zamanlayıcı, sıfırda durur), `ErrorView` / `InlineErrorRow`
  için `retryEnabled`, `PagedListView` için `retryLocked` ve
  `refreshErrorBanner` (varsayılanlar eski davranış).

**Bilerek dışarıda kalanlar**
- (4) Süresi dolmuş imzalı görsel adresinde gönderiyi bir kez yeniden
  çekme yapılmadı (zaman kutusu); görsel hatasında eski davranış sürüyor.
- Tema geçişinin `AnimatedTheme` süresi ve alt sayfa/snackbar giriş
  animasyonları azaltılmış harekette değiştirilmedi (belgenin tablosunda
  yoklar).

**Testler**
- `test/design_system/motion_policy_test.dart`: Sistem/Açık/Kapalı ile
  platform bayrağı tablosu; uygulama içinde (`CircuifApp`) kayıtlı "Açık"
  ile kostik ticker'ı yok ve geçiş 150 ms; "Kapalı" + sistem bayrağı yine
  azaltıyor; ayar canlı değişince sayfa durumu korunuyor; S25 segmentleri,
  saklama ve yeniden açılışta okuma.
- `test/design_system/countdown_test.dart`: yukarı yuvarlama, saniyede bir
  atım, sıfırdan sonra zamanlayıcı yok, yeni bitiş zamanıyla yeniden başlama.
- `test/features/feed/feed_rate_limit_test.dart`: kilit sırasında istek yok,
  kalan süreli yerel 429, 30 sn varsayılan; ilk yüklemede geri sayım, kapalı
  düğme, öteki sekmeden istek gitmemesi, süre bitince yeniden deneme;
  sonraki sayfada 429 öğeleri koruyor, yenileme istek göndermiyor ve
  çevrimdışı bandı çıkmıyor.
- `test/features/map/map_rate_limit_band_test.dart`: bant 3-2-1 sayıp sıfırda
  kayboluyor, katmanlar yükleniyor.

## İyileştirmeler (2. tur): son durum (improve-fixer, 2026-12-18)

İkinci turun iki biriminin (r-profile, r-polish) ardından iki bağımsız
inceleme 6 bulgu bildirdi (ikisi aynı sorunun iki raporu). Her bulgu önce
kodla çürütülmeye çalışıldı; hiçbiri çürütülemedi. Beşi kodda düzeltildi ve
her birine regresyon testi eklendi; altıncısı (eski APK'lar) APK'ların
yeniden derlenmesiyle kapandı. Hiçbir iyileştirme önceki davranışa geri
alınmadı.

**Her iyileştirmenin getirdiği**
- r-profile: S12 ve S13'te "Envanter" sekmesi (`GET /journal/summary`,
  `GET /users/{id}/journal/summary`; başlıktaki toplamlarla aynı istek).
  Kategori başına açılır bölüm (API sırası, ilki açık, "2 tür · 3 gözlem"),
  satırda Türkçe ve bilimsel ad, ilk gözlem tarihi, gözlem sayısı,
  "Endemik" / "Koruma altında"; satırdan S11 tür sayfası; 500 sınırı için
  "ve n tür daha"; boş, hata, yenileme durumları. Başka kullanıcıda 404
  `user_not_found` yalnız nötr metin ("Bu kullanıcının envanteri
  görüntülenemiyor.", ajandada da benzeri). Sahte dünya kategorileri sunucu
  gibi sıralıyor.
- r-polish: Uygulama ayarlarında "Hareketi azalt" (Sistem / Açık / Kapalı,
  cihazda saklanır; sistem bayrağı YA DA "Açık" hareketi azaltır, "Kapalı"
  sistem ayarını geçersiz kılmaz): kostik arka plan durağan kare, sayfa
  geçişleri 150 ms solma, alt sekme göstergesi anında. Akışta 429 sayfa
  düzeyinde kilit (iki sekme de `Retry-After` dolana kadar istek
  göndermez, metin saniye saniye geri sayar, "Tekrar dene" süre bitince
  açılır, yenileme 429'unda çevrimdışı bandı yerine geri sayan satır).
  Haritanın 429 bandı saniye saniye geri sayıp sıfırda kaybolur.

**Bu turda düzeltilenler**
- inventory-empty-no-refresh: boş envanter aşağı çekilerek yenilenemiyordu
  (yalnız dolu listede `RefreshIndicator` vardı; sağlayıcıyı başka hiçbir
  şey geçersiz kılmadığı için ilk gözlem doğrulanınca bile sekme oturum
  boyunca boş kalıyordu). Boş ve "görüntülenemiyor" durumları da artık
  her zaman kaydırılabilir bir liste içinde aynı yenilemeye bağlı; dolu
  liste de `AlwaysScrollableScrollPhysics` ile kısa içerikte yenilenebiliyor.
  Test: boş envanter aşağı çekilince yeniden isteniyor ve kategoriler
  geliyor.
- inventory-refresh-404-keeps-stale(-data) (iki rapor): başka kullanıcının
  envanteri bir kez yüklendikten sonra yenileme 404 alırsa Riverpod eski
  değeri hatada tuttuğundan eski liste ve başlıktaki toplamlar kalıyor ve
  "Kullanıcı bulunamadı." bildirimi çıkıyordu. Artık 404 kolu veri
  kolundan önce denetleniyor; yenileme 404'ünde bildirim çıkmıyor, sekme
  nötr duruma geçiyor ve profil (`userProfileProvider`) yeniden isteniyor;
  S13 başlığı da 404'te toplamları gizliyor. Ortak yardımcı
  `isHiddenJournal` (profile_state.dart) ajanda, envanter ve başlıkta
  kullanılıyor. Geçici hatalarda (ağ, 5xx) eski veri ve bildirim eskisi
  gibi. Testler: başka kullanıcı, ilk yükleme dolu, yenileme 404 ->
  `inventory.unavailable`, liste yok, bildirim yok; sahte modda S13'te
  yenileme 404'ü envanteri ve `userProfile.totals`'ı kaldırıyor.
- countdown-1s-fallback-lag: `CountdownBuilder` 50 ms'den kısa her
  beklemeyi bir saniyeye çeviriyordu; gerçek saatte kalan süre tam
  saniyenin hemen üstündeyken her atım bir saniye geç kalıyor, sıfır
  yaklaşık 1 sn geç geliyordu (akışın "Tekrar dene"si ve harita bandı geç
  açılıp kapanıyordu). Artık bir saniyelik yedek yalnız saat bir önceki
  uyanıştan beri hiç ilerlememişse (test saati) kullanılıyor; öteki
  durumlarda bekleme milisaniyeye yukarı yuvarlanıyor. Testler: 4,03 sn
  kala 30 ms sonra 4'e iniyor ve sıfır tam bitişte geliyor; ilerlemeyen
  saatte saniyede en çok bir uyanış.
- nav-indicator-test-tautological: alt sekme göstergesi testi kendi
  kurduğu `NavigationBar`'ı denetliyordu. Artık gerçek uygulama (kendi
  yönlendiricisi, oturum açık) kayıtlı "Açık" ile pompalanıyor ve
  `nav.bar`'ın `animationDuration`'ı `Duration.zero`, varsayılanda `null`
  bekleniyor. `home_shell.dart`'taki bağlama kaldırılınca test kırılıyor
  (denendi).
- android-apk-stale-round2: APK'lar 2. turdan önce derlenmişti; dördü de
  güncel ağaçtan yeniden derlendi (aşağıda). Release `libapp.so` ve debug
  `kernel_blob.bin` içinde `appSettings.motion`, `inventory.category`,
  `feed.rateLimited` ve `isHiddenJournal` bulunuyor.

**Dışarıda kalanlar**
- (r-polish 4) Süresi dolmuş imzalı görsel adresinde gönderiyi yeniden
  çekme yapılmadı (kabul edildi); tema geçişi ve alt sayfa/snackbar
  girişleri azaltılmış harekette değişmedi (DESIGN_SYSTEM 9.3 tablosunda
  yoklar).
- Envanterde tür görseli yok ve 500'ü aşan türler sayfalanamıyor (API
  eksikleri); kategoriden ajandayı süzme (M6) yapılmadı.
- Ajanda sekmesi (`PagedListView`) yenilemede 404 alırsa eski girdileri
  tutup çevrimdışı bandını gösteriyor (v1'den kalma liste davranışı; ilk
  yüklemedeki 404 nötr metinle doğru). Profil 404 olursa (ör. engellenme)
  S13 de eski profili tutuyor (v1). Bu turun kapsamı dışında kaldı.
- Emülatör olmadığından APK'lar Android'de çalıştırılmadı; 429 geri
  sayımları gerçek sunucuda kasten tetiklenmedi (tohum kullanıcılarının
  sınırı tüketilmesin diye), birim ve widget testleriyle doğrulandı.

**Kapılar**
- `flutter analyze`: 0 sorun. `flutter test --concurrency=3`: 572 geçti, 19
  atlandı (gerçek sunucu testleri ortam değişkeni olmadan), 0 başarısız.
  `dart run tool/check_forbidden.dart`: bulgu yok. `merge_arb` +
  `gen-l10n` yeniden çalışınca fark yok (967 ileti).
- Özel kopyada (tar ile, xvfb, Linux): `integration_test/app_flow_test.dart`
  (sahte mod) 1/1; `integration_test/real_backend_test.dart`
  (127.0.0.1:8000, şifre yalnız `--dart-define` ile) 9/9. Gerçek sunucu
  testinin profil menüsü adımına Uygulama ayarları ("Hareketi azalt")
  eklendi. Tohum denetimi (Ayşe'nin takipçi/takip/gönderi sayıları, 59
  okunmamış bildirim, Mehmet'le okunmamış sohbet, 12 gözlem, 4 kayıtlı öğe,
  akışın ilk gönderilerinin beğeni/yorum sayıları, Can'ın okunmamış
  bildirim ve mesajları, uzman kuyruğunda 1 gözlem, Ayşe'nin
  `/journal/summary` yanıtının özeti): çalıştırmadan önce ve sonra aynı.
- Ekran görüntüleri ekip karalama klasöründe `mob/screens/` altında
  yenilendi (29 dosya; kostik arka planlı giriş `23_login`, "Yakınımda"
  akışı `25_feed_nearby`, altıgenli harita `26_map_my_location`, envanter
  `28_inventory`); yeni dosya: `29_app_settings` ("Hareketi azalt").

**APK'lar** (ekip karalama klasöründe `mob/apk/`, eskileri silinip
yeniden derlendi)
- `circuif-demo-sahte.apk` (debug, `--dart-define-from-file=config/fake.json`)
  220,0 MiB ve `circuif-demo-gercek.apk` (debug,
  `--dart-define=CIRCUIF_API_BASE_URL=http://10.0.2.2:8000`) 220,0 MiB: üç
  ABI'de (arm64-v8a, armeabi-v7a, x86_64) `libflutter.so` ve `libh3.so`,
  `shaders/caustics.frag` içeride.
- `circuif-demo-sahte-x86_64-release.apk` 26,9 MiB (emülatör) ve
  `circuif-demo-sahte-arm64-release.apk` 25,5 MiB (telefon):
  `flutter build apk --release --split-per-abi
  --dart-define-from-file=config/fake.json`. Flutter'ın hata ayıklama
  anahtarıyla imzalı (`CN=Android Debug`, depoda anahtar deposu yok),
  `zipalign -c -P 16` (16 KB hizalama) dördünde de geçti. R8 sorunsuz;
  ek proguard kuralı gerekmedi (bu turda Java/Kotlin tarafı ve eklentiler
  değişmediği için R8 çıktısı önceki derlemeden olduğu gibi kullanıldı).
  Release APK'lar yalnız sahte modda: release derlemesi `http` sunucu
  adresini reddediyor (`Env.validate`), şifresiz HTTP yalnız debug'da.
- aapt: dördünde paket `org.circuif.circuif`, minSdk 26, targetSdk 36;
  izinler INTERNET, CAMERA, ACCESS_COARSE_LOCATION, ACCESS_FINE_LOCATION,
  ACCESS_MEDIA_LOCATION, ACCESS_NETWORK_STATE (ve AndroidX'in kendi
  `DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION` izni).
- README'nin kurulum bölümü güncellendi: emülatörde sunucusuz x86_64
  release, emülatörde gerçek sunucuyla `circuif-demo-gercek.apk`,
  telefonda arm64 release; release APK'ların neden yalnız sahte modda
  olduğu ve dört APK'nın aynı paket adını taşıdığı yazıyor.

## İyileştirme: mobil güvenlik ve sağlamlık (m-hardening, 2026-12-18)

**Düzeltilenler**
- Eski veri ve gizlilik: başka kullanıcının Ajanda ve Gönderiler sekmesi
  yenilemede ya da sonraki sayfada 404 `user_not_found` alınca eski
  girdileri tutup çevrimdışı bandını gösteriyordu. `CursorPager` artık
  isteğe bağlı `isUnavailable` ile böyle bir hatada yüklü öğeleri atıp ilk
  yükleme hatası durumuna dönüyor; `PagedListView`'ın yeni `unavailable`
  kurucusu bunun yerine nötr durumu (`journal.unavailable`,
  `profilePosts.unavailable`; "Bu kullanıcının ajandası/gönderileri
  görüntülenemiyor.", tekrar dene düğmesi yok, aşağı çekince yeniden
  soruyor) gösteriyor. Liste böyle 404'e dönünce profil de yeniden
  isteniyor. S13 profil yeniden yüklemesi 404 alırsa eski profil yerine
  "Bu profil görüntülenemiyor." gösteriliyor (404 kolu veri kolundan önce).
- Süresi dolmuş ön imzalı görseller: akış, profil ve kaydedilenlerdeki
  `PostCard` (fotoğraflar ve paylaşılan gözlem kartı) görsel hatasında
  `GET /posts/{id}` ile gönderiyi bir kez yeniden istiyor; yanıt
  `postCacheProvider`'da tutuluyor ve kart yeni adresleri kullanıyor. Aynı
  gönderi liste onu yeniden yükleyene kadar bir daha istenmiyor (döngü
  yok); 404 gönderiyi listelerden kaldırıyor, öteki hatalarda yer tutucu
  kalıyor. Oturum değişince bu durum da sıfırlanıyor.
- Yenileme yarışı: paralel iki istekten ikincisinin 401'i ilk yenileme
  bittikten sonra gelirse (`token_revoked` kodunda) ikinci kez yenileme
  yapılıyordu. Artık istek gönderildikten sonra başka bir çağrı jetonu
  yenilediyse o yeni jetonla tekrar deneniyor; o da reddedilirse yine tek
  yenileme yapılıyor.
- Çıkıştan sonra oturumun geri gelmesi: yenileme sürerken oturum yerelde
  kapanırsa (`endSessionLocally`, 401 sonrası çıkış) gelen yanıt yeni
  yenileme jetonunu güvenli depolamaya yazıyor ve sonraki açılışta oturumu
  geri getiriyordu; yeni girişten sonra da eski yenilemenin jetonları yeni
  oturumun üstüne yazılabiliyordu. Oturum dönemi (`_epoch`) ile böyle bir
  yanıt artık atılıyor; yeni çağrılar biten oturumun yenilemesine
  katılmıyor.
- Android 12+ cihazdan cihaza aktarım: `allowBackup="false"` aktarımı
  durdurmuyor; `data_extraction_rules.xml` bulut yedeğini ve aktarımı her
  alan için kapatıyor (Keystore anahtarı taşınmadığından aktarılan güvenli
  depolama zaten çözülemezdi).

**Doğrulananlar (değişiklik gerekmedi)**
- Manifest: yalnız başlatıcı etkinlik dışa açık, derin bağlantı / VIEW
  süzgeci, servis, alıcı veya sağlayıcı yok; release ve profile
  derlemelerinde şifresiz HTTP yok, debug ağ yapılandırması yalnız
  localhost, 127.0.0.1 ve 10.0.2.2.
- `flutter_secure_storage` 11.2: varsayılan Android seçenekleri AES-GCM
  veri şifrelemesi ve Keystore'da RSA OAEP anahtar sarmalama; ek seçenek
  gerekmedi. Erişim jetonu yalnız bellekte.
- Günlük: `AppLogger` release'te hiçbir şey yazmıyor; HTTP günlüğü yalnız
  yöntem, yol şablonu, durum, süre ve istek kimliği; istisnalar yalnız tür
  ve kodla. Jeton yalnız WebSocket'in ilk çerçevesinde, adreste değil.
- Şifre alanları gizli, öneri ve otomatik düzeltme kapalı (gösterilince
  de); gizliyken kopyala/kes kapalı (Flutter). Uygulama panoya bir şey
  yazmıyor. WebView yok; dış bağlantılar yalnız `https` (duyuru metni,
  GBIF) ya da `http(s)` (tür fotoğrafı kaynağı) ve kullanıcı dokununca
  dış tarayıcıda açılıyor. Release derlemesi `https` olmayan sunucu
  adresini reddediyor (`Env.validate`, testli).
- Çıkış: kullanıcıya ait durum tutan sağlayıcılar `sessionGenerationProvider`
  ile sıfırlanıyor (gönderi önbelleği, engellenenler, akış kilidi, listeler,
  yakalama taslağı).
- `flutter pub outdated`: güvenlik düzeltmesi içeren yama/küçük sürüm yok
  (sqflite 2.4.8, sqflite_android 2.4.8, sqflite_common 2.5.19 ve
  vector_math 2.4.4 yalnız hata düzeltmesi; geolocator 14.2.0 ve
  cupertino_icons 2.0.0 kısıtlarla çözülemiyor ya da ana sürüm). Paket
  sürümü değiştirilmedi.

**Testler**
- `test/design_system/paged_list_unavailable_test.dart` (4),
  `test/features/social/profile_unavailable_test.dart` (4),
  `test/features/posts/post_image_refetch_test.dart` (5),
  `test/core/auth/session_refresh_race_test.dart` (4),
  `test/core/auth/sign_out_clears_state_test.dart` (1),
  `test/app/android_manifest_test.dart` (3),
  `test/design_system/password_field_test.dart` (2).

**Dışarıda kalanlar**
- Görsel yeniden çekme yalnız gönderi kartlarında; gözlem ayrıntısı,
  sohbet ve uzman paneli zaten kendi yeniden çekmesine sahip. Ajanda
  satırlarının ve kayıtlı türlerin küçük görsellerinde bu turda yapılmadı
  (zaman kutusu); hatada eski yer tutucu davranışı sürüyor.
- Bellekteki çözülmüş görsel önbelleği çıkışta boşaltılmıyor (anahtarı
  imzalı adres; yeni oturum bu adresleri bilmiyor).

## İyileştirme: moderatör paneli (m-moderator, 2026-12-18)

Faz 5 uzman ve moderatör paneli istiyordu; uzman paneli vardı, bu turda
`moderator` rolü için moderatör paneli eklendi
(`lib/features/moderation/`, sahte sunucu `lib/fake_api/moderation/`,
metinler `lib/l10n/parts/moderation.arb`).

**Çalışanlar**
- Giriş: Profil menüsünde "Moderatör paneli" (`profile.menu.moderationPanel`),
  yalnız `UserMe.role == moderator` iken. Rotalar `/moderation` ve
  `/moderation/reports/:reportId`; `sessionRedirect` moderatör olmayan
  herkesi (kullanıcı, uzman, bilinmeyen rol) akışa yönlendiriyor
  (`AppRoutes.isModeratorOnly`). Uzman paneli rotaları da moderatöre kapalı
  kalıyor (görev ayrılığı, docs/architecture.md RBAC).
- Kuyruk (`GET /admin/reports`): "Bekleyenler" (durum gönderilmez: açık
  şikâyetler önceliğe, sonra yaşa göre), "İşlem yapılanlar" ve "Yok
  sayılanlar" (`status=actioned|dismissed`, en yeniden). Hedef türü, neden
  ve kaynak (kullanıcı şikâyeti / otomatik denetim) süzgeçleri, imleçli
  sayfalar (`CursorPager`, süzgeç başına ayrı liste). Satırda hedef türü ve
  neden, "Acil"/"Öncelik n", kaynak, karar, açıklama, şikâyet eden (ya da
  otomatik denetim kuralı), içerik sahibi, hedefteki açık şikâyet sayısı.
  Ayrıntıdan dönünce liste yenileniyor.
- Ayrıntı (`GET /admin/reports/{id}`): şikâyet özeti (durum, öncelik,
  kaynak, sahibin rolü ve hesap durumu, tarihler, karar veren ve not) ve
  hedefin önizlemesi yalnız API'nin döndürdüğüyle: gönderi (tür, durum,
  görünürlük, sahibi sildi mi, metin, EXIF'siz küçük görseller), yorum
  (yanıt mı, durum, metin), kullanıcı (avatar, ad, biyografi, durum, üyelik
  tarihi), gözlem (küçük görsel, tür, durum, gözlem tarihi; konum yalnız
  "Herkese açık konum: Genelleştirilmiş" / "Konum gizli" gibi türüyle,
  hiçbir koordinat ya da hücre yazılmıyor), mesaj (yalnız şikâyet edilen
  mesaj, gönderen ve görsel). `available == false` ise "Bu içerik artık
  yok."
- Karar (`POST /admin/reports/{id}/resolve`, yalnız açık şikâyette): "Yok
  say", "İçeriği kaldır" (kullanıcı, gözlem ve mesaj için "geri alınamaz"
  uyarısı), "Kaldır ve hesabı yasakla" (sahibi yoksa, moderatörse ya da
  kendisiyse gösterilmez). Her biri onay penceresinde isteğe bağlı not
  (en çok 2000 karakter, boşsa gönderilmez). Başarıda "Karar kaydedildi,
  n şikâyet kapandı." ve kuyruğa dönüş.
- Doğrudan işlemler: gönderi ve yorum için kaldır / yeniden yayımla
  (`/admin/posts|comments/{id}/remove|restore`, isteğe bağlı not), içerik
  sahibi için hesabı yasakla / yasağı kaldır (`/admin/users/{id}/ban|unban`,
  onaylı; API gerekçe almadığından not alanı yok, pencere gerekçenin karar
  notuna yazılmasını söylüyor). İşlemden sonra ayrıntı yeniden çekiliyor.
- Hatalar Türkçe: 409 `report_already_resolved` (ayrıntı yenilenir ve
  salt okunur olur), 422 `cannot_moderate_self` / `cannot_target_self`, 403
  `cannot_target_staff`, 409 `not_banned`, 404 hedef yok, 404
  `report_not_found`. 403 `permission_denied` (rol değişti) paneli kapatıp
  profile döner ve `GET /auth/me` yeniler. Kararlar hiçbir zaman otomatik
  yeniden gönderilmiyor.
- Sahte mod: `moderator@example.com` (her ≥10 karakterli şifre) moderatör
  olarak açılıyor. `FakeModerationWorld` sahte dünyanın içeriğinden
  şikâyetler tohumluyor: hassas konumlu gözlem (öncelik 0), taciz edilen
  kullanıcı (1), iki ayrı telif şikâyetli fotoğraf gönderisi (açık şikâyet
  sayısı 2), spam yorum, bağlantı yüzünden bekletilen notun otomatik
  şikâyeti ve bir yok sayılmış geçmiş kaydı. Kurallar sunucudaki gibi:
  yalnız moderatör, çözüm hedefin bütün açık şikâyetlerini kapatır,
  `dismiss` bekleyen gönderiyi yayımlar, kaldırma/yasak gerçekten
  uygulanır (yasaklı hesabın oturumları biter), kendine ve moderatöre işlem
  yok. Sadeleştirme: kaldırılan yorum herkesten gizleniyor (sahte sosyal
  depoda yorum durumu yok) ve mesaj şikâyeti tohumlanmadı.

**Testler** (`test/features/moderation/`, 29 test)
- DTO'lar gerçek sunucu biçiminde (her önizleme türü, bilinmeyen değerler),
  istek gövdeleri yalnız şema alanlarıyla (boş not gönderilmez, yasakta
  gövde yok), süzgeç sorgusu.
- HTTP deposu: yollar, yöntemler, sorgu, Bearer, gövdeler; 5xx'te karar
  yeniden gönderilmiyor.
- Sahte dünya: rol denetimi, sıralama, süzgeçler, süzgece bağlı imleçler,
  gözlem önizlemesinde ham konum yok, çözüm/geri yükleme/yasak/yasak
  kaldırma ve hata kodları.
- Ekranlar: rol kapısı (`sessionRedirect` tablosu; menü girişi yalnız
  moderatörde, kullanıcı ve uzmanda yok), kuyruk ve süzgeçler, not ile
  kaldırma ve kuyruğun yenilenmesi, yasakla/yasağı kaldır onayları, zaten
  çözülmüş şikâyet, panele giren sıradan kullanıcının geri gönderilmesi,
  gözlem önizlemesinde koordinat yok, mesaj önizlemesi.
- `test/real_backend/moderation_test.dart` (salt okuma; ortam değişkeni
  `CIRCUIF_REAL_BACKEND_MODERATOR_EMAIL` olmadan atlanır): kuyruk, geçmiş,
  her ayrıntı ve süzgeçler ayrıştırılıyor, hassas türün önizlemesi tam
  konum vermiyor, sıradan kullanıcıya 403.

**Gerçek sunucu**
- Bu turda 127.0.0.1:8000'deki sunucu kapalıydı (API, RabbitMQ ve RustFS
  çalışmıyordu; kurallar gereği yeniden başlatılmadı). Şemalar
  docs/openapi.json'dan (uygulamanın sözleşme dosyasıyla bayt bayt aynı,
  güncelleme gerekmedi) ve sunucu kodundan (`app/modules/social/
  admin_router.py`, `reports.py`, `auth/service.py`) alındı. Gerçek
  sunucuda karar denemesi yapılmadı: şikâyet kayıtları API ile
  silinemediğinden yazan bir deneme tohumda kalıcı bir "yok sayıldı"
  kaydı bırakırdı; okuma testi sunucu açıkken çalıştırılabilir.

**Dışarıda kalanlar**
- Destek talebi yönetimi (`/admin/support/tickets`, `support:handle`)
  zaman kutusu nedeniyle yapılmadı.
- Yasaklı hesap listesi ve doğrudan yasak gerekçesi API'de yok
  (API_EKSIKLERI.md).

## Güvenlik turu: son durum (sec-fixer-mobile, 2026-12-18)

Güvenlik turunun iki mobil birimi (m-moderator: moderatör paneli,
m-hardening: mobil güvenlik ve sağlamlık) ağaca girdikten sonra bağımsız
inceleme mobil tarafta 6 bulgu bildirdi (MOB-SEC-1..6). Her bulgu önce kod
okunarak ve bulguyu yeniden üreten bir testle çürütülmeye çalışıldı;
hiçbiri çürütülemedi. Altısı da kökünden düzeltildi ve her birine
regresyon testi eklendi; testlerin düzeltme geri alınınca kırıldığı
denendi (MOB-SEC-6 gerçek sunucuda oturum sayılarıyla doğrulandı).

**Turun getirdikleri**
- m-moderator: yalnız `moderator` rolüne açık moderatör paneli (Profil
  menüsü > "Moderatör paneli"): şikâyet kuyruğu, işlem yapılanlar ve yok
  sayılanlar, süzgeçler, şikâyet ayrıntısı ve hedefin güvenli önizlemesi,
  kararlar ve doğrudan işlemler, onay pencereleri; sahte modda
  `moderator@example.com`.
- m-hardening: başka kullanıcının ajanda/gönderiler sekmesi ve S13 profili
  yenilemede 404 alınca eski veriyi atıyor; süresi dolmuş görselde
  gönderi bir kez yeniden isteniyor; yenileme yarışı ve paralel 401'ler
  düzeltildi; Android 12+ cihazdan cihaza aktarım kapatıldı.

**Bu turda düzeltilenler**
- MOB-SEC-1 (sahte modda iki ayrı şikâyet deposu): `POST /reports` ve
  "Şikayetlerim" `FakeGraphWorld.reports`'u, moderatör kuyruğu kendi
  listesini kullanıyordu; uygulamada gönderilen şikâyet kuyruğa düşmüyor,
  moderatör kararı şikâyet edene yansımıyordu, iki tohum çelişiyordu.
  Artık tek depo var: `lib/fake_api/graph/fake_reports.dart`
  (`FakeReportStore`, sahte sunucuya bağlı, ilk kullanımda tohumlanır).
  İki tohum birleşti (Demo'nun Can hakkındaki şikâyeti tek kayıt:
  taciz, "İnceleniyor"). Sunucu gibi bir kişinin bir hedefe tek açık
  şikâyeti olur (tekrarında açık olan döner), hedef sahibi şikâyet anında
  kaydedilir, "Şikayetlerim" kararın durumunu ve tarihini (`handled_at`)
  gösterir. Test: demo şikâyet eder, moderatör kuyrukta bulup karara
  bağlar, demo "Şikayetlerim"de `actioned` ve karar tarihini görür.
- MOB-SEC-2 (gönderi ayrıntısı eski görsel adresini gösteriyordu):
  görsel hatasından sonra yeniden istenen kart, ayrıntının taze
  `GET /posts/{id}` yanıtını gölgeliyordu. Ayrıntı ve düzenleme yanıtı
  artık `PostCache.rememberFresh` ile yeniden istenmiş kartın yerine
  geçiyor ve yeniden deneme hakkını geri veriyor. Test: listede yeniden
  istenen adres de bozuk, ayrıntı taze adres getiriyor, kart taze adresi
  gösteriyor.
- MOB-SEC-3 (yenilemede 403 paneli kapatmıyordu): kuyruğun sayfalayıcısı
  `isUnavailable: isModerationPermissionLost` ile çalışıyor; yenilemede ya
  da sonraki sayfada 403 `permission_denied` gelince yüklenmiş şikâyetler
  atılıyor ve panel kapanıyor. Test: kuyruk açıkken rol kalkıyor, aşağı
  çekip yenileme profile dönüyor.
- MOB-SEC-4 (önizlemede `deleted` yanlış okunuyordu): mesajda `deleted`
  moderatör kaldırmasında da geliyor; "Sahibi sildi" yerine nötr
  "Silinmiş" çipi gösteriliyor. Gözlemde de "Silinmiş" çipi var ve silinmiş
  gözlem için "İçeriği kaldır" kararı sunulmuyor. Sahte dünya silinmiş
  gözlemi sunucu gibi `deleted: true` ile önizliyor. Testler: iki önizleme
  testi ve silinmiş gözlemli açık şikâyette karar düğmeleri.
- MOB-SEC-5 (jeton yazılırken oturum kapanırsa): yenilenen jeton güvenli
  depoya yazılırken oturum kapanırsa jetonlar belleğe geri dönüyor ve
  bekleyen istek eski oturumla gidiyordu; depodaki sonuç platformun yazma
  ve silme sırasına bağlıydı. Artık depo işlemleri sırayla yürüyor (çıkışın
  silmesi bekleyen yazmadan sonra çalışır) ve yazmadan sonra oturum dönemi
  yeniden denetleniyor: değiştiyse jeton belleğe alınmıyor, bekleyen
  çağrı `SessionExpiredException` alıyor. Aynı koruma
  `adoptTokens` (şifre değiştirme) için de geçerli. Test: yazması
  bekletilen bir depo, yazma sürerken `endSessionLocally`; istek
  gönderilmiyor, depo boş, bellekte jeton yok.
- MOB-SEC-6 (gerçek sunucu testi oturum bırakıyordu):
  `test/real_backend/moderation_test.dart` açtığı oturumları sonunda
  `signOut` ile kapatıyor. Gerçek sunucuda doğrulandı: Deniz ve Ayşe'nin
  etkin yenileme jetonu sayısı test öncesi ve sonrası aynı.

**Gerçek sunucu testine eklenenler**
- `integration_test/real_backend_test.dart`'a moderatör adımı:
  `deniz.sahin@example.org` ile giriş, Profil menüsünden panel, kuyruk ve
  ilk şikâyetin ayrıntısı (karar verilmez), sonra "Çıkış yap" ile oturum
  kapatılır. Yeni ekran görüntüleri `30_moderation_queue` ve
  `31_moderation_detail`.
- Testin sonundaki temizlik kapsayıcıları (Ayşe, Can) da artık çıkış
  yapıyor.

**Dışarıda kalanlar**
- Arayüzden giriş yapan eski gerçek sunucu adımları (akış, profil, uzman
  vb.) çıkış yapmadan bitiyor; her çalıştırma Ayşe ve Elif için birer
  etkin oturum bırakıyor (önceki turlardan kalma davranış; tohum içeriği
  değişmiyor). Bu turun ilk çalıştırmasında moderatör adımının son
  dokunuşu yanlış anahtar yüzünden düştü ve Deniz için bir oturum açık
  kaldı (jetonu yalnız bellekteydi, API ile kapatılamaz); anahtar
  düzeltildi, ikinci çalıştırma oturumunu kapattı.
- Sahte modda mesaj şikâyetinin sahibi ve önizlemesi yok (mesaj dünyası
  sahte sunucunun parçası değil); ayrıntıda "Bu içerik artık yok." görünür.
- Gerçek sunucuda karar veren bir test yok: şikâyet kayıtları API ile
  silinemediği için tohumda iz bırakırdı. Destek talebi yönetimi
  (`/admin/support/tickets`) yapılmadı (m-moderator).
- m-hardening'in açık bıraktığı: ajanda satırları ve kayıtlı tür
  küçük resimlerinde görsel hatasında yeniden isteme yok; bellek içi
  görsel önbelleği çıkışta temizlenmiyor.
- Bekleyen (held) bir gönderinin metni moderatöre API'nin verdiği gibi
  gösteriliyor; tohumdaki `coordinate_disclosure` gönderisinin metninde
  kullanıcının yazdığı koordinatlı bağlantı var. Moderatörün karar
  verebilmesi için gerekli (docs/api.md 16.2), tasarım gereği.

**Kapılar**
- `flutter analyze`: 0 sorun. `flutter test --concurrency=3`: 631 geçti,
  23 atlandı (ortam değişkeni verilmeyen gerçek sunucu testleri), 0
  başarısız. `dart run tool/check_forbidden.dart`: bulgu yok. `merge_arb` +
  `gen-l10n` yeniden çalışınca fark yok (14 parça, 1054 ileti).
- Özel kopyada (tar ile, xvfb, Linux): `integration_test/app_flow_test.dart`
  (sahte mod) 1/1; `integration_test/real_backend_test.dart`
  (127.0.0.1:8000, şifre yalnız `--dart-define` ile) 10/10.
  `test/real_backend/moderation_test.dart` gerçek sunucuda 4/4.
- Tohum denetimi (salt okuma SQL): silinmemiş gönderi, yorum, gözlem ve
  mesaj sayıları, kullanıcı başına okunmamış bildirimler ve şikâyet
  durumları çalıştırmalardan önce ve sonra aynı. Yalnız silinmiş satırlar
  arttı (yeni hesap testinin sildiği hesap, testin sildiği gönderi, yorum,
  gözlem ve mesajlar; önceki turlarda da böyleydi).
- Ekran görüntüleri ekip karalama klasöründe `mob/screens/` altında
  yenilendi (31 dosya; yeni: `30_moderation_queue`, `31_moderation_detail`).

**APK'lar** (ekip karalama klasöründe `mob/apk/`, eskileri silinip özel
kopyadan README'deki komutlarla yeniden derlendi)
- `circuif-demo-sahte.apk` (debug, `--dart-define-from-file=config/fake.json`)
  ve `circuif-demo-gercek.apk` (debug,
  `--dart-define=CIRCUIF_API_BASE_URL=http://10.0.2.2:8000`): ikisi de
  188.266.176 bayt (~188 MB); üç ABI (arm64-v8a, armeabi-v7a, x86_64),
  `libh3.so` ve `shaders/caustics.frag` içeride.
- `circuif-demo-sahte-arm64-release.apk` 26.888.315 bayt (~27 MB) ve
  `circuif-demo-sahte-x86_64-release.apk` 28.346.486 bayt (~28 MB):
  `flutter build apk --release --split-per-abi
  --dart-define-from-file=config/fake.json`; Flutter'ın hata ayıklama
  anahtarıyla imzalı (`CN=Android Debug`), `zipalign -c -P 16` dördünde de
  geçti.
- aapt: dördünde paket `org.circuif.circuif`, minSdk 26, targetSdk 36;
  izinler INTERNET, CAMERA, ACCESS_COARSE_LOCATION, ACCESS_FINE_LOCATION,
  ACCESS_MEDIA_LOCATION, ACCESS_NETWORK_STATE (ve AndroidX'in
  `DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION`'ı); `allowBackup=false`,
  `fullBackupContent=false`, `dataExtractionRules` var; release'te
  `networkSecurityConfig` yok. Dışa açık bileşenler: `MainActivity`
  (LAUNCHER) ve AndroidX'in `ProfileInstallReceiver`'ı (yalnız sistemin
  `android.permission.DUMP` iznine sahip çağıranlara açık).
- Debug APK'lardaki `kernel_blob.bin` ve release `libapp.so` içinde bu
  turun kodu (`moderationReport.target.deleted`, `FakeReportStore`,
  `rememberFresh`, `_storeQueue`) bulunuyor.
