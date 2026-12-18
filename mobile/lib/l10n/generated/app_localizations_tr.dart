// ignore: unused_import
import 'package:intl/intl.dart' as intl;

import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Turkish (`tr`).
class AppLocalizationsTr extends AppLocalizations {
  AppLocalizationsTr([String locale = 'tr']) : super(locale);

  @override
  String get accountAbout => 'Hakkında';

  @override
  String get accountAboutText =>
      'Doğa gözlemlerini paylaşma ve doğrulama uygulaması.';

  @override
  String get accountAppPrivacyText =>
      'Circuif konumunu yalnızca bir gözlem gönderdiğinde kullanır. Fotoğrafın konumu (fotoğraftaki konum bilgisi, cihazının konumu ya da haritadan seçtiğin nokta) yalnızca gözlemle birlikte sunucuya gönderilir.\n\nDiğer kullanıcılar bu konumu senin seçtiğin ayara göre görür: tam konum, yaklaşık bir alan ya da hiç. Hassas ve endemik türlerin konumu her zaman yalnızca yaklaşık bir alan olarak gösterilir.\n\nHarita ekranında yalnızca baktığın harita alanı sunucuya gönderilir. Uygulama konum geçmişi tutmaz, konumunu kayıtlara yazmaz ve adres araması yapmaz.';

  @override
  String get accountAppPrivacyTitle => 'Konum ve gizlilik';

  @override
  String get accountAppSettingsSubtitle => 'Tema, lisanslar ve hakkında';

  @override
  String get accountAppSettingsTitle => 'Uygulama ayarları';

  @override
  String get accountAvatarChange => 'Fotoğrafı değiştir';

  @override
  String get accountAvatarRemove => 'Fotoğrafı kaldır';

  @override
  String get accountAvatarRemoveConfirm => 'Profil fotoğrafın kaldırılsın mı?';

  @override
  String get accountAvatarRemoved => 'Profil fotoğrafın kaldırıldı.';

  @override
  String get accountAvatarUpdated => 'Profil fotoğrafın güncellendi.';

  @override
  String get accountBioLabel => 'Hakkımda';

  @override
  String get accountChangePasswordTitle => 'Şifreyi değiştir';

  @override
  String get accountCloseTitle => 'Hesabı dondur veya sil';

  @override
  String get accountCurrentPasswordLabel => 'Mevcut şifre';

  @override
  String get accountDeleteAcknowledge =>
      'Hesabımın ve verilerimin kalıcı olarak silineceğini anlıyorum.';

  @override
  String get accountDeleteBody =>
      'Hesabın ve kişisel verilerin hemen ve kalıcı olarak silinir. Bu işlem geri alınamaz.';

  @override
  String get accountDeleteButton => 'Hesabı sil';

  @override
  String get accountDeleteConfirmTitle => 'Hesabı silmek için şifreni gir';

  @override
  String get accountDeleteTitle => 'Hesabı kalıcı olarak sil';

  @override
  String get accountDisplayNameLabel => 'Görünen ad';

  @override
  String get accountDisplayNameOptionalLabel => 'Görünen ad (isteğe bağlı)';

  @override
  String get accountDisplayNameTooLong =>
      'Görünen ad en fazla 80 karakter olabilir.';

  @override
  String get accountEditProfileTitle => 'Profili düzenle';

  @override
  String get accountEmailInvalid => 'Geçerli bir e-posta adresi gir.';

  @override
  String get accountFakeLatency => 'Gecikme';

  @override
  String accountFakeLatencyValue(int ms) {
    return '$ms ms';
  }

  @override
  String get accountFakeOffline => 'Çevrimdışı simülasyonu';

  @override
  String get accountFakePanelHint => 'Bu bölüm yalnızca sahte modda görünür.';

  @override
  String get accountFakePanelTitle => 'Sahte sunucu';

  @override
  String get accountFakeReset => 'Örnek verileri sıfırla';

  @override
  String get accountFakeResetConfirm =>
      'Tüm örnek veriler baştan oluşturulacak ve oturumun kapatılacak.';

  @override
  String get accountFreezeBody =>
      'Hesabın dondurulduğunda profilin ve içeriklerin başkalarına görünmez. İstediğin zaman e-posta adresin ve şifrenle giriş yapıp hesabını yeniden etkinleştirebilirsin.';

  @override
  String get accountFreezeConfirmTitle => 'Hesabı dondurmak için şifreni gir';

  @override
  String get accountFreezeTitle => 'Hesabı dondur';

  @override
  String get accountFrozenMessage =>
      'Bu hesabı daha önce dondurdun. Yeniden etkinleştirirsen profilin ve içeriklerin tekrar görünür olur.';

  @override
  String get accountFrozenReactivate => 'Hesabı yeniden etkinleştir';

  @override
  String get accountFrozenTitle => 'Hesabın dondurulmuş';

  @override
  String get accountJournalHelp =>
      'Kapalıyken günlüğünü yalnızca sen görürsün.';

  @override
  String get accountJournalTitle => 'Doğa günlüğüm herkese açık';

  @override
  String get accountLeaderboardsHelp =>
      'Kapalıyken adın yarışma ve sıralama listelerinde gösterilmez.';

  @override
  String get accountLeaderboardsTitle => 'Sıralamalarda görün';

  @override
  String get accountLicenses => 'Lisanslar';

  @override
  String get accountLocationApply => 'Mevcut gözlemlerime de uygula';

  @override
  String accountLocationApplyConfirm(String precision) {
    return 'Seçili konum ayarı ($precision) şimdiye kadarki tüm gözlemlerine uygulanacak.';
  }

  @override
  String get accountLocationApplyScheduled =>
      'Konum ayarı mevcut gözlemlerine uygulanıyor. Bu birkaç dakika sürebilir.';

  @override
  String get accountLocationLabelHelp =>
      'Kendi yazdığın bir yer adı, örneğin bir şehir. Telefonunun konumundan alınmaz.';

  @override
  String get accountLocationLabelLabel => 'Konum etiketi';

  @override
  String get accountLocationPrecisionHelp =>
      'Yeni gözlemlerinin konumu diğer kullanıcılara böyle gösterilir. Hassas ve endemik türlerin konumu her zaman yaklaşık gösterilir.';

  @override
  String get accountLocationPrecisionTitle => 'Yeni gözlemlerde konum';

  @override
  String get accountLoginBanned =>
      'Bu hesap kullanıma kapatılmış. Kapatılan hesaplarla giriş yapılamaz.';

  @override
  String get accountLoginSubtitle =>
      'Doğada gördüklerini paylaş, birlikte doğrulayalım.';

  @override
  String get accountLoginToRegister => 'Hesabın yok mu? Kayıt ol';

  @override
  String get accountMessagesFromEveryone => 'Herkes';

  @override
  String get accountMessagesFromFollowers => 'Takipçilerim';

  @override
  String get accountMessagesFromNobody => 'Hiç kimse';

  @override
  String get accountMessagesFromTitle => 'Bana kimler mesaj gönderebilir';

  @override
  String get accountMotionHint =>
      'Açıkken arka plandaki ışık durur, sayfalar kısa bir geçişle açılır ve göstergeler anında değişir. Sistem, cihazın \"Animasyonları kaldır\" ayarını izler. Kapalı yalnızca uygulamanın kendi azaltmasını kapatır; cihaz ayarı açıksa hareket yine azalır.';

  @override
  String get accountMotionOff => 'Kapalı';

  @override
  String get accountMotionOn => 'Açık';

  @override
  String get accountMotionSystem => 'Sistem';

  @override
  String get accountMotionTitle => 'Hareketi azalt';

  @override
  String get accountNewPasswordConfirmLabel => 'Yeni şifre (tekrar)';

  @override
  String get accountNewPasswordLabel => 'Yeni şifre';

  @override
  String get accountNotifAnnouncement => 'Duyurular';

  @override
  String get accountNotifBadgeAwarded => 'Rozet kazandığımda';

  @override
  String get accountNotifCommentReplied => 'Yorumuma yanıt verildiğinde';

  @override
  String get accountNotifContestResult => 'Yarışma sonuçları';

  @override
  String get accountNotifFollowAccepted => 'Takip isteğim kabul edildiğinde';

  @override
  String get accountNotifFollowRequest => 'Takip isteği';

  @override
  String get accountNotifMessageReceived => 'Yeni mesaj';

  @override
  String get accountNotifNewFollower => 'Yeni takipçi';

  @override
  String get accountNotifObservationInReview =>
      'Gözlemim uzman incelemesine gittiğinde';

  @override
  String get accountNotifObservationRejected => 'Gözlemim reddedildiğinde';

  @override
  String get accountNotifObservationVerified => 'Gözlemim doğrulandığında';

  @override
  String get accountNotifOther => 'Diğer bildirimler';

  @override
  String get accountNotifPostCommented => 'Gönderime yorum yapıldığında';

  @override
  String get accountNotifPostLiked => 'Gönderim beğenildiğinde';

  @override
  String get accountNotifSupportTicketAnswered =>
      'Destek talebim yanıtlandığında';

  @override
  String get accountNotificationsIntro =>
      'Uygulama içinde hangi bildirimleri görmek istediğini seç.';

  @override
  String get accountNotificationsSubtitle =>
      'Hangi bildirimleri göreceğini seç';

  @override
  String get accountNotificationsTitle => 'Bildirimler';

  @override
  String get accountPasswordChangeInfo =>
      'Şifreni değiştirdiğinde diğer cihazlardaki oturumların kapanır.';

  @override
  String get accountPasswordChanged =>
      'Şifren değiştirildi. Diğer cihazlardaki oturumların kapatıldı.';

  @override
  String get accountPasswordConfirmLabel => 'Şifre (tekrar)';

  @override
  String get accountPasswordHint =>
      'En az 10 karakter; yaygın, tekrarlı veya ardışık şifreler kabul edilmez.';

  @override
  String get accountPasswordLength => 'Şifre 10-256 karakter olmalı.';

  @override
  String get accountPasswordMismatch => 'Şifreler aynı değil.';

  @override
  String get accountPasswordRequired => 'Şifreni gir.';

  @override
  String get accountPrivacySubtitle => 'Profil, mesajlar ve konum';

  @override
  String get accountPrivacyTitle => 'Gizlilik';

  @override
  String get accountProfileSaved => 'Profilin güncellendi.';

  @override
  String get accountProfileVisibilityFollowers => 'Yalnızca takipçilerim';

  @override
  String get accountProfileVisibilityPrivate => 'Gizli profil';

  @override
  String get accountProfileVisibilityPrivateHelp =>
      'Gizli profilde yeni takipler senin onayına düşer.';

  @override
  String get accountProfileVisibilityPublic => 'Herkes';

  @override
  String get accountProfileVisibilityTitle => 'Profilimi kimler görebilir';

  @override
  String get accountReactivated =>
      'Hesabın yeniden etkinleştirildi. Tekrar hoş geldin!';

  @override
  String get accountRegisterSubtitle => 'Circuif topluluğuna katıl.';

  @override
  String get accountRegisterToLogin => 'Zaten hesabın var mı? Giriş yap';

  @override
  String accountSaveFailed(String message) {
    return 'Değişiklik kaydedilemedi. $message';
  }

  @override
  String get accountSettingsSectionAccount => 'Hesap';

  @override
  String get accountSettingsSectionPreferences => 'Tercihler';

  @override
  String get accountSettingsSectionSession => 'Oturum';

  @override
  String get accountSettingsTitle => 'Ayarlar';

  @override
  String get accountSignOutConfirm => 'Bu cihazdaki oturumun kapatılacak.';

  @override
  String get accountSignOutEverywhere => 'Tüm cihazlardan çıkış yap';

  @override
  String get accountSignOutEverywhereConfirm =>
      'Bu hesapla açık olan tüm oturumlar kapatılacak. Bu cihazda da yeniden giriş yapman gerekecek.';

  @override
  String accountSignedInAs(String name) {
    return '$name olarak giriş yaptın';
  }

  @override
  String get accountThemeDark => 'Koyu';

  @override
  String get accountThemeLight => 'Açık';

  @override
  String get accountThemeSystem => 'Sistem';

  @override
  String get accountThemeTitle => 'Tema';

  @override
  String get accountUsernameHelp =>
      '3-30 karakter: harf, rakam, nokta ve alt çizgi.';

  @override
  String get accountUsernameInvalid =>
      'Kullanıcı adı 3-30 karakter olmalı; yalnızca harf, rakam, nokta ve alt çizgi kullanılabilir.';

  @override
  String get accountUsernameLabel => 'Kullanıcı adı';

  @override
  String get captureApproximateLocation => 'Yaklaşık konum';

  @override
  String get captureCameraFallback =>
      'Kamera kullanılamıyor. Galeriden bir fotoğraf seçebilirsin.';

  @override
  String get captureCameraOpening => 'Kamera açılıyor…';

  @override
  String get captureCategoryLabel => 'Kategori';

  @override
  String get captureChangeLocation => 'Konumu haritadan değiştir';

  @override
  String get captureChangeVisibility => 'Görünürlüğü değiştir';

  @override
  String captureConfidence(int percent) {
    return 'Güven: %$percent';
  }

  @override
  String get captureCreatedAt => 'Gönderilme zamanı';

  @override
  String get captureDeleteConfirm =>
      'Bu gözlemi silmek istiyor musun? Bu işlem geri alınamaz.';

  @override
  String get captureDeleted => 'Gözlem silindi.';

  @override
  String get captureDetailNotFound =>
      'Bu gözlem bulunamadı ya da görüntüleme iznin yok.';

  @override
  String get captureDetailTitle => 'Gözlem';

  @override
  String get captureDiscard => 'Vazgeç';

  @override
  String get captureDiscardConfirm => 'Bu gözlem taslağı silinsin mi?';

  @override
  String get captureDone => 'Gözlemin alındı, doğrulanıyor.';

  @override
  String get captureExtrasTitle => 'Ek bilgiler';

  @override
  String get captureGallery => 'Galeriden seç';

  @override
  String get captureIntro =>
      'Doğada gördüğün bir canlıyı, kayacı ya da yer şeklini fotoğrafla.';

  @override
  String get captureInvalidSpecies => 'Seçilen kategori veya tür geçersiz.';

  @override
  String get captureLocating => 'Konum alınıyor…';

  @override
  String get captureLocationDenied =>
      'Konum izni verilmedi. Konumu haritadan seçebilirsin.';

  @override
  String captureLocationDevice(int meters) {
    return 'Konum alındı (±$meters m)';
  }

  @override
  String get captureLocationDeviceNoAccuracy => 'Konum alındı';

  @override
  String get captureLocationExif => 'Fotoğraftaki konum kullanılacak';

  @override
  String get captureLocationManual => 'Haritadan seçtiğin konum kullanılacak';

  @override
  String get captureLocationMissing => 'Konum seçilmedi';

  @override
  String get captureLocationPickerConfirm => 'Bu konumu kullan';

  @override
  String get captureLocationPickerHelp =>
      'Haritayı kaydırarak işareti gözlem yerine getir.';

  @override
  String get captureLocationPickerTitle => 'Konumu seç';

  @override
  String get captureLocationPickerZoomHint => 'Konumu seçmek için yakınlaştır';

  @override
  String get captureLocationRationaleBody =>
      'Gözlemini doğrulamak ve doğru bölgede göstermek için fotoğrafı çektiğin yerin konumu gerekir. Konum yalnızca bu gözlemle gönderilir; başkalarına ne kadarının gösterileceğini sen seçersin. İzin vermezsen konumu haritadan elle seçebilirsin.';

  @override
  String get captureLocationRationaleContinue => 'Devam';

  @override
  String get captureLocationRationaleNotNow => 'Şimdi değil';

  @override
  String get captureLocationRationaleTitle => 'Neden konum?';

  @override
  String get captureLocationServiceOff =>
      'Konum servisi kapalı. Konumu haritadan seçebilirsin.';

  @override
  String get captureLocationTitle => 'Konum';

  @override
  String get captureLocationUnavailable =>
      'Konum alınamadı. Konumu haritadan seçebilirsin.';

  @override
  String get captureLocationVisibilityHelper =>
      'Nadir ve endemik türlerde konum her durumda genelleştirilir.';

  @override
  String get captureLocationVisibilityLabel => 'Konum hassasiyeti';

  @override
  String get captureMapAttribution => '© OpenStreetMap katkıcıları';

  @override
  String get captureMoreActions => 'Diğer işlemler';

  @override
  String get captureMyObsAll => 'Tümü';

  @override
  String get captureMyObsEmpty => 'Henüz gözlemin yok. İlk gözlemini ekle!';

  @override
  String get captureMyObsEmptyFilter => 'Bu durumda gözlem yok.';

  @override
  String get captureMyObsTitle => 'Gözlemlerim';

  @override
  String get captureMyObservations => 'Gözlemlerim';

  @override
  String get captureNotPublic => 'Herkese açık değil';

  @override
  String captureNoteCounter(int count) {
    return '$count/2000';
  }

  @override
  String get captureNoteLabel => 'Not';

  @override
  String get captureObservedAtCheck =>
      'Fotoğrafta çekim zamanı yok; zamanı kontrol et.';

  @override
  String get captureObservedAtFuture => 'Tarih gelecekte olamaz.';

  @override
  String get captureObservedAtLabel => 'Gözlem zamanı';

  @override
  String get capturePickLocation => 'Konum seç';

  @override
  String capturePreselectedSpecies(String name) {
    return 'Tür: $name';
  }

  @override
  String get captureReportObservation => 'Şikayet et';

  @override
  String captureRequestedLocation(String requested, String applied) {
    return 'İstediğin: $requested; uygulanan: $applied (hassas tür veya tür henüz belirlenmedi)';
  }

  @override
  String get captureReviewTitle => 'Gözlemi gözden geçir';

  @override
  String get captureShutter => 'Fotoğraf çek';

  @override
  String get captureSpeciesClear => 'Türü kaldır';

  @override
  String get captureSpeciesInfo => 'Tür bilgisi';

  @override
  String get captureSpeciesPickerAll => 'Tümü';

  @override
  String get captureSpeciesPickerEmpty => 'Sonuç bulunamadı.';

  @override
  String get captureSpeciesPickerSearchHint => 'Tür adı ara';

  @override
  String get captureSpeciesPickerTitle => 'Tür seç';

  @override
  String get captureSpeciesQuestion => 'Türü biliyor musun?';

  @override
  String get captureSpeciesUnknown => 'Tür belirlenmedi';

  @override
  String get captureStagePreparing => 'Hazırlanıyor';

  @override
  String get captureStageRequesting => 'Yükleme izni alınıyor';

  @override
  String get captureStageSaving => 'Gözlem kaydediliyor';

  @override
  String captureStageUploading(int percent) {
    return 'Fotoğraf yükleniyor %$percent';
  }

  @override
  String get captureStatusExpertReviewText =>
      'Otomatik doğrulama kesin karar veremedi; bir uzman inceleyecek. Sonuç bildirim olarak gelecek.';

  @override
  String get captureStatusPendingText => 'Gözlemin doğrulama sırasında.';

  @override
  String get captureStatusProcessingText =>
      'Fotoğrafın inceleniyor: kopya kontrolü, tür tanıma, bölge uyumu ve dış referans.';

  @override
  String captureStatusRejectedText(String reason) {
    return 'Gözlemin reddedildi: $reason.';
  }

  @override
  String get captureStatusSlow =>
      'Doğrulama beklenenden uzun sürüyor; sonuç bildirim olarak gelecek.';

  @override
  String get captureStatusVerifiedText => 'Doğrulandı! Keşif ajandana eklendi.';

  @override
  String get captureSubmit => 'Gönder';

  @override
  String captureSuggestedName(String name) {
    return '$name (önerin)';
  }

  @override
  String get captureTimelineSubmitted => 'Gönderildi';

  @override
  String get captureTitle => 'Gözlem ekle';

  @override
  String get captureUnsupportedPhoto =>
      'Bu fotoğraf yüklenemiyor (JPEG, PNG, WebP veya HEIC, en fazla 15 MB).';

  @override
  String get captureVerifiedAt => 'Doğrulanma zamanı';

  @override
  String get captureVisibilityLabel => 'Kimler görebilir?';

  @override
  String get captureVisibilityTitle => 'Görünürlük';

  @override
  String get captureVisibilityUpdated => 'Görünürlük güncellendi.';

  @override
  String get captureZoomIn => 'Yakınlaştır';

  @override
  String get captureZoomOut => 'Uzaklaştır';

  @override
  String get commonAnonymousUser => 'Anonim kullanıcı';

  @override
  String get commonAppName => 'Circuif';

  @override
  String commonAvatarSemantics(String name) {
    return '$name profil fotoğrafı';
  }

  @override
  String get commonBack => 'Geri';

  @override
  String get commonCancel => 'İptal';

  @override
  String get commonCaptureSemantics => 'Gözlem ekle';

  @override
  String get commonCaptureTitle => 'Gözlem ekle';

  @override
  String commonCharactersLeft(int count) {
    return '$count karakter kaldı';
  }

  @override
  String get commonClose => 'Kapat';

  @override
  String get commonConfigErrorMessage =>
      'Sunucu adresi geçerli değil. Uygulamayı doğru sunucu adresiyle yeniden derle.';

  @override
  String get commonConfigErrorTitle => 'Uygulama yapılandırması hatalı';

  @override
  String get commonConfirmTitle => 'Emin misin?';

  @override
  String get commonContinue => 'Devam et';

  @override
  String get commonDelete => 'Sil';

  @override
  String get commonDismiss => 'Kapat';

  @override
  String get commonEdit => 'Düzenle';

  @override
  String get commonEmailLabel => 'E-posta';

  @override
  String get commonEmptyMessage => 'İçerik eklendiğinde burada görünecek.';

  @override
  String get commonEmptyTitle => 'Burada henüz bir şey yok';

  @override
  String get commonEndOfList => 'Hepsi bu kadar';

  @override
  String get commonEndemic => 'Endemik';

  @override
  String get commonErrorLoadMore => 'Devamı yüklenemedi.';

  @override
  String get commonErrorTitle => 'Bir sorun oluştu';

  @override
  String get commonFeedTitle => 'Akış';

  @override
  String get commonGoHome => 'Ana sayfaya dön';

  @override
  String get commonHidePassword => 'Şifreyi gizle';

  @override
  String get commonLoading => 'Yükleniyor…';

  @override
  String get commonLoadingMore => 'Daha fazlası yükleniyor…';

  @override
  String get commonLoginTitle => 'Giriş yap';

  @override
  String get commonMapTitle => 'Harita';

  @override
  String get commonMessagesTitle => 'Mesajlar';

  @override
  String get commonNavNotifications => 'Bildirimler';

  @override
  String get commonNavSpecies => 'Tür ansiklopedisi';

  @override
  String get commonNo => 'Hayır';

  @override
  String get commonNotFoundTitle => 'Sayfa bulunamadı';

  @override
  String get commonOfflineBanner =>
      'Çevrimdışısın. Gösterilen bilgiler güncel olmayabilir.';

  @override
  String get commonOk => 'Tamam';

  @override
  String get commonPasswordLabel => 'Şifre';

  @override
  String get commonPhotoProcessing => 'Fotoğraf hazırlanıyor';

  @override
  String get commonPhotoUnavailable => 'Fotoğraf yüklenemedi';

  @override
  String get commonProfileTitle => 'Profil';

  @override
  String get commonProtected => 'Koruma altında';

  @override
  String get commonPullToRefresh => 'Yenilemek için aşağı çek';

  @override
  String get commonRegisterTitle => 'Kayıt ol';

  @override
  String get commonRetry => 'Tekrar dene';

  @override
  String get commonSave => 'Kaydet';

  @override
  String get commonSend => 'Gönder';

  @override
  String get commonShowMore => 'Daha fazla göster';

  @override
  String get commonShowPassword => 'Şifreyi göster';

  @override
  String get commonSignInFailed =>
      'Giriş yapılamadı. Bilgilerini kontrol edip tekrar dene.';

  @override
  String get commonSignOut => 'Çıkış yap';

  @override
  String get commonSplashRestoring => 'Oturumun açılıyor…';

  @override
  String get commonTabCapture => 'Ekle';

  @override
  String get commonTabFeed => 'Akış';

  @override
  String get commonTabMap => 'Harita';

  @override
  String get commonTabMessages => 'Mesajlar';

  @override
  String get commonTabProfile => 'Profil';

  @override
  String commonTimeDaysAgo(int days) {
    return '$days gün önce';
  }

  @override
  String commonTimeHoursAgo(int hours) {
    return '$hours sa önce';
  }

  @override
  String get commonTimeJustNow => 'az önce';

  @override
  String commonTimeMinutesAgo(int minutes) {
    return '$minutes dk önce';
  }

  @override
  String commonUnreadBadgeSemantics(int count) {
    return '$count okunmamış';
  }

  @override
  String get commonYes => 'Evet';

  @override
  String get coreAccountClosed => 'Hesabın bu cihazda kapatıldı.';

  @override
  String get coreConfigInsecureBaseUrl =>
      'Yayın sürümünde yalnızca https sunucu adresi kullanılabilir.';

  @override
  String get coreConfigMalformedBaseUrl =>
      'Sunucu adresi geçersiz. Adres yalnızca şema, alan adı ve bağlantı noktasından oluşmalı.';

  @override
  String get coreConfigMissingBaseUrl =>
      'Sunucu adresi ayarlanmamış. Uygulamayı CIRCUIF_API_BASE_URL ile yeniden derle.';

  @override
  String get coreDeletedUser => 'Kullanıcı';

  @override
  String get coreErrorAccountBanned =>
      'Hesabın topluluk kurallarını ihlal ettiği için kapatıldı.';

  @override
  String get coreErrorAccountFrozen =>
      'Hesabın dondurulmuş. Yeniden etkinleştirerek giriş yapabilirsin.';

  @override
  String get coreErrorCameraPermission =>
      'Kamera izni verilmedi. Ayarlardan izin verebilirsin.';

  @override
  String get coreErrorCameraUnavailable => 'Kamera açılamadı.';

  @override
  String get coreErrorCancelled => 'İşlem iptal edildi.';

  @override
  String get coreErrorContentRejected =>
      'Bu içerik topluluk kurallarına uymuyor.';

  @override
  String get coreErrorEmailTaken =>
      'Bu e-posta adresiyle zaten bir hesap var. Giriş yapmayı dene.';

  @override
  String get coreErrorForbidden => 'Bu işlem için yetkin yok.';

  @override
  String get coreErrorGeneric => 'İşlem tamamlanamadı.';

  @override
  String get coreErrorInvalidCredentials => 'E-posta veya şifre hatalı.';

  @override
  String get coreErrorInvalidEmail => 'Geçerli bir e-posta adresi gir.';

  @override
  String get coreErrorInvalidInput => 'Gönderilen bilgiler geçersiz.';

  @override
  String get coreErrorInvalidObservedAt => 'Gözlem zamanı geçersiz.';

  @override
  String get coreErrorInvalidPassword => 'Şifre yanlış.';

  @override
  String get coreErrorInvalidSearchQuery =>
      'Aramak için en az 2 harf veya rakam yaz.';

  @override
  String get coreErrorMediaAlreadyUsed =>
      'Bu fotoğraf zaten kullanıldı; yeniden yükleniyor.';

  @override
  String get coreErrorNetwork =>
      'Bağlantı kurulamadı. İnternet bağlantını kontrol edip tekrar dene.';

  @override
  String get coreErrorNotFound => 'Aradığın içerik bulunamadı.';

  @override
  String get coreErrorObservationNotFound =>
      'Gözlem bulunamadı veya artık görünmüyor.';

  @override
  String coreErrorRateLimited(int seconds) {
    return 'Çok fazla istek gönderildi. $seconds saniye sonra tekrar dene.';
  }

  @override
  String coreErrorRateLimitedHours(int hours) {
    return 'Çok fazla istek gönderildi. $hours saat sonra tekrar dene.';
  }

  @override
  String coreErrorRateLimitedMinutes(int minutes) {
    return 'Çok fazla istek gönderildi. $minutes dakika sonra tekrar dene.';
  }

  @override
  String get coreErrorServer =>
      'Beklenmeyen bir sorun oluştu. Lütfen biraz sonra tekrar dene.';

  @override
  String get coreErrorSpeciesNotFound => 'Tür bulunamadı.';

  @override
  String get coreErrorStaleList => 'Liste değişti; baştan yükleniyor.';

  @override
  String get coreErrorTimeout => 'Sunucu yanıt vermedi. Lütfen tekrar dene.';

  @override
  String get coreErrorUnknownSpecies => 'Seçilen tür artık kullanılamıyor.';

  @override
  String get coreErrorUnsupportedImage => 'Bu fotoğraf biçimi desteklenmiyor.';

  @override
  String get coreErrorUploadFailed =>
      'Fotoğraf yüklenemedi. Lütfen tekrar dene.';

  @override
  String get coreErrorUploadTooLarge => 'Fotoğraf çok büyük.';

  @override
  String get coreErrorUserNotFound => 'Kullanıcı bulunamadı.';

  @override
  String get coreErrorUsernameTaken => 'Bu kullanıcı adı alınmış.';

  @override
  String get coreErrorWeakPassword => 'Şifre yeterince güçlü değil.';

  @override
  String get coreLocationExact => 'Tam konum';

  @override
  String get coreLocationGeneralized => 'Yaklaşık konum';

  @override
  String get coreLocationHidden => 'Konum gizli';

  @override
  String get coreLocationHide => 'Konumu gizle';

  @override
  String get coreLocationSourceDevice => 'Cihaz konumundan';

  @override
  String get coreLocationSourceExif => 'Fotoğraftan';

  @override
  String get coreLocationSourceManual => 'Haritadan seçildi';

  @override
  String get coreRejectionDuplicate => 'Kopya fotoğraf';

  @override
  String get coreRejectionInappropriate => 'Uygunsuz içerik';

  @override
  String get coreRejectionLowQuality => 'Düşük fotoğraf kalitesi';

  @override
  String get coreRejectionMisidentified => 'Yanlış tanımlama';

  @override
  String get coreRejectionNotNature => 'Doğa gözlemi değil';

  @override
  String get coreRejectionOther => 'Diğer';

  @override
  String get coreRejectionOutOfRange => 'Türün yayılış alanı dışında';

  @override
  String get coreRoleExpert => 'Uzman';

  @override
  String get coreRoleModerator => 'Moderatör';

  @override
  String get coreSessionEnded => 'Oturumun sona erdi. Lütfen tekrar giriş yap.';

  @override
  String get coreSessionEndedSecurity =>
      'Güvenlik nedeniyle oturumun kapatıldı. Lütfen tekrar giriş yap.';

  @override
  String get coreStatusExpertReview => 'Uzman incelemesinde';

  @override
  String get coreStatusPending => 'Sırada';

  @override
  String get coreStatusProcessing => 'İnceleniyor';

  @override
  String get coreStatusRejected => 'Reddedildi';

  @override
  String get coreStatusVerified => 'Doğrulandı';

  @override
  String get coreUnknownValue => 'Bilinmiyor';

  @override
  String get coreVerificationAutomatic => 'Otomatik doğrulama';

  @override
  String get coreVerificationCommunity => 'Topluluk onayı';

  @override
  String get coreVerificationExpert => 'Uzman onayı';

  @override
  String get coreVisibilityFollowers => 'Takipçiler';

  @override
  String get coreVisibilityPrivate => 'Yalnızca ben';

  @override
  String get coreVisibilityPublic => 'Herkese açık';

  @override
  String get coreWeakPasswordContainsEmail =>
      'Şifre e-posta adresinin bir bölümünü içeremez.';

  @override
  String get coreWeakPasswordRepetitive =>
      'Şifre aynı karakterin tekrarından oluşamaz.';

  @override
  String get coreWeakPasswordSequential =>
      'Şifre ardışık karakterlerden oluşamaz.';

  @override
  String get coreWeakPasswordTooCommon =>
      'Bu şifre çok yaygın; daha özgün bir şifre seç.';

  @override
  String get coreWeakPasswordTooLong => 'Şifre en fazla 256 karakter olabilir.';

  @override
  String get coreWeakPasswordTooShort => 'Şifre en az 10 karakter olmalı.';

  @override
  String get feedBookmark => 'Kaydet';

  @override
  String get feedBookmarked => 'Kaydedilenlere eklendi.';

  @override
  String get feedCancelReply => 'Yanıtı iptal et';

  @override
  String get feedCommentDeleted => 'Yorum silindi.';

  @override
  String get feedCommentHeld =>
      'Yorumun inceleniyor; onaylanınca herkes görebilecek.';

  @override
  String get feedCommentHint => 'Yorum yaz…';

  @override
  String get feedCommentsButton => 'Yorumlar';

  @override
  String get feedCommentsEmpty => 'Henüz yorum yok. İlk yorumu sen yaz.';

  @override
  String get feedCommentsTitle => 'Yorumlar';

  @override
  String get feedComposeAddPhoto => 'Fotoğraf ekle';

  @override
  String get feedComposeBodyLabel => 'Ne paylaşmak istersin?';

  @override
  String get feedComposeCaptionLabel => 'Açıklama (isteğe bağlı)';

  @override
  String get feedComposeInvalidPost =>
      'Gönderi geçersiz. Not için metin, fotoğraf gönderisi için 1-4 fotoğraf gerekir.';

  @override
  String get feedComposeNeedPhoto => 'En az bir fotoğraf ekle.';

  @override
  String get feedComposeNeedText => 'Bir metin yaz.';

  @override
  String get feedComposeNote => 'Not';

  @override
  String get feedComposePhoto => 'Fotoğraf';

  @override
  String get feedComposePhotoLimit => 'En fazla 4 fotoğraf ekleyebilirsin.';

  @override
  String get feedComposePublished => 'Gönderin paylaşıldı.';

  @override
  String get feedComposeRemovePhoto => 'Fotoğrafı kaldır';

  @override
  String get feedComposeSubmit => 'Paylaş';

  @override
  String get feedComposeTitle => 'Yeni gönderi';

  @override
  String get feedComposeTooltip => 'Gönderi paylaş';

  @override
  String feedComposeUploading(int done, int total) {
    return 'Fotoğraflar yükleniyor ($done/$total)';
  }

  @override
  String get feedComposeVisibility => 'Kimler görebilir?';

  @override
  String get feedDeleteCommentMessage => 'Bu yorum kalıcı olarak silinecek.';

  @override
  String get feedDeleteCommentTitle => 'Yorum silinsin mi?';

  @override
  String get feedDeletePostMessage =>
      'Gönderi ve yorumları kalıcı olarak silinecek.';

  @override
  String get feedDeletePostTitle => 'Gönderi silinsin mi?';

  @override
  String get feedEditNoChanges => 'Değiştirilecek bir şey yok.';

  @override
  String get feedEditSaved => 'Değişiklikler kaydedildi.';

  @override
  String get feedEditTitle => 'Gönderiyi düzenle';

  @override
  String get feedEdited => 'düzenlendi';

  @override
  String get feedEmptyExplore => 'Şimdilik paylaşılan bir gözlem yok.';

  @override
  String get feedEmptyExploreTitle => 'Keşfedilecek bir şey yok';

  @override
  String get feedEmptyHome =>
      'Henüz akışında bir şey yok. İlk gözlemini ekle ya da Keşfet sekmesine göz at.';

  @override
  String get feedEmptyHomeAction => 'Gözlem ekle';

  @override
  String get feedEmptyHomeTitle => 'Akışın henüz boş';

  @override
  String get feedHeldInfo =>
      'Gönderin inceleniyor; onaylanınca herkes görebilecek.';

  @override
  String get feedHeldLabel => 'İncelemede';

  @override
  String get feedHideReplies => 'Yanıtları gizle';

  @override
  String get feedInvalidParent => 'Bu yoruma yanıt verilemiyor.';

  @override
  String get feedLike => 'Beğen';

  @override
  String feedObservedOn(String date) {
    return 'Gözlem: $date';
  }

  @override
  String get feedOpenObservation => 'Gözlemi aç';

  @override
  String feedPhotoPosition(int index, int count) {
    return '$index/$count';
  }

  @override
  String get feedPostDeleted => 'Gönderi silindi.';

  @override
  String get feedPostGone => 'Bu içerik artık mevcut değil.';

  @override
  String get feedPostMenu => 'Gönderi seçenekleri';

  @override
  String get feedPostTitle => 'Gönderi';

  @override
  String get feedRateLimitEnded =>
      'Bekleme süresi doldu. Şimdi tekrar deneyebilirsin.';

  @override
  String get feedReadMore => 'Devamı';

  @override
  String get feedRefreshed => 'Akış yenilendi';

  @override
  String get feedRemovedLabel => 'Kaldırıldı';

  @override
  String get feedRemovedNoReason =>
      'Bu gönderi moderatörler tarafından kaldırıldı.';

  @override
  String feedRemovedReason(String reason) {
    return 'Bu gönderi kaldırıldı: $reason';
  }

  @override
  String get feedReply => 'Yanıtla';

  @override
  String get feedReplyHint => 'Yanıt yaz…';

  @override
  String feedReplyingTo(String name) {
    return '$name kişisine yanıt veriyorsun';
  }

  @override
  String get feedReportComment => 'Şikayet et';

  @override
  String get feedReportPost => 'Şikayet et';

  @override
  String get feedSavedAll => 'Tümü';

  @override
  String get feedSavedEmpty =>
      'Beğendiğin gönderileri ve türleri kaydet, burada bulursun.';

  @override
  String get feedSavedEmptyTitle => 'Kaydedilen bir şey yok';

  @override
  String get feedSavedPosts => 'Gönderiler';

  @override
  String get feedSavedRemove => 'Kaldır';

  @override
  String get feedSavedRemoved => 'Kaydedilenlerden çıkarıldı.';

  @override
  String get feedSavedSpecies => 'Türler';

  @override
  String get feedSavedTitle => 'Kaydedilenler';

  @override
  String get feedSavedTooltip => 'Kaydedilenler';

  @override
  String get feedSavedUnavailable => 'Bu içerik artık görüntülenemiyor.';

  @override
  String feedShowReplies(int count) {
    return 'Yanıtları göster ($count)';
  }

  @override
  String get feedTabExplore => 'Keşfet';

  @override
  String get feedTabHome => 'Senin için';

  @override
  String get feedUnbookmark => 'Kaydedilenlerden çıkar';

  @override
  String get feedUnlike => 'Beğeniyi geri al';

  @override
  String get hubAllCategories => 'Tüm kategoriler';

  @override
  String get hubAnnouncementKindContest => 'Yarışma';

  @override
  String get hubAnnouncementKindEvent => 'Etkinlik';

  @override
  String get hubAnnouncementKindMaintenance => 'Bakım';

  @override
  String get hubAnnouncementKindOther => 'Duyuru';

  @override
  String get hubAnnouncementKindSystem => 'Sistem';

  @override
  String get hubAnnouncementNotFound => 'Duyuru bulunamadı.';

  @override
  String get hubAnnouncementTitle => 'Duyuru';

  @override
  String get hubAnnouncementsEmpty => 'Henüz duyuru yok.';

  @override
  String get hubBadgeTierBronze => 'Bronz';

  @override
  String get hubBadgeTierGold => 'Altın';

  @override
  String get hubBadgeTierPlatinum => 'Platin';

  @override
  String get hubBadgeTierSilver => 'Gümüş';

  @override
  String get hubBadgeTierSpecial => 'Özel';

  @override
  String hubCategoriesLabel(String names) {
    return 'Kategoriler: $names';
  }

  @override
  String get hubContestClosed => 'Bu yarışmaya artık katılım yapılamıyor.';

  @override
  String get hubContestNotFound => 'Yarışma bulunamadı.';

  @override
  String get hubContestStatusActive => 'Devam ediyor';

  @override
  String get hubContestStatusArchived => 'Arşivde';

  @override
  String get hubContestStatusFinished => 'Sona erdi';

  @override
  String get hubContestStatusOther => 'Taslak';

  @override
  String get hubContestStatusScheduled => 'Yakında';

  @override
  String get hubContestTitle => 'Yarışma';

  @override
  String get hubContestsActive => 'Aktif';

  @override
  String get hubContestsEmptyActive => 'Şu anda aktif yarışma yok.';

  @override
  String get hubContestsEmptyPast => 'Geçmiş yarışma yok.';

  @override
  String get hubContestsEmptyUpcoming => 'Yakında başlayacak yarışma yok.';

  @override
  String get hubContestsPast => 'Geçmiş';

  @override
  String get hubContestsUpcoming => 'Yakında';

  @override
  String hubCountdownDays(int days, String time) {
    return '$days gün $time';
  }

  @override
  String get hubCountdownEnds => 'Bitmesine';

  @override
  String get hubCountdownStarts => 'Başlamasına';

  @override
  String hubDateRange(String start, String end) {
    return '$start - $end';
  }

  @override
  String hubDaysLeft(int count) {
    return '$count gün kaldı';
  }

  @override
  String hubEndedOn(String date) {
    return 'Bitiş: $date';
  }

  @override
  String get hubEndemicOnly => 'Yalnızca endemik türler';

  @override
  String get hubEndsSoon => 'Bitmek üzere';

  @override
  String get hubEntriesEmpty =>
      'Henüz sayılan gözlemin yok. Yarışma süresince doğrulanan herkese açık gözlemlerin buraya eklenir.';

  @override
  String get hubEntriesTitle => 'Yarışmadaki gözlemlerim';

  @override
  String hubEntryCount(int count) {
    return '$count gözlem';
  }

  @override
  String get hubEntryCounted => 'Sayıldı';

  @override
  String get hubEntryDisqualified => 'Sayılmadı';

  @override
  String get hubEntryGone => 'Gözlem artık mevcut değil';

  @override
  String get hubEntryPending => 'Değerlendiriliyor';

  @override
  String hubEntryPoints(String points) {
    return '+$points puan';
  }

  @override
  String get hubEventKindBioblitz => 'BioBlitz';

  @override
  String get hubEventKindCeremony => 'Tören';

  @override
  String get hubEventKindFieldTrip => 'Arazi gezisi';

  @override
  String get hubEventKindOnline => 'Çevrim içi';

  @override
  String get hubEventKindOther => 'Diğer';

  @override
  String get hubEventKindWorkshop => 'Atölye';

  @override
  String get hubEventNotFound => 'Etkinlik bulunamadı.';

  @override
  String get hubEventStatusCancelled => 'İptal edildi';

  @override
  String get hubEventStatusCompleted => 'Tamamlandı';

  @override
  String get hubEventStatusOther => 'Taslak';

  @override
  String get hubEventStatusPublished => 'Yayında';

  @override
  String get hubEventTitle => 'Etkinlik';

  @override
  String get hubEventsEmptyPast => 'Geçmiş etkinlik yok.';

  @override
  String get hubEventsEmptyUpcoming => 'Yaklaşan etkinlik yok.';

  @override
  String get hubEventsPast => 'Geçmiş';

  @override
  String get hubEventsUpcoming => 'Yaklaşan';

  @override
  String get hubFinalized => 'Sonuçlar açıklandı';

  @override
  String get hubFinalizing => 'Sonuçlar hesaplanıyor';

  @override
  String get hubGalleryTitle => 'Arşiv galerisi';

  @override
  String get hubHiddenParticipant => 'Gizli katılımcı';

  @override
  String hubHoursLeft(int count) {
    return '$count saat kaldı';
  }

  @override
  String get hubJoin => 'Katıl';

  @override
  String get hubJoined =>
      'Katıldın! Yarışma süresince doğrulanan herkese açık gözlemlerin otomatik olarak sayılır.';

  @override
  String get hubLeaderboard => 'Liderlik tablosu';

  @override
  String get hubLeaderboardEmpty => 'Henüz sıralamada kimse yok.';

  @override
  String get hubLeaderboardFinal => 'Kesin sonuçlar';

  @override
  String get hubLeaderboardLive => 'Canlı';

  @override
  String get hubLinkFailed => 'Bağlantı açılamadı.';

  @override
  String get hubLinkedContest => 'Bağlı yarışma';

  @override
  String hubMaxEntries(int count) {
    return 'Kişi başı en fazla $count gözlem sayılır';
  }

  @override
  String hubMeSummary(String score, String rank, int count) {
    return 'Puanın $score · Sıran $rank · $count gözlem';
  }

  @override
  String get hubMyEntries => 'Gözlemlerim';

  @override
  String hubObservedOn(String date) {
    return 'Gözlem: $date';
  }

  @override
  String get hubOpenContest => 'Yarışmaya git';

  @override
  String get hubOpenEvent => 'Etkinliğe git';

  @override
  String hubParticipants(int count) {
    return '$count katılımcı';
  }

  @override
  String get hubPinned => 'Sabitlendi';

  @override
  String hubPoints(String score) {
    return '$score puan';
  }

  @override
  String get hubPrizeTitle => 'Ödül rozeti';

  @override
  String hubRegionLabel(String name) {
    return 'Bölge: $name';
  }

  @override
  String get hubRulesTitle => 'Katılım şartları';

  @override
  String get hubScoringEndemicCount => 'Endemik tür sayısı';

  @override
  String hubScoringLabel(String rule) {
    return 'Puanlama: $rule';
  }

  @override
  String get hubScoringOther => 'Puanlama';

  @override
  String get hubScoringRarityWeighted => 'Nadirlik ağırlıklı puan';

  @override
  String get hubScoringUniqueSpecies => 'Farklı tür sayısı';

  @override
  String get hubScoringVerifiedCount => 'Doğrulanmış gözlem sayısı';

  @override
  String hubStartsInDays(int count) {
    return '$count gün sonra başlıyor';
  }

  @override
  String hubStartsInHours(int count) {
    return '$count saat sonra başlıyor';
  }

  @override
  String get hubStartsSoon => 'Birazdan başlıyor';

  @override
  String get hubTabAnnouncements => 'Duyurular';

  @override
  String get hubTabContests => 'Yarışmalar';

  @override
  String get hubTabEvents => 'Etkinlikler';

  @override
  String get hubTitle => 'Etkinlikler';

  @override
  String get hubUnknownSpecies => 'Tür belirlenmedi';

  @override
  String hubValidUntil(String date) {
    return '$date tarihine kadar geçerli';
  }

  @override
  String get hubWinner => 'Kazandın!';

  @override
  String get hubWinnersTitle => 'Kazananlar';

  @override
  String hubYourRank(String rank) {
    return 'Senin sıran: $rank';
  }

  @override
  String get mapApproximateArea => 'Yaklaşık konum';

  @override
  String get mapAttributionDefault => '© OpenStreetMap katkıcıları';

  @override
  String mapCellTooltip(int count) {
    return 'Bu bölgede $count doğrulanmış gözlem';
  }

  @override
  String mapClusterSemantics(int count) {
    return '$count gözlemden oluşan küme';
  }

  @override
  String get mapEmpty => 'Bu alanda henüz doğrulanmış gözlem yok.';

  @override
  String get mapFilterAllCategories => 'Tümü';

  @override
  String get mapFilterAllMonths => 'Tüm aylar';

  @override
  String mapFilterMonthLabel(String month) {
    return 'Ay: $month';
  }

  @override
  String get mapFilterSpecies => 'Tür seç';

  @override
  String get mapFilterSpeciesClear => 'Tür filtresini kaldır';

  @override
  String get mapLayerHeatmap => 'Yoğunluk';

  @override
  String get mapLayerPoints => 'Gözlemler';

  @override
  String get mapLegendArea => 'Yarı saydam alan: yaklaşık konumlu gözlem';

  @override
  String get mapLegendButton => 'Harita açıklaması';

  @override
  String get mapLegendCells =>
      'Bölgeler, merkezleri çevresinde yaklaşık büyüklükte daireler olarak çizilir.';

  @override
  String get mapLegendCluster =>
      'Sayılı daire: gözlem kümesi, dokununca yakınlaşır';

  @override
  String get mapLegendHeatmap =>
      'Yoğunluk katmanı: bölgedeki doğrulanmış gözlem sayısı';

  @override
  String get mapLegendHigh => 'Çok';

  @override
  String get mapLegendLow => 'Az';

  @override
  String get mapLegendPoint =>
      'Fotoğraflı daire: tam konumu paylaşılmış gözlem';

  @override
  String get mapLegendSensitive =>
      'Endemik, korunan ve hassas türler hiçbir zaman nokta olarak gösterilmez; yalnızca yoğunluk katmanında yer alır.';

  @override
  String get mapLegendTitle => 'Harita açıklaması';

  @override
  String get mapListCells => 'En yoğun bölgeler';

  @override
  String get mapListClusters => 'Kümeler';

  @override
  String mapListCount(int count) {
    return '$count gözlem';
  }

  @override
  String mapListHeatmapSummary(int cells, int count) {
    return '$cells bölgede toplam $count gözlem';
  }

  @override
  String get mapListPoints => 'Gözlemler';

  @override
  String get mapListShow => 'Liste görünümü';

  @override
  String get mapMapShow => 'Harita görünümü';

  @override
  String get mapPointDetail => 'Detay';

  @override
  String mapPointObservedOn(String date) {
    return 'Gözlem: $date';
  }

  @override
  String mapPointSemantics(String species) {
    return '$species gözlemi';
  }

  @override
  String get mapSensitiveInfo =>
      'Bu tür hassas olduğu için yalnızca yoğunluk haritasında gösterilir.';

  @override
  String get mapZoomIn => 'Daha fazla yakınlaştır';

  @override
  String get messagesActionArchive => 'Arşivle';

  @override
  String get messagesActionClear => 'Sohbeti temizle';

  @override
  String get messagesActionMute => 'Sessize al';

  @override
  String get messagesActionOpenProfile => 'Profili görüntüle';

  @override
  String get messagesActionUnarchive => 'Arşivden çıkar';

  @override
  String get messagesActionUnmute => 'Sesi aç';

  @override
  String get messagesArchiveEmptyMessage =>
      'Arşivlediğin sohbetler burada görünür.';

  @override
  String get messagesArchiveEmptyTitle => 'Arşivde sohbet yok';

  @override
  String get messagesArchivedDone => 'Sohbet arşivlendi.';

  @override
  String get messagesAttach => 'Fotoğraf veya gözlem ekle';

  @override
  String get messagesAttachObservation => 'Gözlem paylaş';

  @override
  String get messagesAttachPhoto => 'Fotoğraf gönder';

  @override
  String get messagesAttachmentUnavailable =>
      'Bu içerik artık görüntülenemiyor.';

  @override
  String get messagesCannotMessageSelf => 'Kendine mesaj gönderemezsin.';

  @override
  String get messagesCannotSend => 'Bu kişiye mesaj gönderemezsin.';

  @override
  String get messagesClearConfirm =>
      'Bu sohbetteki mesajlar yalnızca senin için silinecek. Karşı taraf mesajları görmeye devam eder.';

  @override
  String get messagesClearedDone => 'Sohbet temizlendi.';

  @override
  String get messagesComposerHint => 'Mesaj yaz';

  @override
  String get messagesConversationGone => 'Bu sohbet artık mevcut değil.';

  @override
  String get messagesDeleteConfirm =>
      'Mesaj sohbetten kaldırılacak; yerinde “Bu mesaj silindi” yazacak.';

  @override
  String get messagesDeleteMessage => 'Mesajı sil';

  @override
  String get messagesDeletedBody => 'Bu mesaj silindi';

  @override
  String get messagesDiscard => 'Vazgeç';

  @override
  String get messagesInboxEmptyMessage =>
      'Bir profilden ya da Yeni mesaj düğmesiyle sohbet başlatabilirsin.';

  @override
  String get messagesInboxEmptyTitle => 'Henüz mesajın yok';

  @override
  String get messagesMoreActions => 'Sohbet seçenekleri';

  @override
  String get messagesMutedDone => 'Sohbet sessize alındı.';

  @override
  String get messagesMutedSemantics => 'Sessize alındı';

  @override
  String get messagesNewMessage => 'Yeni mesaj';

  @override
  String get messagesNewMessageTitle => 'Kime yazmak istiyorsun?';

  @override
  String get messagesNotAllowed => 'Bu kişi şu anda mesaj kabul etmiyor.';

  @override
  String get messagesNotSender => 'Yalnızca kendi mesajlarını silebilirsin.';

  @override
  String get messagesObservationCard => 'Paylaşılan gözlem';

  @override
  String messagesObservedOn(String date) {
    return 'Gözlem tarihi: $date';
  }

  @override
  String get messagesOpening => 'Sohbet açılıyor…';

  @override
  String get messagesPhotoSemantics => 'Mesajdaki fotoğraf';

  @override
  String get messagesPreviewDeleted => 'Bu mesaj silindi';

  @override
  String get messagesPreviewEmpty => 'Henüz mesaj yok';

  @override
  String get messagesPreviewObservation => 'Gözlem paylaşıldı';

  @override
  String get messagesPreviewPhoto => 'Fotoğraf';

  @override
  String messagesPreviewYou(String text) {
    return 'Sen: $text';
  }

  @override
  String get messagesReportMessage => 'Mesajı şikayet et';

  @override
  String get messagesSeen => 'Görüldü';

  @override
  String get messagesSendConflict =>
      'Bu mesaj gönderilemedi. Lütfen yeniden yaz.';

  @override
  String get messagesSendFailed => 'Gönderilemedi. Tekrar denemek için dokun.';

  @override
  String get messagesSending => 'Gönderiliyor…';

  @override
  String get messagesSent => 'Gönderildi';

  @override
  String get messagesShareEmpty =>
      'Paylaşılabilecek doğrulanmış bir gözlemin yok.';

  @override
  String get messagesShareTitle => 'Paylaşmak istediğin gözlemi seç';

  @override
  String get messagesStartChat => 'Sohbeti başlat';

  @override
  String get messagesTabArchive => 'Arşiv';

  @override
  String get messagesTabInbox => 'Gelen kutusu';

  @override
  String get messagesTooLong => 'Mesaj en fazla 4000 karakter olabilir.';

  @override
  String get messagesUnarchivedDone => 'Sohbet gelen kutusuna taşındı.';

  @override
  String get messagesUnknownSpecies => 'Tür belirlenmedi';

  @override
  String get messagesUnknownUser => 'Kullanıcı';

  @override
  String get messagesUnmutedDone => 'Sohbetin sesi açıldı.';

  @override
  String messagesUnreadCount(int count) {
    return '$count okunmamış mesaj';
  }

  @override
  String get messagesUserNotFound =>
      'Bu kullanıcı adıyla bir hesap bulunamadı.';

  @override
  String get messagesUsernameLabel => 'Kullanıcı adı';

  @override
  String get moderationActionBan => 'Kaldır ve hesabı yasakla';

  @override
  String get moderationActionBanned => 'İçerik kaldırıldı, hesap yasaklandı';

  @override
  String get moderationActionDismiss => 'Yok say';

  @override
  String get moderationActionDismissed => 'Yok sayıldı';

  @override
  String get moderationActionRemove => 'İçeriği kaldır';

  @override
  String get moderationActionRemoved => 'İçerik kaldırıldı';

  @override
  String get moderationCommentRemove => 'Yorumu kaldır';

  @override
  String get moderationCommentRestore => 'Yorumu yeniden yayımla';

  @override
  String moderationConfirmBan(String username) {
    return 'İçerik kaldırılacak ve @$username hesabı yasaklanacak; hesabın bütün oturumları hemen kapanır.';
  }

  @override
  String get moderationConfirmContentRemove =>
      'İçerik kaldırılacak; açık şikâyetleri işlem yapıldı olarak kapanır.';

  @override
  String get moderationConfirmContentRestore =>
      'İçerik yeniden yayımlanacak; açık şikâyetleri yok sayılır.';

  @override
  String get moderationConfirmDismiss =>
      'Bu içeriğin bütün açık şikâyetleri yok sayılacak. Beklemedeki içerik yayımlanır.';

  @override
  String get moderationConfirmRemove =>
      'İçerik kaldırılacak ve bütün açık şikâyetleri kapanacak.';

  @override
  String get moderationConfirmRemovePermanent =>
      'İçerik kaldırılacak ve bütün açık şikâyetleri kapanacak. Bu işlem geri alınamaz.';

  @override
  String moderationConfirmUserBan(String username) {
    return '@$username hesabı yasaklanacak; bütün oturumları hemen kapanır. Doğrudan yasakta gerekçe saklanmaz: gerekçeyi şikâyet kararının notuna yaz.';
  }

  @override
  String moderationConfirmUserUnban(String username) {
    return '@$username hesabının yasağı kaldırılacak.';
  }

  @override
  String get moderationContentHeld => 'Beklemede';

  @override
  String get moderationContentPublished => 'Yayında';

  @override
  String get moderationContentRemoved => 'Kaldırıldı';

  @override
  String moderationCreatedAt(String date) {
    return 'Şikâyet tarihi: $date';
  }

  @override
  String get moderationDecisionHint =>
      'Karar, bu içeriğin bütün açık şikâyetlerini birlikte kapatır.';

  @override
  String get moderationDeleted => 'Silinmiş';

  @override
  String get moderationDeletedByAuthor => 'Sahibi sildi';

  @override
  String get moderationDone => 'İşlem tamamlandı.';

  @override
  String get moderationEmptyHandled => 'Bu süzgece uyan karar yok.';

  @override
  String get moderationEmptyOpen => 'Bekleyen şikâyet yok.';

  @override
  String get moderationErrorAlreadyResolved =>
      'Bu şikâyet zaten karara bağlanmış.';

  @override
  String get moderationErrorNotBanned => 'Bu hesap yasaklı değil.';

  @override
  String get moderationErrorReportNotFound => 'Şikâyet bulunamadı.';

  @override
  String get moderationErrorSelf => 'Kendi içeriğin hakkında karar veremezsin.';

  @override
  String get moderationErrorStaff => 'Moderatör hesapları yasaklanamaz.';

  @override
  String get moderationErrorTargetGone => 'İçerik ya da hesap artık yok.';

  @override
  String get moderationFilterAll => 'Tümü';

  @override
  String get moderationFilterReason => 'Neden';

  @override
  String get moderationFilterSource => 'Kaynak';

  @override
  String get moderationFilterType => 'Hedef';

  @override
  String moderationHandledAt(String date) {
    return 'Karar tarihi: $date';
  }

  @override
  String moderationHandledBy(String username) {
    return 'Karar veren: @$username';
  }

  @override
  String get moderationLocationHidden => 'Konum gizli';

  @override
  String moderationLocationShown(String kind) {
    return 'Herkese açık konum: $kind';
  }

  @override
  String moderationMemberSince(String date) {
    return 'Üyelik: $date';
  }

  @override
  String get moderationMenuEntry => 'Moderatör paneli';

  @override
  String get moderationMessageCard => 'Gözlem kartı';

  @override
  String get moderationMessageImage => 'Fotoğraflı mesaj';

  @override
  String get moderationMessageOnly => 'Yalnız şikâyet edilen mesaj gösterilir.';

  @override
  String moderationMessageSender(String username) {
    return 'Gönderen: @$username';
  }

  @override
  String get moderationMessageText => 'Mesaj';

  @override
  String get moderationNoSpecies => 'Tür belirlenmemiş';

  @override
  String get moderationNoText => 'Metin yok';

  @override
  String get moderationNoteHelper => 'Notu yalnız moderatörler görür.';

  @override
  String get moderationNoteLabel => 'Gerekçe notu (isteğe bağlı)';

  @override
  String moderationObservedAt(String date) {
    return 'Gözlem tarihi: $date';
  }

  @override
  String moderationOpenCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Bu içerik için $count açık şikâyet',
      one: 'Bu içerik için 1 açık şikâyet',
    );
    return '$_temp0';
  }

  @override
  String moderationOwner(String username) {
    return 'İçerik sahibi: @$username';
  }

  @override
  String get moderationOwnerGone => 'İçerik sahibi: silinmiş hesap';

  @override
  String get moderationPostKindNote => 'Not gönderisi';

  @override
  String get moderationPostKindObservation => 'Gözlem gönderisi';

  @override
  String get moderationPostKindPhoto => 'Fotoğraf gönderisi';

  @override
  String get moderationPostRemove => 'Gönderiyi kaldır';

  @override
  String get moderationPostRestore => 'Gönderiyi yeniden yayımla';

  @override
  String moderationPriority(int value) {
    return 'Öncelik $value';
  }

  @override
  String get moderationPriorityUrgent => 'Acil';

  @override
  String get moderationReply => 'Yanıt';

  @override
  String get moderationReportTitle => 'Şikâyet ayrıntısı';

  @override
  String moderationReporter(String username) {
    return 'Şikâyet eden: @$username';
  }

  @override
  String get moderationReporterGone => 'Şikâyet eden: silinmiş hesap';

  @override
  String moderationResolutionNote(String note) {
    return 'Moderatör notu: $note';
  }

  @override
  String moderationResolved(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Karar kaydedildi, $count şikâyet kapandı.',
      one: 'Karar kaydedildi, 1 şikâyet kapandı.',
    );
    return '$_temp0';
  }

  @override
  String get moderationRoleUser => 'Kullanıcı';

  @override
  String get moderationRuleBlockedTerms => 'Yasaklı ifade';

  @override
  String get moderationRuleCoordinateDisclosure => 'Koordinat paylaşımı';

  @override
  String get moderationRuleImageLabels => 'Görsel denetimi';

  @override
  String get moderationRuleLinkLimit => 'Bağlantı sınırı';

  @override
  String get moderationRuleOther => 'Diğer kural';

  @override
  String get moderationRuleReservedNames => 'Ayrılmış ad';

  @override
  String get moderationRuleUnavailable => 'Denetim hizmetine ulaşılamadı';

  @override
  String get moderationSectionDecision => 'Karar';

  @override
  String get moderationSectionDirect => 'Doğrudan işlemler';

  @override
  String get moderationSectionTarget => 'Şikâyet edilen içerik';

  @override
  String get moderationSourceSystem => 'Otomatik denetim';

  @override
  String get moderationSourceUser => 'Kullanıcı şikâyeti';

  @override
  String get moderationStatusActioned => 'İşlem yapılanlar';

  @override
  String get moderationStatusDismissed => 'Yok sayılanlar';

  @override
  String get moderationStatusOpen => 'Bekleyenler';

  @override
  String moderationSystemRule(String rule) {
    return 'Otomatik denetim kuralı: $rule';
  }

  @override
  String get moderationTargetGone => 'Bu içerik artık yok.';

  @override
  String get moderationTitle => 'Moderatör paneli';

  @override
  String get moderationUserActive => 'Etkin';

  @override
  String get moderationUserBan => 'Hesabı yasakla';

  @override
  String get moderationUserBanned => 'Yasaklı';

  @override
  String get moderationUserDeleted => 'Silinmiş';

  @override
  String get moderationUserFrozen => 'Dondurulmuş';

  @override
  String get moderationUserUnban => 'Yasağı kaldır';

  @override
  String get nearbyDenied =>
      'Konum izni verilmedi. Yakınındaki içerikler için konum iznini açabilirsin.';

  @override
  String get nearbyDeniedForever =>
      'Konum izni kapalı. İzni uygulama ayarlarından açabilirsin.';

  @override
  String get nearbyDiscoverableEmpty => 'Bu bölge için öneri yok.';

  @override
  String nearbyDiscoverableHeader(String month) {
    return '$month için öneriler';
  }

  @override
  String get nearbyDiscoverableTab => 'Burada keşfedilebilir';

  @override
  String get nearbyFeedActive =>
      'Yakınındaki gözlemler öne çıkarılıyor; yalnızca yaklaşık bölgen kullanılıyor.';

  @override
  String get nearbyFeedChip => 'Yakınımda';

  @override
  String get nearbyInHabitat => 'Yaşam alanı uygun';

  @override
  String get nearbyMyLocation => 'Konumuma git';

  @override
  String nearbyNearbyObservations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Yakında $count gözlem',
      one: 'Yakında 1 gözlem',
    );
    return '$_temp0';
  }

  @override
  String get nearbyRationaleFeedBody =>
      'Akışta yakınındaki gözlemleri öne çıkarmak için konumun kabaca kullanılır. Konum cihazında yaklaşık 36 km²\'lik bir bölgeye çevrilir; tam konumun saklanmaz ve gönderilmez. “Yakınımda” açık kaldıkça akış ve harita isteklerinde yalnızca bu bölge gönderilir. Seçeneği istediğin an kapatabilirsin; izin vermezsen akış konumsuz devam eder.';

  @override
  String get nearbyRationaleMapBody =>
      'Haritayı bulunduğun bölgeye götürmek için konumun kabaca kullanılır. Konum cihazında yaklaşık 36 km²\'lik bir bölgeye çevrilir; tam konumun saklanmaz ve gönderilmez. Harita bu bölgenin merkezine gider ve o bölgenin gözlemlerini yükler; akıştaki “Yakınımda” seçeneği kapalı kalır.';

  @override
  String get nearbyRecentEmpty => 'Yakında son gözlem yok.';

  @override
  String get nearbyRecentTab => 'Son gözlemler';

  @override
  String get nearbyServiceDisabled =>
      'Konum servisi kapalı. Cihazın konum ayarından açabilirsin.';

  @override
  String get nearbySheetButton => 'Yakında neler var?';

  @override
  String get nearbyUnavailable =>
      'Konumun şu an alınamadı. Biraz sonra yeniden dene.';

  @override
  String get nearbyUnsupported => 'Bu bölge için öneriler gösterilemiyor.';

  @override
  String get nearbyUseViewport => 'Bu bölge için göster';

  @override
  String get nearbyViewportNotice =>
      'Konum izni olmadan harita merkezine göre gösteriliyor.';

  @override
  String get panelHelpAutoVerify => 'Otomatik doğrulama eşiği';

  @override
  String panelHelpAutoVerifyText(String value) {
    return 'Toplam güven puanı $value ve üzerindeyse gözlem otomatik doğrulanır.';
  }

  @override
  String get panelHelpGuideTab => 'Kullanım kılavuzu';

  @override
  String get panelHelpHabitatDistance => 'Yayılış alanı mesafesi';

  @override
  String panelHelpHabitatDistanceText(String km) {
    return 'Yayılış alanından $km km uzaktaki gözlemler habitat puanı almaz.';
  }

  @override
  String get panelHelpMinConfidence => 'En düşük tahmin güveni';

  @override
  String panelHelpMinConfidenceText(String value) {
    return 'Model tahmini $value güvenin altındaysa tür belirlenmez.';
  }

  @override
  String get panelHelpOutcomes => 'Gözlem durumları';

  @override
  String get panelHelpRejectionReasons => 'Ret nedenleri';

  @override
  String get panelHelpRuleGate => 'Ön koşul';

  @override
  String panelHelpRuleWeight(String weight) {
    return 'Ağırlık $weight';
  }

  @override
  String get panelHelpRulesSteps => 'Doğrulama adımları';

  @override
  String get panelHelpRulesTab => 'Doğrulama kuralları';

  @override
  String get panelHelpSupport => 'Destek';

  @override
  String get panelHelpThresholds => 'Eşikler';

  @override
  String get panelHelpTitle => 'Yardım';

  @override
  String panelNotificationAnnouncement(String title) {
    return 'Yeni duyuru: $title';
  }

  @override
  String get panelNotificationAnnouncementPlain => 'Yeni duyuru';

  @override
  String panelNotificationBadge(String badge) {
    return 'Yeni rozet kazandın: $badge';
  }

  @override
  String get panelNotificationBadgePlain => 'Yeni rozet kazandın';

  @override
  String panelNotificationCommentReplied(String name) {
    return '$name yorumuna yanıt verdi';
  }

  @override
  String get panelNotificationCommentRepliedPlain => 'Yorumuna yanıt verildi';

  @override
  String get panelNotificationContestEnded => 'Yarışma sona erdi';

  @override
  String panelNotificationContestResult(int rank, String score) {
    return 'Yarışma sona erdi: $rank. sıra, $score puan';
  }

  @override
  String panelNotificationContestWinner(int rank) {
    return 'Tebrikler! Yarışmayı $rank. sırada bitirdin.';
  }

  @override
  String panelNotificationFollowAccepted(String name) {
    return '$name takip isteğini kabul etti';
  }

  @override
  String get panelNotificationFollowAcceptedPlain =>
      'Takip isteğin kabul edildi';

  @override
  String panelNotificationFollowRequest(String name) {
    return '$name seni takip etmek istiyor';
  }

  @override
  String get panelNotificationFollowRequestPlain =>
      'Yeni bir takip isteğin var';

  @override
  String get panelNotificationGeneric => 'Yeni bildirim';

  @override
  String get panelNotificationInReview =>
      'Gözlemin uzman incelemesine gönderildi';

  @override
  String panelNotificationMessage(String name) {
    return '$name sana mesaj gönderdi';
  }

  @override
  String get panelNotificationMessagePlain => 'Yeni bir mesajın var';

  @override
  String panelNotificationNewFollower(String name) {
    return '$name seni takip etmeye başladı';
  }

  @override
  String get panelNotificationNewFollowerPlain => 'Yeni bir takipçin var';

  @override
  String panelNotificationPostCommented(String name) {
    return '$name gönderine yorum yaptı';
  }

  @override
  String get panelNotificationPostCommentedPlain => 'Gönderine yorum yapıldı';

  @override
  String panelNotificationPostLiked(String name) {
    return '$name gönderini beğendi';
  }

  @override
  String get panelNotificationPostLikedPlain => 'Gönderin beğenildi';

  @override
  String panelNotificationRejected(String reason) {
    return 'Gözlemin reddedildi: $reason';
  }

  @override
  String get panelNotificationRevoked =>
      'Gözleminin doğrulaması kaldırıldı: kopya fotoğraf';

  @override
  String get panelNotificationTicketAnswered => 'Destek talebin yanıtlandı';

  @override
  String panelNotificationVerified(String species) {
    return 'Gözlemin doğrulandı: $species';
  }

  @override
  String get panelNotificationVerifiedPlain => 'Gözlemin doğrulandı';

  @override
  String get panelNotificationsEmpty => 'Henüz bildirimin yok.';

  @override
  String get panelNotificationsReadAll => 'Tümünü okundu işaretle';

  @override
  String get panelNotificationsTitle => 'Bildirimler';

  @override
  String get panelNotificationsUnreadOnly => 'Yalnızca okunmamışlar';

  @override
  String get panelOutcomeError => 'Hata';

  @override
  String get panelOutcomeFailed => 'Başarısız';

  @override
  String get panelOutcomeInconclusive => 'Belirsiz';

  @override
  String get panelOutcomePassed => 'Geçti';

  @override
  String get panelOutcomeSkipped => 'Atlandı';

  @override
  String get panelReasonConflict => 'Tahmin ile kullanıcı önerisi çelişiyor';

  @override
  String get panelReasonDuplicateConflict => 'Olası kopya fotoğraf';

  @override
  String get panelReasonExifMismatch => 'Fotoğraf konumu uyuşmuyor';

  @override
  String get panelReasonLowConfidence => 'Düşük güven skoru';

  @override
  String get panelReasonMediaUnavailable => 'Fotoğraf okunamadı';

  @override
  String get panelReasonMockClassifier => 'Test sınıflandırıcısı';

  @override
  String get panelReasonNoPrediction => 'Model tahmini yok';

  @override
  String get panelReasonRetriesExhausted => 'Otomatik doğrulama tamamlanamadı';

  @override
  String get panelReviewAll => 'Tümü';

  @override
  String get panelReviewApprove => 'Onayla';

  @override
  String panelReviewApproveConfirm(String species) {
    return 'Gözlem \"$species\" olarak onaylanacak.';
  }

  @override
  String get panelReviewApproveDisabled => 'Onaylanacak tür yok; türü düzelt';

  @override
  String get panelReviewComment => 'Not (isteğe bağlı)';

  @override
  String get panelReviewConfirm => 'Kararı gönder';

  @override
  String get panelReviewConfirmTitle => 'Kararı onayla';

  @override
  String get panelReviewCorrect => 'Türü düzelt';

  @override
  String panelReviewCorrectConfirm(String species) {
    return 'Gözlem \"$species\" olarak düzeltilip onaylanacak.';
  }

  @override
  String panelReviewCreatedAt(String date) {
    return 'Yüklenme zamanı: $date';
  }

  @override
  String get panelReviewDecisionSaved => 'Karar kaydedildi';

  @override
  String get panelReviewDeleted => 'silinmiş';

  @override
  String get panelReviewDetailTitle => 'Gözlem incelemesi';

  @override
  String panelReviewDuplicateCopies(int count) {
    return '$count kopya gözlem de reddedildi';
  }

  @override
  String panelReviewDuration(int ms) {
    return '$ms ms';
  }

  @override
  String get panelReviewEmpty => 'İnceleme bekleyen gözlem yok.';

  @override
  String panelReviewExifDistance(int km) {
    return 'Fotoğraf konumu farkı: $km km';
  }

  @override
  String get panelReviewExternal => 'Dış referans';

  @override
  String get panelReviewGone => 'Bu gözlem artık incelemede değil.';

  @override
  String get panelReviewHabitat => 'Habitat';

  @override
  String get panelReviewInSeason => 'Mevsime uygun';

  @override
  String get panelReviewInsideRange => 'Yayılış alanı içinde';

  @override
  String get panelReviewLocation => 'Konum';

  @override
  String get panelReviewMatched => 'Eşleşti';

  @override
  String get panelReviewMeta => 'Bilgiler';

  @override
  String get panelReviewNoPrediction => 'Model tahmini yok';

  @override
  String get panelReviewNoSpecialties =>
      'Uzmanlık alanın tanımlı değil; yalnızca kategorisiz gözlemleri görürsün.';

  @override
  String get panelReviewNotMatched => 'Eşleşmedi';

  @override
  String panelReviewObservedAt(String date) {
    return 'Gözlem zamanı: $date';
  }

  @override
  String get panelReviewOutOfSeason => 'Mevsim dışı';

  @override
  String get panelReviewOutsideSpecialty => 'Bu tür uzmanlık alanının dışında.';

  @override
  String get panelReviewOwn => 'Kendi gözlemini inceleyemezsin.';

  @override
  String get panelReviewPrediction => 'Tahmin';

  @override
  String panelReviewRangeDistance(int km) {
    return 'Yayılış alanına $km km';
  }

  @override
  String get panelReviewReferenceImage => 'Ansiklopedi referans görseli';

  @override
  String get panelReviewRegion => 'Konum bölgesi';

  @override
  String panelReviewRegionArea(String area) {
    return 'Konum bölgesi (yaklaşık $area km²)';
  }

  @override
  String get panelReviewReject => 'Reddet';

  @override
  String panelReviewRejectConfirm(String reason) {
    return 'Gözlem \"$reason\" nedeniyle reddedilecek.';
  }

  @override
  String get panelReviewRejectTitle => 'Ret nedeni';

  @override
  String get panelReviewSensitive => 'Hassas';

  @override
  String panelReviewSimilar(int count) {
    return 'Benzer görseller ($count)';
  }

  @override
  String get panelReviewSimilarUnknown => 'Benzerlik bilinmiyor';

  @override
  String panelReviewSimilarity(String value) {
    return 'Benzerlik $value';
  }

  @override
  String get panelReviewSpeciesRequired =>
      'Onaylanacak tür yok; türü düzelterek onayla.';

  @override
  String get panelReviewStale =>
      'Gözlem bu sırada değişti; güncel hali yüklendi.';

  @override
  String panelReviewSuggestion(String species) {
    return 'Kullanıcı önerisi: $species';
  }

  @override
  String get panelReviewTaken => 'Bu gözlem için başka bir uzman karar verdi.';

  @override
  String get panelReviewTitle => 'Uzman paneli';

  @override
  String panelReviewTotalScore(String value) {
    return 'Toplam skor: $value';
  }

  @override
  String get panelReviewTrail => 'Doğrulama geçmişi';

  @override
  String get panelReviewUndecided => 'Belirsiz';

  @override
  String get panelReviewUnknownSpecies => 'Seçilen tür artık geçerli değil.';

  @override
  String panelReviewWaitingDays(int count) {
    return '$count gündür bekliyor';
  }

  @override
  String panelReviewWaitingHours(int count) {
    return '$count saattir bekliyor';
  }

  @override
  String panelReviewWaitingMinutes(int count) {
    return '$count dakikadır bekliyor';
  }

  @override
  String get panelStepAggregate => 'Toplam skor';

  @override
  String get panelStepDuplicate => 'Kopya kontrolü';

  @override
  String get panelStepExpert => 'Uzman kararı';

  @override
  String get panelStepExternal => 'Dış referans';

  @override
  String get panelStepHabitat => 'Habitat uyumu';

  @override
  String get panelStepModeration => 'İçerik denetimi';

  @override
  String get panelStepVisual => 'Görsel tanıma';

  @override
  String get panelSupportAlreadyClosed => 'Bu talep zaten kapatılmış.';

  @override
  String get panelSupportAnswered => 'Yanıt geldi';

  @override
  String get panelSupportBodyInvalid =>
      'Açıklama 10 ile 5000 karakter arasında olmalı.';

  @override
  String get panelSupportBodyLabel => 'Açıklama';

  @override
  String get panelSupportCategoryAbuse => 'Kötüye kullanım';

  @override
  String get panelSupportCategoryAccount => 'Hesap';

  @override
  String get panelSupportCategoryBug => 'Hata bildirimi';

  @override
  String get panelSupportCategoryLabel => 'Konu';

  @override
  String get panelSupportCategoryOther => 'Diğer';

  @override
  String get panelSupportCategoryRequired => 'Bir konu seç.';

  @override
  String get panelSupportCategoryVerification => 'Doğrulama';

  @override
  String get panelSupportClose => 'Talebi kapat';

  @override
  String get panelSupportCloseMessage => 'Kapatılan talep yeniden açılamaz.';

  @override
  String get panelSupportCloseTitle => 'Talep kapatılsın mı?';

  @override
  String get panelSupportClosed => 'Talep kapatıldı.';

  @override
  String get panelSupportCreated => 'Destek talebin gönderildi.';

  @override
  String panelSupportCreatedAt(String date) {
    return 'Oluşturulma: $date';
  }

  @override
  String get panelSupportEmptyMessage =>
      'Bir sorun yaşarsan buradan bize yazabilirsin.';

  @override
  String get panelSupportEmptyTitle => 'Henüz destek talebin yok';

  @override
  String get panelSupportNew => 'Yeni talep';

  @override
  String get panelSupportNewTitle => 'Yeni destek talebi';

  @override
  String get panelSupportNoResponse =>
      'Henüz yanıt yok. Ekibimiz en kısa sürede dönecek.';

  @override
  String get panelSupportNotFound => 'Bu talep bulunamadı.';

  @override
  String get panelSupportResponseTitle => 'Yanıt';

  @override
  String get panelSupportStatusClosed => 'Kapatıldı';

  @override
  String get panelSupportStatusInProgress => 'İşlemde';

  @override
  String get panelSupportStatusOpen => 'Açık';

  @override
  String get panelSupportStatusResolved => 'Çözüldü';

  @override
  String get panelSupportSubjectInvalid =>
      'Başlık 3 ile 200 karakter arasında olmalı.';

  @override
  String get panelSupportSubjectLabel => 'Başlık';

  @override
  String get panelSupportSubmit => 'Gönder';

  @override
  String get panelSupportTicketTitle => 'Destek talebi';

  @override
  String get panelSupportTitle => 'Destek talepleri';

  @override
  String get panelSupportTooManyOpen =>
      'Çok fazla açık talebin var. Önce birini kapat ya da yanıt bekle.';

  @override
  String get permissionCameraDenied =>
      'Kamera izni kapalı. Fotoğraf çekmek için uygulama ayarlarından kamera iznini açabilir ya da galeriden bir fotoğraf seçebilirsin.';

  @override
  String get permissionCameraRationaleBody =>
      'Gözlemini fotoğrafla kaydetmek için kameraya erişmemiz gerekir. Fotoğraf yalnızca sen gönderdiğinde yüklenir. İstersen kamera yerine galeriden bir fotoğraf seçebilirsin.';

  @override
  String get permissionCameraRationaleContinue => 'Kamerayı aç';

  @override
  String get permissionCameraRationaleTitle => 'Neden kamera?';

  @override
  String get permissionLocationDeniedForever =>
      'Konum izni kapalı. İzni uygulama ayarlarından açabilir ya da konumu haritadan seçebilirsin.';

  @override
  String get permissionOpenAppSettings => 'Ayarları aç';

  @override
  String get permissionOpenLocationSettings => 'Konum ayarlarını aç';

  @override
  String get permissionSettingsUnavailable =>
      'Ayarlar açılamadı. İzni cihazın ayarlarından verebilirsin.';

  @override
  String get socialAccept => 'Kabul et';

  @override
  String get socialBadgeEarned => 'Kazanıldı';

  @override
  String socialBadgeEarnedOn(String date) {
    return 'Kazanıldı: $date';
  }

  @override
  String socialBadgeRepeat(int count) {
    return 'x$count';
  }

  @override
  String get socialBadgesEmpty =>
      'İlk doğrulanmış türünü keşfettiğinde ilk rozetini kazanacaksın.';

  @override
  String get socialBadgesEmptyOther => 'Henüz rozet kazanılmamış.';

  @override
  String get socialBadgesTitle => 'Rozetler';

  @override
  String get socialBlock => 'Engelle';

  @override
  String socialBlockConfirm(String name) {
    return '$name engellensin mi? Birbirinizin içeriğini göremeyeceksiniz ve takip ilişkiniz kalkacak.';
  }

  @override
  String get socialBlockedDone => 'Kullanıcı engellendi.';

  @override
  String get socialBlockedEmpty => 'Engellediğin kimse yok.';

  @override
  String get socialBlockedProfile => 'Bu kullanıcıyı engelledin.';

  @override
  String socialBlockedSince(String date) {
    return 'Engellenme: $date';
  }

  @override
  String get socialBlockedTitle => 'Engellenen hesaplar';

  @override
  String socialCriterionContestTop(int rank) {
    return 'Bir yarışmada ilk $rank içinde bitir';
  }

  @override
  String get socialCriterionContestWinner => 'Bir yarışmayı birinci bitir';

  @override
  String socialCriterionContestWins(int threshold) {
    return '$threshold yarışma kazan';
  }

  @override
  String socialCriterionEndemic(int threshold) {
    return '$threshold endemik tür keşfet';
  }

  @override
  String socialCriterionUniqueSpecies(int threshold) {
    return '$threshold farklı tür keşfet';
  }

  @override
  String socialCriterionUniqueSpeciesCategory(String category, int threshold) {
    return '$category kategorisinde $threshold farklı tür';
  }

  @override
  String socialCriterionVerified(int threshold) {
    return '$threshold doğrulanmış gözlem';
  }

  @override
  String get socialDecline => 'Reddet';

  @override
  String get socialEditProfile => 'Profili düzenle';

  @override
  String get socialFollow => 'Takip et';

  @override
  String get socialFollowerRemoved => 'Takipçi çıkarıldı.';

  @override
  String get socialFollowersEmpty => 'Henüz takipçi yok.';

  @override
  String get socialFollowersTitle => 'Takipçiler';

  @override
  String get socialFollowingEmpty => 'Henüz kimse takip edilmiyor.';

  @override
  String get socialFollowingState => 'Takip ediliyor';

  @override
  String get socialFollowingTitle => 'Takip edilenler';

  @override
  String get socialFollowsYou => 'Seni takip ediyor';

  @override
  String socialInventoryCategoryCounts(int species, int observations) {
    return '$species tür · $observations gözlem';
  }

  @override
  String get socialInventoryCategoryOther => 'Diğer';

  @override
  String get socialInventoryEmpty =>
      'Doğrulanan gözlemlerindeki türler burada kategori kategori listelenecek.';

  @override
  String get socialInventoryEmptyOther =>
      'Görüntülenebilecek doğrulanmış tür yok.';

  @override
  String socialInventoryFirstSeen(String date) {
    return 'İlk: $date';
  }

  @override
  String socialInventoryMore(int count) {
    return 've $count tür daha';
  }

  @override
  String socialInventorySpeciesCount(int count) {
    return '$count gözlem';
  }

  @override
  String get socialInventoryUnavailable =>
      'Bu kullanıcının envanteri görüntülenemiyor.';

  @override
  String socialIucn(String code) {
    return 'IUCN: $code';
  }

  @override
  String get socialJournalEmpty =>
      'Doğrulanan gözlemlerin burada kronolojik olarak listelenecek.';

  @override
  String get socialJournalEmptyOther => 'Henüz doğrulanmış gözlem yok.';

  @override
  String get socialJournalFirst => 'İlk keşif';

  @override
  String get socialJournalUnavailable =>
      'Bu kullanıcının ajandası görüntülenemiyor.';

  @override
  String get socialMenuAppSettings => 'Uygulama ayarları';

  @override
  String get socialMenuBadges => 'Tüm rozetler';

  @override
  String get socialMenuBlocked => 'Engellenen hesaplar';

  @override
  String get socialMenuFollowRequests => 'Takip istekleri';

  @override
  String get socialMenuHelp => 'Yardım';

  @override
  String get socialMenuHub => 'Etkinlikler';

  @override
  String get socialMenuNotifications => 'Bildirimler';

  @override
  String get socialMenuReports => 'Şikayetlerim';

  @override
  String get socialMenuReviewPanel => 'Uzman Paneli';

  @override
  String get socialMenuSettings => 'Ayarlar';

  @override
  String get socialMenuSpecies => 'Tür ansiklopedisi';

  @override
  String get socialMenuSupport => 'Destek';

  @override
  String get socialMenuTooltip => 'Menü';

  @override
  String get socialMessage => 'Mesaj';

  @override
  String get socialMyObservations => 'Gözlemlerim';

  @override
  String get socialPostsEmpty => 'Henüz gönderi yok.';

  @override
  String get socialPostsUnavailable =>
      'Bu kullanıcının gönderileri görüntülenemiyor.';

  @override
  String get socialPrivateProfile =>
      'Bu hesap gizli. Gönderilerini ve gözlemlerini görmek için takip et.';

  @override
  String get socialProfileFollowers => 'Takipçi';

  @override
  String get socialProfileFollowing => 'Takip';

  @override
  String get socialProfilePosts => 'Gönderi';

  @override
  String get socialProfileUnavailable => 'Bu profil görüntülenemiyor.';

  @override
  String get socialReasonCopyright => 'Telif hakkı ihlali';

  @override
  String get socialReasonHarassment => 'Taciz veya zorbalık';

  @override
  String get socialReasonInappropriate => 'Uygunsuz içerik';

  @override
  String get socialReasonMisinformation => 'Yanlış bilgi';

  @override
  String get socialReasonOther => 'Diğer';

  @override
  String get socialReasonSensitiveLocation =>
      'Hassas bir türün konumu paylaşılmış';

  @override
  String get socialReasonSpam => 'İstenmeyen içerik (spam)';

  @override
  String get socialRemoveFollower => 'Çıkar';

  @override
  String socialRemoveFollowerConfirm(String name) {
    return '$name takipçilerinden çıkarılsın mı?';
  }

  @override
  String get socialReport => 'Şikayet et';

  @override
  String socialReportCreated(String date) {
    return 'Gönderildi: $date';
  }

  @override
  String get socialReportDetails => 'Açıklama (isteğe bağlı)';

  @override
  String socialReportHandled(String date) {
    return 'Sonuçlandı: $date';
  }

  @override
  String get socialReportReason => 'Neden şikayet ediyorsun?';

  @override
  String get socialReportSent => 'Şikayetin alındı. Moderatörler inceleyecek.';

  @override
  String get socialReportStatusActioned => 'İşlem yapıldı';

  @override
  String get socialReportStatusDismissed => 'Sonuçlandı, işlem gerekmedi';

  @override
  String get socialReportStatusOpen => 'Açık';

  @override
  String get socialReportStatusReviewing => 'İnceleniyor';

  @override
  String get socialReportSubmit => 'Şikayeti gönder';

  @override
  String get socialReportTitle => 'Şikayet et';

  @override
  String get socialReportsEmpty => 'Henüz şikayette bulunmadın.';

  @override
  String get socialReportsTitle => 'Şikayetlerim';

  @override
  String get socialRequestAccepted => 'İstek kabul edildi.';

  @override
  String get socialRequestDeclined => 'İstek reddedildi.';

  @override
  String get socialRequested => 'İstek gönderildi';

  @override
  String get socialRequestsEmpty => 'Bekleyen takip isteği yok.';

  @override
  String get socialRequestsTitle => 'Takip istekleri';

  @override
  String get socialSpeciesActiveMonths => 'Görülebildiği aylar';

  @override
  String get socialSpeciesAll => 'Tümü';

  @override
  String get socialSpeciesBookmark => 'Türü kaydet';

  @override
  String get socialSpeciesBookmarked => 'Tür kaydedildi.';

  @override
  String get socialSpeciesEmptyBrowse => 'Bu kategoride henüz tür yok.';

  @override
  String socialSpeciesEmptySearch(String query) {
    return '\"$query\" için sonuç bulunamadı.';
  }

  @override
  String get socialSpeciesEndemic => 'Endemik';

  @override
  String socialSpeciesEndemicRegion(String region) {
    return 'Endemik bölge: $region';
  }

  @override
  String get socialSpeciesGbif => 'GBIF kaydı';

  @override
  String get socialSpeciesNotFound => 'Tür bulunamadı.';

  @override
  String get socialSpeciesObservations => 'Herkese açık gözlemler';

  @override
  String get socialSpeciesObservationsEmpty =>
      'Bu türün henüz herkese açık gözlemi yok.';

  @override
  String get socialSpeciesObserve => 'Bunu gözlemledim';

  @override
  String socialSpeciesPhotoCredit(String attribution, String license) {
    return 'Fotoğraf: $attribution ($license)';
  }

  @override
  String socialSpeciesPhotoCreditShort(String attribution) {
    return 'Fotoğraf: $attribution';
  }

  @override
  String get socialSpeciesPhotoSource => 'Kaynağı aç';

  @override
  String get socialSpeciesProtected => 'Koruma altında';

  @override
  String get socialSpeciesRarity => 'Nadirlik';

  @override
  String get socialSpeciesSearchHint => 'Tür ara';

  @override
  String get socialSpeciesSearchMin => 'Aramak için en az 2 harf yaz';

  @override
  String get socialSpeciesSensitive => 'Hassas tür: konumu genelleştirilir';

  @override
  String get socialSpeciesShowOnMap => 'Haritada göster';

  @override
  String get socialSpeciesTaxonomy => 'Sınıflandırma';

  @override
  String get socialSpeciesTitle => 'Tür ansiklopedisi';

  @override
  String get socialSpeciesUnbookmark => 'Kayıtlı türlerden çıkar';

  @override
  String get socialSpeciesUnbookmarked => 'Tür kaydedilenlerden çıkarıldı.';

  @override
  String get socialTabBadges => 'Rozetler';

  @override
  String get socialTabInventory => 'Envanter';

  @override
  String get socialTabJournal => 'Ajanda';

  @override
  String get socialTabPosts => 'Gönderiler';

  @override
  String get socialTabSaved => 'Kaydedilenler';

  @override
  String get socialTargetComment => 'Yorum';

  @override
  String get socialTargetMessage => 'Mesaj';

  @override
  String get socialTargetObservation => 'Gözlem';

  @override
  String get socialTargetPost => 'Gönderi';

  @override
  String get socialTargetUser => 'Kullanıcı';

  @override
  String get socialTaxonClass => 'Sınıf';

  @override
  String get socialTaxonFamily => 'Familya';

  @override
  String get socialTaxonGenus => 'Cins';

  @override
  String get socialTaxonKingdom => 'Âlem';

  @override
  String get socialTaxonOrder => 'Takım';

  @override
  String get socialTaxonPhylum => 'Şube';

  @override
  String get socialTaxonRank => 'Basamak';

  @override
  String get socialTaxonRankClass => 'Sınıf';

  @override
  String get socialTaxonRankFamily => 'Familya';

  @override
  String get socialTaxonRankForm => 'Form';

  @override
  String get socialTaxonRankGenus => 'Cins';

  @override
  String get socialTaxonRankKingdom => 'Âlem';

  @override
  String get socialTaxonRankOrder => 'Takım';

  @override
  String get socialTaxonRankPhylum => 'Şube';

  @override
  String get socialTaxonRankSpecies => 'Tür';

  @override
  String get socialTaxonRankSubspecies => 'Alttür';

  @override
  String get socialTaxonRankVariety => 'Varyete';

  @override
  String get socialTierBronze => 'Bronz';

  @override
  String get socialTierGold => 'Altın';

  @override
  String get socialTierPlatinum => 'Platin';

  @override
  String get socialTierSilver => 'Gümüş';

  @override
  String get socialTierSpecial => 'Özel';

  @override
  String socialTotalsEndemic(int count) {
    return '$count endemik';
  }

  @override
  String socialTotalsFirst(int count) {
    return '$count ilk keşif';
  }

  @override
  String socialTotalsObservations(int count) {
    return '$count gözlem';
  }

  @override
  String socialTotalsSpecies(int count) {
    return '$count tür';
  }

  @override
  String get socialUnblock => 'Engeli kaldır';

  @override
  String get socialUnblockedDone => 'Engel kaldırıldı.';

  @override
  String get socialUnfollow => 'Takibi bırak';

  @override
  String socialUnfollowConfirm(String name) {
    return '$name takipten çıkarılsın mı?';
  }

  @override
  String get uploadBusySemantics => 'Gözlem gönderiliyor';

  @override
  String get uploadDoneInBackground => 'Gözlemin alındı, doğrulanıyor.';

  @override
  String get uploadFailedInBackground => 'Gözlemin gönderilemedi.';

  @override
  String get uploadFailedSemantics => 'Gözlem gönderilemedi';

  @override
  String uploadInProgressSemantics(int percent) {
    return 'Gözlem yükleniyor, yüzde $percent';
  }

  @override
  String get uploadMinimize => 'Arka planda sürdür';

  @override
  String get uploadShowCapture => 'Aç';

  @override
  String get uploadShowObservation => 'Göster';
}
