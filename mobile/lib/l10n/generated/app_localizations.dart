import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:material_ui/material_ui.dart' show GlobalMaterialLocalizations;
import 'package:intl/intl.dart' as intl;

import 'app_localizations_tr.dart';

// ignore_for_file: type=lint

/// Callers can lookup localized strings with an instance of AppLocalizations
/// returned by `AppLocalizations.of(context)`.
///
/// Applications need to include `AppLocalizations.delegate()` in their app's
/// `localizationDelegates` list, and the locales they support in the app's
/// `supportedLocales` list. For example:
///
/// ```dart
/// import 'generated/app_localizations.dart';
///
/// return MaterialApp(
///   localizationsDelegates: AppLocalizations.localizationsDelegates,
///   supportedLocales: AppLocalizations.supportedLocales,
///   home: MyApplicationHome(),
/// );
/// ```
///
/// ## Update pubspec.yaml
///
/// Please make sure to update your pubspec.yaml to include the following
/// packages:
///
/// ```yaml
/// dependencies:
///   # Internationalization support.
///   flutter_localizations:
///     sdk: flutter
///   intl: any # Use the pinned version from flutter_localizations
///
///   # Rest of dependencies
/// ```
///
/// ## iOS Applications
///
/// iOS applications define key application metadata, including supported
/// locales, in an Info.plist file that is built into the application bundle.
/// To configure the locales supported by your app, you’ll need to edit this
/// file.
///
/// First, open your project’s ios/Runner.xcworkspace Xcode workspace file.
/// Then, in the Project Navigator, open the Info.plist file under the Runner
/// project’s Runner folder.
///
/// Next, select the Information Property List item, select Add Item from the
/// Editor menu, then select Localizations from the pop-up menu.
///
/// Select and expand the newly-created Localizations item then, for each
/// locale your application supports, add a new item and select the locale
/// you wish to add from the pop-up menu in the Value field. This list should
/// be consistent with the languages listed in the AppLocalizations.supportedLocales
/// property.
abstract class AppLocalizations {
  AppLocalizations(String locale)
    : localeName = intl.Intl.canonicalizedLocale(locale.toString());

  final String localeName;

  static AppLocalizations of(BuildContext context) {
    return Localizations.of<AppLocalizations>(context, AppLocalizations)!;
  }

  static const LocalizationsDelegate<AppLocalizations> delegate =
      _AppLocalizationsDelegate();

  /// A list of this localizations delegate along with the default localizations
  /// delegates.
  ///
  /// Returns a list of localizations delegates containing this delegate along with
  /// GlobalMaterialLocalizations.delegates.
  ///
  /// Additional delegates can be added by appending to this list in
  /// MaterialApp. This list does not have to be used at all if a custom list
  /// of delegates is preferred or required.
  static const List<LocalizationsDelegate<dynamic>> localizationsDelegates =
      <LocalizationsDelegate<dynamic>>[
        delegate,
        ...GlobalMaterialLocalizations.delegates,
      ];

  /// A list of this localizations delegate's supported locales.
  static const List<Locale> supportedLocales = <Locale>[Locale('tr')];

  /// About entry
  ///
  /// In tr, this message translates to:
  /// **'Hakkında'**
  String get accountAbout;

  /// About dialog text
  ///
  /// In tr, this message translates to:
  /// **'Doğa gözlemlerini paylaşma ve doğrulama uygulaması.'**
  String get accountAboutText;

  /// Static privacy explanation
  ///
  /// In tr, this message translates to:
  /// **'Circuif konumunu yalnızca bir gözlem gönderdiğinde kullanır. Fotoğrafın konumu (fotoğraftaki konum bilgisi, cihazının konumu ya da haritadan seçtiğin nokta) yalnızca gözlemle birlikte sunucuya gönderilir.\n\nDiğer kullanıcılar bu konumu senin seçtiğin ayara göre görür: tam konum, yaklaşık bir alan ya da hiç. Hassas ve endemik türlerin konumu her zaman yalnızca yaklaşık bir alan olarak gösterilir.\n\nHarita ekranında yalnızca baktığın harita alanı sunucuya gönderilir. Uygulama konum geçmişi tutmaz, konumunu kayıtlara yazmaz ve adres araması yapmaz.'**
  String get accountAppPrivacyText;

  /// App settings privacy info
  ///
  /// In tr, this message translates to:
  /// **'Konum ve gizlilik'**
  String get accountAppPrivacyTitle;

  /// App settings entry subtitle
  ///
  /// In tr, this message translates to:
  /// **'Tema, lisanslar ve hakkında'**
  String get accountAppSettingsSubtitle;

  /// App settings entry and title
  ///
  /// In tr, this message translates to:
  /// **'Uygulama ayarları'**
  String get accountAppSettingsTitle;

  /// Avatar change
  ///
  /// In tr, this message translates to:
  /// **'Fotoğrafı değiştir'**
  String get accountAvatarChange;

  /// Avatar remove
  ///
  /// In tr, this message translates to:
  /// **'Fotoğrafı kaldır'**
  String get accountAvatarRemove;

  /// Avatar remove confirmation
  ///
  /// In tr, this message translates to:
  /// **'Profil fotoğrafın kaldırılsın mı?'**
  String get accountAvatarRemoveConfirm;

  /// Avatar removed
  ///
  /// In tr, this message translates to:
  /// **'Profil fotoğrafın kaldırıldı.'**
  String get accountAvatarRemoved;

  /// Avatar updated
  ///
  /// In tr, this message translates to:
  /// **'Profil fotoğrafın güncellendi.'**
  String get accountAvatarUpdated;

  /// Edit profile bio
  ///
  /// In tr, this message translates to:
  /// **'Hakkımda'**
  String get accountBioLabel;

  /// Password change entry and title
  ///
  /// In tr, this message translates to:
  /// **'Şifreyi değiştir'**
  String get accountChangePasswordTitle;

  /// Close account entry and title
  ///
  /// In tr, this message translates to:
  /// **'Hesabı dondur veya sil'**
  String get accountCloseTitle;

  /// Password change current
  ///
  /// In tr, this message translates to:
  /// **'Mevcut şifre'**
  String get accountCurrentPasswordLabel;

  /// Delete acknowledgement checkbox
  ///
  /// In tr, this message translates to:
  /// **'Hesabımın ve verilerimin kalıcı olarak silineceğini anlıyorum.'**
  String get accountDeleteAcknowledge;

  /// Delete explanation
  ///
  /// In tr, this message translates to:
  /// **'Hesabın ve kişisel verilerin hemen ve kalıcı olarak silinir. Bu işlem geri alınamaz.'**
  String get accountDeleteBody;

  /// Delete button
  ///
  /// In tr, this message translates to:
  /// **'Hesabı sil'**
  String get accountDeleteButton;

  /// Delete password dialog
  ///
  /// In tr, this message translates to:
  /// **'Hesabı silmek için şifreni gir'**
  String get accountDeleteConfirmTitle;

  /// Delete section title
  ///
  /// In tr, this message translates to:
  /// **'Hesabı kalıcı olarak sil'**
  String get accountDeleteTitle;

  /// Edit profile display name
  ///
  /// In tr, this message translates to:
  /// **'Görünen ad'**
  String get accountDisplayNameLabel;

  /// Register display name field
  ///
  /// In tr, this message translates to:
  /// **'Görünen ad (isteğe bağlı)'**
  String get accountDisplayNameOptionalLabel;

  /// Display name client validation
  ///
  /// In tr, this message translates to:
  /// **'Görünen ad en fazla 80 karakter olabilir.'**
  String get accountDisplayNameTooLong;

  /// Edit profile entry and title
  ///
  /// In tr, this message translates to:
  /// **'Profili düzenle'**
  String get accountEditProfileTitle;

  /// E-mail client validation
  ///
  /// In tr, this message translates to:
  /// **'Geçerli bir e-posta adresi gir.'**
  String get accountEmailInvalid;

  /// Fake latency choice
  ///
  /// In tr, this message translates to:
  /// **'Gecikme'**
  String get accountFakeLatency;

  /// Fake latency value
  ///
  /// In tr, this message translates to:
  /// **'{ms} ms'**
  String accountFakeLatencyValue(int ms);

  /// Fake offline switch
  ///
  /// In tr, this message translates to:
  /// **'Çevrimdışı simülasyonu'**
  String get accountFakeOffline;

  /// Fake server panel hint
  ///
  /// In tr, this message translates to:
  /// **'Bu bölüm yalnızca sahte modda görünür.'**
  String get accountFakePanelHint;

  /// Fake server panel title
  ///
  /// In tr, this message translates to:
  /// **'Sahte sunucu'**
  String get accountFakePanelTitle;

  /// Fake reseed button
  ///
  /// In tr, this message translates to:
  /// **'Örnek verileri sıfırla'**
  String get accountFakeReset;

  /// Fake reseed confirmation
  ///
  /// In tr, this message translates to:
  /// **'Tüm örnek veriler baştan oluşturulacak ve oturumun kapatılacak.'**
  String get accountFakeResetConfirm;

  /// Freeze explanation
  ///
  /// In tr, this message translates to:
  /// **'Hesabın dondurulduğunda profilin ve içeriklerin başkalarına görünmez. İstediğin zaman e-posta adresin ve şifrenle giriş yapıp hesabını yeniden etkinleştirebilirsin.'**
  String get accountFreezeBody;

  /// Freeze password dialog
  ///
  /// In tr, this message translates to:
  /// **'Hesabı dondurmak için şifreni gir'**
  String get accountFreezeConfirmTitle;

  /// Freeze section title and button
  ///
  /// In tr, this message translates to:
  /// **'Hesabı dondur'**
  String get accountFreezeTitle;

  /// Frozen account dialog body
  ///
  /// In tr, this message translates to:
  /// **'Bu hesabı daha önce dondurdun. Yeniden etkinleştirirsen profilin ve içeriklerin tekrar görünür olur.'**
  String get accountFrozenMessage;

  /// Frozen account dialog action
  ///
  /// In tr, this message translates to:
  /// **'Hesabı yeniden etkinleştir'**
  String get accountFrozenReactivate;

  /// Frozen account dialog title
  ///
  /// In tr, this message translates to:
  /// **'Hesabın dondurulmuş'**
  String get accountFrozenTitle;

  /// Journal explanation
  ///
  /// In tr, this message translates to:
  /// **'Kapalıyken günlüğünü yalnızca sen görürsün.'**
  String get accountJournalHelp;

  /// Privacy: public journal switch
  ///
  /// In tr, this message translates to:
  /// **'Doğa günlüğüm herkese açık'**
  String get accountJournalTitle;

  /// Leaderboards explanation
  ///
  /// In tr, this message translates to:
  /// **'Kapalıyken adın yarışma ve sıralama listelerinde gösterilmez.'**
  String get accountLeaderboardsHelp;

  /// Privacy: leaderboards switch
  ///
  /// In tr, this message translates to:
  /// **'Sıralamalarda görün'**
  String get accountLeaderboardsTitle;

  /// Licences entry
  ///
  /// In tr, this message translates to:
  /// **'Lisanslar'**
  String get accountLicenses;

  /// Apply location precision to existing observations
  ///
  /// In tr, this message translates to:
  /// **'Mevcut gözlemlerime de uygula'**
  String get accountLocationApply;

  /// Apply confirmation
  ///
  /// In tr, this message translates to:
  /// **'Seçili konum ayarı ({precision}) şimdiye kadarki tüm gözlemlerine uygulanacak.'**
  String accountLocationApplyConfirm(String precision);

  /// Apply scheduled
  ///
  /// In tr, this message translates to:
  /// **'Konum ayarı mevcut gözlemlerine uygulanıyor. Bu birkaç dakika sürebilir.'**
  String get accountLocationApplyScheduled;

  /// Location label explanation
  ///
  /// In tr, this message translates to:
  /// **'Kendi yazdığın bir yer adı, örneğin bir şehir. Telefonunun konumundan alınmaz.'**
  String get accountLocationLabelHelp;

  /// Edit profile location label
  ///
  /// In tr, this message translates to:
  /// **'Konum etiketi'**
  String get accountLocationLabelLabel;

  /// Location precision explanation
  ///
  /// In tr, this message translates to:
  /// **'Yeni gözlemlerinin konumu diğer kullanıcılara böyle gösterilir. Hassas ve endemik türlerin konumu her zaman yaklaşık gösterilir.'**
  String get accountLocationPrecisionHelp;

  /// Privacy: default location precision
  ///
  /// In tr, this message translates to:
  /// **'Yeni gözlemlerde konum'**
  String get accountLocationPrecisionTitle;

  /// Login 403 account_banned
  ///
  /// In tr, this message translates to:
  /// **'Bu hesap kullanıma kapatılmış. Kapatılan hesaplarla giriş yapılamaz.'**
  String get accountLoginBanned;

  /// Login screen subtitle
  ///
  /// In tr, this message translates to:
  /// **'Doğada gördüklerini paylaş, birlikte doğrulayalım.'**
  String get accountLoginSubtitle;

  /// Link from login to register
  ///
  /// In tr, this message translates to:
  /// **'Hesabın yok mu? Kayıt ol'**
  String get accountLoginToRegister;

  /// Messages from everyone
  ///
  /// In tr, this message translates to:
  /// **'Herkes'**
  String get accountMessagesFromEveryone;

  /// Messages from followers
  ///
  /// In tr, this message translates to:
  /// **'Takipçilerim'**
  String get accountMessagesFromFollowers;

  /// Messages from nobody
  ///
  /// In tr, this message translates to:
  /// **'Hiç kimse'**
  String get accountMessagesFromNobody;

  /// Privacy: who may message
  ///
  /// In tr, this message translates to:
  /// **'Bana kimler mesaj gönderebilir'**
  String get accountMessagesFromTitle;

  /// Explanation below the reduced-motion setting
  ///
  /// In tr, this message translates to:
  /// **'Açıkken arka plandaki ışık durur, sayfalar kısa bir geçişle açılır ve göstergeler anında değişir. Sistem, cihazın \"Animasyonları kaldır\" ayarını izler. Kapalı yalnızca uygulamanın kendi azaltmasını kapatır; cihaz ayarı açıksa hareket yine azalır.'**
  String get accountMotionHint;

  /// Reduced motion: the app adds no reduction of its own
  ///
  /// In tr, this message translates to:
  /// **'Kapalı'**
  String get accountMotionOff;

  /// Reduced motion always on
  ///
  /// In tr, this message translates to:
  /// **'Açık'**
  String get accountMotionOn;

  /// Reduced motion follows the device setting
  ///
  /// In tr, this message translates to:
  /// **'Sistem'**
  String get accountMotionSystem;

  /// App settings section title of the reduced-motion setting
  ///
  /// In tr, this message translates to:
  /// **'Hareketi azalt'**
  String get accountMotionTitle;

  /// Password change confirmation
  ///
  /// In tr, this message translates to:
  /// **'Yeni şifre (tekrar)'**
  String get accountNewPasswordConfirmLabel;

  /// Password change new
  ///
  /// In tr, this message translates to:
  /// **'Yeni şifre'**
  String get accountNewPasswordLabel;

  /// Notification kind
  ///
  /// In tr, this message translates to:
  /// **'Duyurular'**
  String get accountNotifAnnouncement;

  /// Notification kind
  ///
  /// In tr, this message translates to:
  /// **'Rozet kazandığımda'**
  String get accountNotifBadgeAwarded;

  /// Notification kind
  ///
  /// In tr, this message translates to:
  /// **'Yorumuma yanıt verildiğinde'**
  String get accountNotifCommentReplied;

  /// Notification kind
  ///
  /// In tr, this message translates to:
  /// **'Yarışma sonuçları'**
  String get accountNotifContestResult;

  /// Notification kind
  ///
  /// In tr, this message translates to:
  /// **'Takip isteğim kabul edildiğinde'**
  String get accountNotifFollowAccepted;

  /// Notification kind
  ///
  /// In tr, this message translates to:
  /// **'Takip isteği'**
  String get accountNotifFollowRequest;

  /// Notification kind
  ///
  /// In tr, this message translates to:
  /// **'Yeni mesaj'**
  String get accountNotifMessageReceived;

  /// Notification kind
  ///
  /// In tr, this message translates to:
  /// **'Yeni takipçi'**
  String get accountNotifNewFollower;

  /// Notification kind
  ///
  /// In tr, this message translates to:
  /// **'Gözlemim uzman incelemesine gittiğinde'**
  String get accountNotifObservationInReview;

  /// Notification kind
  ///
  /// In tr, this message translates to:
  /// **'Gözlemim reddedildiğinde'**
  String get accountNotifObservationRejected;

  /// Notification kind
  ///
  /// In tr, this message translates to:
  /// **'Gözlemim doğrulandığında'**
  String get accountNotifObservationVerified;

  /// Unknown notification kind
  ///
  /// In tr, this message translates to:
  /// **'Diğer bildirimler'**
  String get accountNotifOther;

  /// Notification kind
  ///
  /// In tr, this message translates to:
  /// **'Gönderime yorum yapıldığında'**
  String get accountNotifPostCommented;

  /// Notification kind
  ///
  /// In tr, this message translates to:
  /// **'Gönderim beğenildiğinde'**
  String get accountNotifPostLiked;

  /// Notification kind
  ///
  /// In tr, this message translates to:
  /// **'Destek talebim yanıtlandığında'**
  String get accountNotifSupportTicketAnswered;

  /// Notification preferences intro
  ///
  /// In tr, this message translates to:
  /// **'Uygulama içinde hangi bildirimleri görmek istediğini seç.'**
  String get accountNotificationsIntro;

  /// Notification preferences entry subtitle
  ///
  /// In tr, this message translates to:
  /// **'Hangi bildirimleri göreceğini seç'**
  String get accountNotificationsSubtitle;

  /// Notification preferences entry and title
  ///
  /// In tr, this message translates to:
  /// **'Bildirimler'**
  String get accountNotificationsTitle;

  /// Password change info
  ///
  /// In tr, this message translates to:
  /// **'Şifreni değiştirdiğinde diğer cihazlardaki oturumların kapanır.'**
  String get accountPasswordChangeInfo;

  /// Password changed
  ///
  /// In tr, this message translates to:
  /// **'Şifren değiştirildi. Diğer cihazlardaki oturumların kapatıldı.'**
  String get accountPasswordChanged;

  /// Register password confirmation
  ///
  /// In tr, this message translates to:
  /// **'Şifre (tekrar)'**
  String get accountPasswordConfirmLabel;

  /// Password rules hint
  ///
  /// In tr, this message translates to:
  /// **'En az 10 karakter; yaygın, tekrarlı veya ardışık şifreler kabul edilmez.'**
  String get accountPasswordHint;

  /// Password length client validation
  ///
  /// In tr, this message translates to:
  /// **'Şifre 10-256 karakter olmalı.'**
  String get accountPasswordLength;

  /// Password confirmation mismatch
  ///
  /// In tr, this message translates to:
  /// **'Şifreler aynı değil.'**
  String get accountPasswordMismatch;

  /// Empty password field
  ///
  /// In tr, this message translates to:
  /// **'Şifreni gir.'**
  String get accountPasswordRequired;

  /// Privacy entry subtitle
  ///
  /// In tr, this message translates to:
  /// **'Profil, mesajlar ve konum'**
  String get accountPrivacySubtitle;

  /// Privacy settings entry and title
  ///
  /// In tr, this message translates to:
  /// **'Gizlilik'**
  String get accountPrivacyTitle;

  /// Profile saved
  ///
  /// In tr, this message translates to:
  /// **'Profilin güncellendi.'**
  String get accountProfileSaved;

  /// Profile visibility followers
  ///
  /// In tr, this message translates to:
  /// **'Yalnızca takipçilerim'**
  String get accountProfileVisibilityFollowers;

  /// Profile visibility private
  ///
  /// In tr, this message translates to:
  /// **'Gizli profil'**
  String get accountProfileVisibilityPrivate;

  /// Profile visibility private explanation
  ///
  /// In tr, this message translates to:
  /// **'Gizli profilde yeni takipler senin onayına düşer.'**
  String get accountProfileVisibilityPrivateHelp;

  /// Profile visibility public
  ///
  /// In tr, this message translates to:
  /// **'Herkes'**
  String get accountProfileVisibilityPublic;

  /// Privacy: profile visibility
  ///
  /// In tr, this message translates to:
  /// **'Profilimi kimler görebilir'**
  String get accountProfileVisibilityTitle;

  /// Snackbar after reactivation
  ///
  /// In tr, this message translates to:
  /// **'Hesabın yeniden etkinleştirildi. Tekrar hoş geldin!'**
  String get accountReactivated;

  /// Register screen subtitle
  ///
  /// In tr, this message translates to:
  /// **'Circuif topluluğuna katıl.'**
  String get accountRegisterSubtitle;

  /// Link from register to login
  ///
  /// In tr, this message translates to:
  /// **'Zaten hesabın var mı? Giriş yap'**
  String get accountRegisterToLogin;

  /// Snackbar when a setting could not be saved
  ///
  /// In tr, this message translates to:
  /// **'Değişiklik kaydedilemedi. {message}'**
  String accountSaveFailed(String message);

  /// Settings section
  ///
  /// In tr, this message translates to:
  /// **'Hesap'**
  String get accountSettingsSectionAccount;

  /// Settings section
  ///
  /// In tr, this message translates to:
  /// **'Tercihler'**
  String get accountSettingsSectionPreferences;

  /// Settings section
  ///
  /// In tr, this message translates to:
  /// **'Oturum'**
  String get accountSettingsSectionSession;

  /// Settings screen title
  ///
  /// In tr, this message translates to:
  /// **'Ayarlar'**
  String get accountSettingsTitle;

  /// Logout confirmation
  ///
  /// In tr, this message translates to:
  /// **'Bu cihazdaki oturumun kapatılacak.'**
  String get accountSignOutConfirm;

  /// Logout everywhere
  ///
  /// In tr, this message translates to:
  /// **'Tüm cihazlardan çıkış yap'**
  String get accountSignOutEverywhere;

  /// Logout everywhere confirmation
  ///
  /// In tr, this message translates to:
  /// **'Bu hesapla açık olan tüm oturumlar kapatılacak. Bu cihazda da yeniden giriş yapman gerekecek.'**
  String get accountSignOutEverywhereConfirm;

  /// Settings header
  ///
  /// In tr, this message translates to:
  /// **'{name} olarak giriş yaptın'**
  String accountSignedInAs(String name);

  /// Theme dark
  ///
  /// In tr, this message translates to:
  /// **'Koyu'**
  String get accountThemeDark;

  /// Theme light
  ///
  /// In tr, this message translates to:
  /// **'Açık'**
  String get accountThemeLight;

  /// Theme system
  ///
  /// In tr, this message translates to:
  /// **'Sistem'**
  String get accountThemeSystem;

  /// App settings theme
  ///
  /// In tr, this message translates to:
  /// **'Tema'**
  String get accountThemeTitle;

  /// Username helper
  ///
  /// In tr, this message translates to:
  /// **'3-30 karakter: harf, rakam, nokta ve alt çizgi.'**
  String get accountUsernameHelp;

  /// Username client validation
  ///
  /// In tr, this message translates to:
  /// **'Kullanıcı adı 3-30 karakter olmalı; yalnızca harf, rakam, nokta ve alt çizgi kullanılabilir.'**
  String get accountUsernameInvalid;

  /// Username field
  ///
  /// In tr, this message translates to:
  /// **'Kullanıcı adı'**
  String get accountUsernameLabel;

  /// Caption under a generalized location
  ///
  /// In tr, this message translates to:
  /// **'Yaklaşık konum'**
  String get captureApproximateLocation;

  /// Camera unavailable hint
  ///
  /// In tr, this message translates to:
  /// **'Kamera kullanılamıyor. Galeriden bir fotoğraf seçebilirsin.'**
  String get captureCameraFallback;

  /// Shown while the camera starts
  ///
  /// In tr, this message translates to:
  /// **'Kamera açılıyor…'**
  String get captureCameraOpening;

  /// Category label
  ///
  /// In tr, this message translates to:
  /// **'Kategori'**
  String get captureCategoryLabel;

  /// Opens the manual location picker to replace the location
  ///
  /// In tr, this message translates to:
  /// **'Konumu haritadan değiştir'**
  String get captureChangeLocation;

  /// Opens the visibility sheet
  ///
  /// In tr, this message translates to:
  /// **'Görünürlüğü değiştir'**
  String get captureChangeVisibility;

  /// Automatic verification confidence
  ///
  /// In tr, this message translates to:
  /// **'Güven: %{percent}'**
  String captureConfidence(int percent);

  /// Created at label
  ///
  /// In tr, this message translates to:
  /// **'Gönderilme zamanı'**
  String get captureCreatedAt;

  /// Delete confirmation
  ///
  /// In tr, this message translates to:
  /// **'Bu gözlemi silmek istiyor musun? Bu işlem geri alınamaz.'**
  String get captureDeleteConfirm;

  /// Snackbar after deletion
  ///
  /// In tr, this message translates to:
  /// **'Gözlem silindi.'**
  String get captureDeleted;

  /// Observation not visible
  ///
  /// In tr, this message translates to:
  /// **'Bu gözlem bulunamadı ya da görüntüleme iznin yok.'**
  String get captureDetailNotFound;

  /// Title of S09
  ///
  /// In tr, this message translates to:
  /// **'Gözlem'**
  String get captureDetailTitle;

  /// Discard the draft
  ///
  /// In tr, this message translates to:
  /// **'Vazgeç'**
  String get captureDiscard;

  /// Confirmation before discarding the draft
  ///
  /// In tr, this message translates to:
  /// **'Bu gözlem taslağı silinsin mi?'**
  String get captureDiscardConfirm;

  /// Snackbar after a successful submission
  ///
  /// In tr, this message translates to:
  /// **'Gözlemin alındı, doğrulanıyor.'**
  String get captureDone;

  /// Collapsed extras section
  ///
  /// In tr, this message translates to:
  /// **'Ek bilgiler'**
  String get captureExtrasTitle;

  /// Gallery button
  ///
  /// In tr, this message translates to:
  /// **'Galeriden seç'**
  String get captureGallery;

  /// Hint above the shutter
  ///
  /// In tr, this message translates to:
  /// **'Doğada gördüğün bir canlıyı, kayacı ya da yer şeklini fotoğrafla.'**
  String get captureIntro;

  /// Category or species rejected
  ///
  /// In tr, this message translates to:
  /// **'Seçilen kategori veya tür geçersiz.'**
  String get captureInvalidSpecies;

  /// Location status while the device position is requested
  ///
  /// In tr, this message translates to:
  /// **'Konum alınıyor…'**
  String get captureLocating;

  /// Location permission denied
  ///
  /// In tr, this message translates to:
  /// **'Konum izni verilmedi. Konumu haritadan seçebilirsin.'**
  String get captureLocationDenied;

  /// Location status with accuracy
  ///
  /// In tr, this message translates to:
  /// **'Konum alındı (±{meters} m)'**
  String captureLocationDevice(int meters);

  /// Location status without accuracy
  ///
  /// In tr, this message translates to:
  /// **'Konum alındı'**
  String get captureLocationDeviceNoAccuracy;

  /// Location status for EXIF GPS
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraftaki konum kullanılacak'**
  String get captureLocationExif;

  /// Location status for a manual pin
  ///
  /// In tr, this message translates to:
  /// **'Haritadan seçtiğin konum kullanılacak'**
  String get captureLocationManual;

  /// Location status without a location
  ///
  /// In tr, this message translates to:
  /// **'Konum seçilmedi'**
  String get captureLocationMissing;

  /// Confirms the map centre as location
  ///
  /// In tr, this message translates to:
  /// **'Bu konumu kullan'**
  String get captureLocationPickerConfirm;

  /// Help text of the picker
  ///
  /// In tr, this message translates to:
  /// **'Haritayı kaydırarak işareti gözlem yerine getir.'**
  String get captureLocationPickerHelp;

  /// Title of the manual location picker (S07a)
  ///
  /// In tr, this message translates to:
  /// **'Konumu seç'**
  String get captureLocationPickerTitle;

  /// Shown while the zoom is too low
  ///
  /// In tr, this message translates to:
  /// **'Konumu seçmek için yakınlaştır'**
  String get captureLocationPickerZoomHint;

  /// Why the capture flow needs the device location
  ///
  /// In tr, this message translates to:
  /// **'Gözlemini doğrulamak ve doğru bölgede göstermek için fotoğrafı çektiğin yerin konumu gerekir. Konum yalnızca bu gözlemle gönderilir; başkalarına ne kadarının gösterileceğini sen seçersin. İzin vermezsen konumu haritadan elle seçebilirsin.'**
  String get captureLocationRationaleBody;

  /// Continue to the system location permission prompt
  ///
  /// In tr, this message translates to:
  /// **'Devam'**
  String get captureLocationRationaleContinue;

  /// Skip the location permission; the location is picked on the map
  ///
  /// In tr, this message translates to:
  /// **'Şimdi değil'**
  String get captureLocationRationaleNotNow;

  /// Title of the sheet shown before the system location permission prompt (TASK.md P11)
  ///
  /// In tr, this message translates to:
  /// **'Neden konum?'**
  String get captureLocationRationaleTitle;

  /// Location service disabled
  ///
  /// In tr, this message translates to:
  /// **'Konum servisi kapalı. Konumu haritadan seçebilirsin.'**
  String get captureLocationServiceOff;

  /// Location section title
  ///
  /// In tr, this message translates to:
  /// **'Konum'**
  String get captureLocationTitle;

  /// Location could not be determined
  ///
  /// In tr, this message translates to:
  /// **'Konum alınamadı. Konumu haritadan seçebilirsin.'**
  String get captureLocationUnavailable;

  /// Helper below the location precision control
  ///
  /// In tr, this message translates to:
  /// **'Nadir ve endemik türlerde konum her durumda genelleştirilir.'**
  String get captureLocationVisibilityHelper;

  /// Location precision control label
  ///
  /// In tr, this message translates to:
  /// **'Konum hassasiyeti'**
  String get captureLocationVisibilityLabel;

  /// Default map tile attribution
  ///
  /// In tr, this message translates to:
  /// **'© OpenStreetMap katkıcıları'**
  String get captureMapAttribution;

  /// Overflow menu tooltip
  ///
  /// In tr, this message translates to:
  /// **'Diğer işlemler'**
  String get captureMoreActions;

  /// Filter chip without status
  ///
  /// In tr, this message translates to:
  /// **'Tümü'**
  String get captureMyObsAll;

  /// Empty own observations
  ///
  /// In tr, this message translates to:
  /// **'Henüz gözlemin yok. İlk gözlemini ekle!'**
  String get captureMyObsEmpty;

  /// Empty list for a status filter
  ///
  /// In tr, this message translates to:
  /// **'Bu durumda gözlem yok.'**
  String get captureMyObsEmptyFilter;

  /// Title of S08
  ///
  /// In tr, this message translates to:
  /// **'Gözlemlerim'**
  String get captureMyObsTitle;

  /// Action opening the own observations list
  ///
  /// In tr, this message translates to:
  /// **'Gözlemlerim'**
  String get captureMyObservations;

  /// Semantics of the non-public icon
  ///
  /// In tr, this message translates to:
  /// **'Herkese açık değil'**
  String get captureNotPublic;

  /// Note character counter
  ///
  /// In tr, this message translates to:
  /// **'{count}/2000'**
  String captureNoteCounter(int count);

  /// Note field label
  ///
  /// In tr, this message translates to:
  /// **'Not'**
  String get captureNoteLabel;

  /// Hint when the time came from the file date
  ///
  /// In tr, this message translates to:
  /// **'Fotoğrafta çekim zamanı yok; zamanı kontrol et.'**
  String get captureObservedAtCheck;

  /// Observation time in the future
  ///
  /// In tr, this message translates to:
  /// **'Tarih gelecekte olamaz.'**
  String get captureObservedAtFuture;

  /// Label of the observation time
  ///
  /// In tr, this message translates to:
  /// **'Gözlem zamanı'**
  String get captureObservedAtLabel;

  /// Opens the manual location picker
  ///
  /// In tr, this message translates to:
  /// **'Konum seç'**
  String get capturePickLocation;

  /// Step A chip of the species chosen on the species page before the photo
  ///
  /// In tr, this message translates to:
  /// **'Tür: {name}'**
  String capturePreselectedSpecies(String name);

  /// Menu item reporting another user's observation (S09)
  ///
  /// In tr, this message translates to:
  /// **'Şikayet et'**
  String get captureReportObservation;

  /// Requested vs applied location precision
  ///
  /// In tr, this message translates to:
  /// **'İstediğin: {requested}; uygulanan: {applied} (hassas tür veya tür henüz belirlenmedi)'**
  String captureRequestedLocation(String requested, String applied);

  /// Title of the review step
  ///
  /// In tr, this message translates to:
  /// **'Gözlemi gözden geçir'**
  String get captureReviewTitle;

  /// Shutter button semantics
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf çek'**
  String get captureShutter;

  /// Removes the chosen species
  ///
  /// In tr, this message translates to:
  /// **'Türü kaldır'**
  String get captureSpeciesClear;

  /// Opens the species page
  ///
  /// In tr, this message translates to:
  /// **'Tür bilgisi'**
  String get captureSpeciesInfo;

  /// All categories chip
  ///
  /// In tr, this message translates to:
  /// **'Tümü'**
  String get captureSpeciesPickerAll;

  /// No species found
  ///
  /// In tr, this message translates to:
  /// **'Sonuç bulunamadı.'**
  String get captureSpeciesPickerEmpty;

  /// Search field hint
  ///
  /// In tr, this message translates to:
  /// **'Tür adı ara'**
  String get captureSpeciesPickerSearchHint;

  /// Title of the species picker (S26)
  ///
  /// In tr, this message translates to:
  /// **'Tür seç'**
  String get captureSpeciesPickerTitle;

  /// Opens the species picker
  ///
  /// In tr, this message translates to:
  /// **'Türü biliyor musun?'**
  String get captureSpeciesQuestion;

  /// No species known
  ///
  /// In tr, this message translates to:
  /// **'Tür belirlenmedi'**
  String get captureSpeciesUnknown;

  /// Upload step 1
  ///
  /// In tr, this message translates to:
  /// **'Hazırlanıyor'**
  String get captureStagePreparing;

  /// Upload step 2
  ///
  /// In tr, this message translates to:
  /// **'Yükleme izni alınıyor'**
  String get captureStageRequesting;

  /// Upload step 4
  ///
  /// In tr, this message translates to:
  /// **'Gözlem kaydediliyor'**
  String get captureStageSaving;

  /// Upload step 3 with progress
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf yükleniyor %{percent}'**
  String captureStageUploading(int percent);

  /// Owner text for expert review
  ///
  /// In tr, this message translates to:
  /// **'Otomatik doğrulama kesin karar veremedi; bir uzman inceleyecek. Sonuç bildirim olarak gelecek.'**
  String get captureStatusExpertReviewText;

  /// Owner text for pending
  ///
  /// In tr, this message translates to:
  /// **'Gözlemin doğrulama sırasında.'**
  String get captureStatusPendingText;

  /// Owner text for processing
  ///
  /// In tr, this message translates to:
  /// **'Fotoğrafın inceleniyor: kopya kontrolü, tür tanıma, bölge uyumu ve dış referans.'**
  String get captureStatusProcessingText;

  /// Owner text for rejected
  ///
  /// In tr, this message translates to:
  /// **'Gözlemin reddedildi: {reason}.'**
  String captureStatusRejectedText(String reason);

  /// Polling stopped after 10 minutes
  ///
  /// In tr, this message translates to:
  /// **'Doğrulama beklenenden uzun sürüyor; sonuç bildirim olarak gelecek.'**
  String get captureStatusSlow;

  /// Owner text for verified
  ///
  /// In tr, this message translates to:
  /// **'Doğrulandı! Keşif ajandana eklendi.'**
  String get captureStatusVerifiedText;

  /// Submit the observation
  ///
  /// In tr, this message translates to:
  /// **'Gönder'**
  String get captureSubmit;

  /// Species name suggested by the owner
  ///
  /// In tr, this message translates to:
  /// **'{name} (önerin)'**
  String captureSuggestedName(String name);

  /// First timeline step
  ///
  /// In tr, this message translates to:
  /// **'Gönderildi'**
  String get captureTimelineSubmitted;

  /// Title of the capture tab (S07)
  ///
  /// In tr, this message translates to:
  /// **'Gözlem ekle'**
  String get captureTitle;

  /// Photo cannot be uploaded
  ///
  /// In tr, this message translates to:
  /// **'Bu fotoğraf yüklenemiyor (JPEG, PNG, WebP veya HEIC, en fazla 15 MB).'**
  String get captureUnsupportedPhoto;

  /// Verified at label
  ///
  /// In tr, this message translates to:
  /// **'Doğrulanma zamanı'**
  String get captureVerifiedAt;

  /// Content visibility control label
  ///
  /// In tr, this message translates to:
  /// **'Kimler görebilir?'**
  String get captureVisibilityLabel;

  /// Visibility label
  ///
  /// In tr, this message translates to:
  /// **'Görünürlük'**
  String get captureVisibilityTitle;

  /// Snackbar after a visibility change
  ///
  /// In tr, this message translates to:
  /// **'Görünürlük güncellendi.'**
  String get captureVisibilityUpdated;

  /// Zoom in button
  ///
  /// In tr, this message translates to:
  /// **'Yakınlaştır'**
  String get captureZoomIn;

  /// Zoom out button
  ///
  /// In tr, this message translates to:
  /// **'Uzaklaştır'**
  String get captureZoomOut;

  /// Shown instead of a user that is not available
  ///
  /// In tr, this message translates to:
  /// **'Anonim kullanıcı'**
  String get commonAnonymousUser;

  /// Application name shown on splash and auth screens
  ///
  /// In tr, this message translates to:
  /// **'Circuif'**
  String get commonAppName;

  /// Accessibility label of an avatar
  ///
  /// In tr, this message translates to:
  /// **'{name} profil fotoğrafı'**
  String commonAvatarSemantics(String name);

  /// Generic back button
  ///
  /// In tr, this message translates to:
  /// **'Geri'**
  String get commonBack;

  /// Generic cancel button
  ///
  /// In tr, this message translates to:
  /// **'İptal'**
  String get commonCancel;

  /// Accessibility label of the capture tab
  ///
  /// In tr, this message translates to:
  /// **'Gözlem ekle'**
  String get commonCaptureSemantics;

  /// Title of the capture tab root
  ///
  /// In tr, this message translates to:
  /// **'Gözlem ekle'**
  String get commonCaptureTitle;

  /// Counter under text fields with a length limit
  ///
  /// In tr, this message translates to:
  /// **'{count} karakter kaldı'**
  String commonCharactersLeft(int count);

  /// Generic close button
  ///
  /// In tr, this message translates to:
  /// **'Kapat'**
  String get commonClose;

  /// Message of the configuration error screen
  ///
  /// In tr, this message translates to:
  /// **'Sunucu adresi geçerli değil. Uygulamayı doğru sunucu adresiyle yeniden derle.'**
  String get commonConfigErrorMessage;

  /// Title of the configuration error screen
  ///
  /// In tr, this message translates to:
  /// **'Uygulama yapılandırması hatalı'**
  String get commonConfigErrorTitle;

  /// Default title of confirmation dialogs
  ///
  /// In tr, this message translates to:
  /// **'Emin misin?'**
  String get commonConfirmTitle;

  /// Generic continue button
  ///
  /// In tr, this message translates to:
  /// **'Devam et'**
  String get commonContinue;

  /// Generic delete button
  ///
  /// In tr, this message translates to:
  /// **'Sil'**
  String get commonDelete;

  /// Tooltip of a button that dismisses a banner
  ///
  /// In tr, this message translates to:
  /// **'Kapat'**
  String get commonDismiss;

  /// Generic edit button
  ///
  /// In tr, this message translates to:
  /// **'Düzenle'**
  String get commonEdit;

  /// Label of e-mail fields
  ///
  /// In tr, this message translates to:
  /// **'E-posta'**
  String get commonEmailLabel;

  /// Default message of empty states
  ///
  /// In tr, this message translates to:
  /// **'İçerik eklendiğinde burada görünecek.'**
  String get commonEmptyMessage;

  /// Default title of empty states
  ///
  /// In tr, this message translates to:
  /// **'Burada henüz bir şey yok'**
  String get commonEmptyTitle;

  /// Shown below the last item of a list
  ///
  /// In tr, this message translates to:
  /// **'Hepsi bu kadar'**
  String get commonEndOfList;

  /// Chip for endemic species
  ///
  /// In tr, this message translates to:
  /// **'Endemik'**
  String get commonEndemic;

  /// Inline error row when the next page of a list fails
  ///
  /// In tr, this message translates to:
  /// **'Devamı yüklenemedi.'**
  String get commonErrorLoadMore;

  /// Title of the full-screen error state
  ///
  /// In tr, this message translates to:
  /// **'Bir sorun oluştu'**
  String get commonErrorTitle;

  /// Title of the feed tab root
  ///
  /// In tr, this message translates to:
  /// **'Akış'**
  String get commonFeedTitle;

  /// Button that returns to the feed
  ///
  /// In tr, this message translates to:
  /// **'Ana sayfaya dön'**
  String get commonGoHome;

  /// Tooltip of the password visibility toggle (visible state)
  ///
  /// In tr, this message translates to:
  /// **'Şifreyi gizle'**
  String get commonHidePassword;

  /// Accessibility label of loading indicators
  ///
  /// In tr, this message translates to:
  /// **'Yükleniyor…'**
  String get commonLoading;

  /// Accessibility label of the next-page loading row
  ///
  /// In tr, this message translates to:
  /// **'Daha fazlası yükleniyor…'**
  String get commonLoadingMore;

  /// Title of the login screen
  ///
  /// In tr, this message translates to:
  /// **'Giriş yap'**
  String get commonLoginTitle;

  /// Title of the map tab root
  ///
  /// In tr, this message translates to:
  /// **'Harita'**
  String get commonMapTitle;

  /// Title of the messages tab root
  ///
  /// In tr, this message translates to:
  /// **'Mesajlar'**
  String get commonMessagesTitle;

  /// Tooltip of the notification bell in the feed and map app bars
  ///
  /// In tr, this message translates to:
  /// **'Bildirimler'**
  String get commonNavNotifications;

  /// Tooltip of the encyclopedia action in the feed and map app bars
  ///
  /// In tr, this message translates to:
  /// **'Tür ansiklopedisi'**
  String get commonNavSpecies;

  /// Generic no answer
  ///
  /// In tr, this message translates to:
  /// **'Hayır'**
  String get commonNo;

  /// Title of the screen for unknown routes
  ///
  /// In tr, this message translates to:
  /// **'Sayfa bulunamadı'**
  String get commonNotFoundTitle;

  /// Banner shown when a refresh fails after data was loaded
  ///
  /// In tr, this message translates to:
  /// **'Çevrimdışısın. Gösterilen bilgiler güncel olmayabilir.'**
  String get commonOfflineBanner;

  /// Generic confirm button
  ///
  /// In tr, this message translates to:
  /// **'Tamam'**
  String get commonOk;

  /// Label of password fields
  ///
  /// In tr, this message translates to:
  /// **'Şifre'**
  String get commonPasswordLabel;

  /// Placeholder while a photo has no URL yet
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf hazırlanıyor'**
  String get commonPhotoProcessing;

  /// Placeholder when a photo fails to load
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf yüklenemedi'**
  String get commonPhotoUnavailable;

  /// Title of the own profile tab root
  ///
  /// In tr, this message translates to:
  /// **'Profil'**
  String get commonProfileTitle;

  /// Chip for protected species
  ///
  /// In tr, this message translates to:
  /// **'Koruma altında'**
  String get commonProtected;

  /// Accessibility hint of refreshable lists
  ///
  /// In tr, this message translates to:
  /// **'Yenilemek için aşağı çek'**
  String get commonPullToRefresh;

  /// Title of the register screen
  ///
  /// In tr, this message translates to:
  /// **'Kayıt ol'**
  String get commonRegisterTitle;

  /// Retry button of error states
  ///
  /// In tr, this message translates to:
  /// **'Tekrar dene'**
  String get commonRetry;

  /// Generic save button
  ///
  /// In tr, this message translates to:
  /// **'Kaydet'**
  String get commonSave;

  /// Generic send button
  ///
  /// In tr, this message translates to:
  /// **'Gönder'**
  String get commonSend;

  /// Expands truncated content
  ///
  /// In tr, this message translates to:
  /// **'Daha fazla göster'**
  String get commonShowMore;

  /// Tooltip of the password visibility toggle (hidden state)
  ///
  /// In tr, this message translates to:
  /// **'Şifreyi göster'**
  String get commonShowPassword;

  /// Generic sign-in failure
  ///
  /// In tr, this message translates to:
  /// **'Giriş yapılamadı. Bilgilerini kontrol edip tekrar dene.'**
  String get commonSignInFailed;

  /// Signs the user out on this device
  ///
  /// In tr, this message translates to:
  /// **'Çıkış yap'**
  String get commonSignOut;

  /// Splash screen text while the session is restored
  ///
  /// In tr, this message translates to:
  /// **'Oturumun açılıyor…'**
  String get commonSplashRestoring;

  /// Bottom navigation tab: capture
  ///
  /// In tr, this message translates to:
  /// **'Ekle'**
  String get commonTabCapture;

  /// Bottom navigation tab: feed
  ///
  /// In tr, this message translates to:
  /// **'Akış'**
  String get commonTabFeed;

  /// Bottom navigation tab: map
  ///
  /// In tr, this message translates to:
  /// **'Harita'**
  String get commonTabMap;

  /// Bottom navigation tab: messages
  ///
  /// In tr, this message translates to:
  /// **'Mesajlar'**
  String get commonTabMessages;

  /// Bottom navigation tab: profile
  ///
  /// In tr, this message translates to:
  /// **'Profil'**
  String get commonTabProfile;

  /// Relative time in days
  ///
  /// In tr, this message translates to:
  /// **'{days} gün önce'**
  String commonTimeDaysAgo(int days);

  /// Relative time in hours
  ///
  /// In tr, this message translates to:
  /// **'{hours} sa önce'**
  String commonTimeHoursAgo(int hours);

  /// Relative time under one minute
  ///
  /// In tr, this message translates to:
  /// **'az önce'**
  String get commonTimeJustNow;

  /// Relative time in minutes
  ///
  /// In tr, this message translates to:
  /// **'{minutes} dk önce'**
  String commonTimeMinutesAgo(int minutes);

  /// Accessibility label of an unread count badge
  ///
  /// In tr, this message translates to:
  /// **'{count} okunmamış'**
  String commonUnreadBadgeSemantics(int count);

  /// Generic yes answer
  ///
  /// In tr, this message translates to:
  /// **'Evet'**
  String get commonYes;

  /// Shown on login after freeze or delete
  ///
  /// In tr, this message translates to:
  /// **'Hesabın bu cihazda kapatıldı.'**
  String get coreAccountClosed;

  /// Configuration error
  ///
  /// In tr, this message translates to:
  /// **'Yayın sürümünde yalnızca https sunucu adresi kullanılabilir.'**
  String get coreConfigInsecureBaseUrl;

  /// Configuration error
  ///
  /// In tr, this message translates to:
  /// **'Sunucu adresi geçersiz. Adres yalnızca şema, alan adı ve bağlantı noktasından oluşmalı.'**
  String get coreConfigMalformedBaseUrl;

  /// Configuration error
  ///
  /// In tr, this message translates to:
  /// **'Sunucu adresi ayarlanmamış. Uygulamayı CIRCUIF_API_BASE_URL ile yeniden derle.'**
  String get coreConfigMissingBaseUrl;

  /// Neutral chip for a null user
  ///
  /// In tr, this message translates to:
  /// **'Kullanıcı'**
  String get coreDeletedUser;

  /// 403 account_banned
  ///
  /// In tr, this message translates to:
  /// **'Hesabın topluluk kurallarını ihlal ettiği için kapatıldı.'**
  String get coreErrorAccountBanned;

  /// 403 account_frozen
  ///
  /// In tr, this message translates to:
  /// **'Hesabın dondurulmuş. Yeniden etkinleştirerek giriş yapabilirsin.'**
  String get coreErrorAccountFrozen;

  /// Camera permission denied
  ///
  /// In tr, this message translates to:
  /// **'Kamera izni verilmedi. Ayarlardan izin verebilirsin.'**
  String get coreErrorCameraPermission;

  /// Camera could not be opened
  ///
  /// In tr, this message translates to:
  /// **'Kamera açılamadı.'**
  String get coreErrorCameraUnavailable;

  /// Request cancelled
  ///
  /// In tr, this message translates to:
  /// **'İşlem iptal edildi.'**
  String get coreErrorCancelled;

  /// 422 content_rejected
  ///
  /// In tr, this message translates to:
  /// **'Bu içerik topluluk kurallarına uymuyor.'**
  String get coreErrorContentRejected;

  /// 409 email_taken
  ///
  /// In tr, this message translates to:
  /// **'Bu e-posta adresiyle zaten bir hesap var. Giriş yapmayı dene.'**
  String get coreErrorEmailTaken;

  /// 403 permission_denied
  ///
  /// In tr, this message translates to:
  /// **'Bu işlem için yetkin yok.'**
  String get coreErrorForbidden;

  /// Any other code
  ///
  /// In tr, this message translates to:
  /// **'İşlem tamamlanamadı.'**
  String get coreErrorGeneric;

  /// 401 invalid_credentials
  ///
  /// In tr, this message translates to:
  /// **'E-posta veya şifre hatalı.'**
  String get coreErrorInvalidCredentials;

  /// 422 invalid_email
  ///
  /// In tr, this message translates to:
  /// **'Geçerli bir e-posta adresi gir.'**
  String get coreErrorInvalidEmail;

  /// 422 request_validation_failed
  ///
  /// In tr, this message translates to:
  /// **'Gönderilen bilgiler geçersiz.'**
  String get coreErrorInvalidInput;

  /// 422 invalid_observed_at
  ///
  /// In tr, this message translates to:
  /// **'Gözlem zamanı geçersiz.'**
  String get coreErrorInvalidObservedAt;

  /// 403 invalid_password
  ///
  /// In tr, this message translates to:
  /// **'Şifre yanlış.'**
  String get coreErrorInvalidPassword;

  /// 422 invalid_search_query
  ///
  /// In tr, this message translates to:
  /// **'Aramak için en az 2 harf veya rakam yaz.'**
  String get coreErrorInvalidSearchQuery;

  /// 409 media_already_used
  ///
  /// In tr, this message translates to:
  /// **'Bu fotoğraf zaten kullanıldı; yeniden yükleniyor.'**
  String get coreErrorMediaAlreadyUsed;

  /// No connection
  ///
  /// In tr, this message translates to:
  /// **'Bağlantı kurulamadı. İnternet bağlantını kontrol edip tekrar dene.'**
  String get coreErrorNetwork;

  /// 404
  ///
  /// In tr, this message translates to:
  /// **'Aradığın içerik bulunamadı.'**
  String get coreErrorNotFound;

  /// 404 observation_not_found
  ///
  /// In tr, this message translates to:
  /// **'Gözlem bulunamadı veya artık görünmüyor.'**
  String get coreErrorObservationNotFound;

  /// 429 with countdown
  ///
  /// In tr, this message translates to:
  /// **'Çok fazla istek gönderildi. {seconds} saniye sonra tekrar dene.'**
  String coreErrorRateLimited(int seconds);

  /// 429 with a wait of 2 hours or more (daily limits)
  ///
  /// In tr, this message translates to:
  /// **'Çok fazla istek gönderildi. {hours} saat sonra tekrar dene.'**
  String coreErrorRateLimitedHours(int hours);

  /// 429 with a wait of 2 minutes up to 2 hours
  ///
  /// In tr, this message translates to:
  /// **'Çok fazla istek gönderildi. {minutes} dakika sonra tekrar dene.'**
  String coreErrorRateLimitedMinutes(int minutes);

  /// 500/502/503/504
  ///
  /// In tr, this message translates to:
  /// **'Beklenmeyen bir sorun oluştu. Lütfen biraz sonra tekrar dene.'**
  String get coreErrorServer;

  /// 404 species_not_found
  ///
  /// In tr, this message translates to:
  /// **'Tür bulunamadı.'**
  String get coreErrorSpeciesNotFound;

  /// invalid_cursor or feed_expired
  ///
  /// In tr, this message translates to:
  /// **'Liste değişti; baştan yükleniyor.'**
  String get coreErrorStaleList;

  /// Timeout
  ///
  /// In tr, this message translates to:
  /// **'Sunucu yanıt vermedi. Lütfen tekrar dene.'**
  String get coreErrorTimeout;

  /// 422 unknown_species or species_category_mismatch
  ///
  /// In tr, this message translates to:
  /// **'Seçilen tür artık kullanılamıyor.'**
  String get coreErrorUnknownSpecies;

  /// 422 unsupported_content_type or invalid_image
  ///
  /// In tr, this message translates to:
  /// **'Bu fotoğraf biçimi desteklenmiyor.'**
  String get coreErrorUnsupportedImage;

  /// Storage POST failed
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf yüklenemedi. Lütfen tekrar dene.'**
  String get coreErrorUploadFailed;

  /// 422 upload_too_large
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf çok büyük.'**
  String get coreErrorUploadTooLarge;

  /// 404 user_not_found
  ///
  /// In tr, this message translates to:
  /// **'Kullanıcı bulunamadı.'**
  String get coreErrorUserNotFound;

  /// 409 username_taken
  ///
  /// In tr, this message translates to:
  /// **'Bu kullanıcı adı alınmış.'**
  String get coreErrorUsernameTaken;

  /// 422 weak_password
  ///
  /// In tr, this message translates to:
  /// **'Şifre yeterince güçlü değil.'**
  String get coreErrorWeakPassword;

  /// LocationVisibility exact
  ///
  /// In tr, this message translates to:
  /// **'Tam konum'**
  String get coreLocationExact;

  /// LocationVisibility generalized
  ///
  /// In tr, this message translates to:
  /// **'Yaklaşık konum'**
  String get coreLocationGeneralized;

  /// Shown instead of a map for hidden locations
  ///
  /// In tr, this message translates to:
  /// **'Konum gizli'**
  String get coreLocationHidden;

  /// LocationVisibility hidden as a choice
  ///
  /// In tr, this message translates to:
  /// **'Konumu gizle'**
  String get coreLocationHide;

  /// LocationSource device_gps
  ///
  /// In tr, this message translates to:
  /// **'Cihaz konumundan'**
  String get coreLocationSourceDevice;

  /// LocationSource exif
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraftan'**
  String get coreLocationSourceExif;

  /// LocationSource manual
  ///
  /// In tr, this message translates to:
  /// **'Haritadan seçildi'**
  String get coreLocationSourceManual;

  /// RejectionReason duplicate
  ///
  /// In tr, this message translates to:
  /// **'Kopya fotoğraf'**
  String get coreRejectionDuplicate;

  /// RejectionReason inappropriate
  ///
  /// In tr, this message translates to:
  /// **'Uygunsuz içerik'**
  String get coreRejectionInappropriate;

  /// RejectionReason low_quality
  ///
  /// In tr, this message translates to:
  /// **'Düşük fotoğraf kalitesi'**
  String get coreRejectionLowQuality;

  /// RejectionReason misidentified
  ///
  /// In tr, this message translates to:
  /// **'Yanlış tanımlama'**
  String get coreRejectionMisidentified;

  /// RejectionReason not_nature
  ///
  /// In tr, this message translates to:
  /// **'Doğa gözlemi değil'**
  String get coreRejectionNotNature;

  /// RejectionReason other
  ///
  /// In tr, this message translates to:
  /// **'Diğer'**
  String get coreRejectionOther;

  /// RejectionReason out_of_range
  ///
  /// In tr, this message translates to:
  /// **'Türün yayılış alanı dışında'**
  String get coreRejectionOutOfRange;

  /// UserRole expert chip
  ///
  /// In tr, this message translates to:
  /// **'Uzman'**
  String get coreRoleExpert;

  /// UserRole moderator chip
  ///
  /// In tr, this message translates to:
  /// **'Moderatör'**
  String get coreRoleModerator;

  /// Shown on login after a forced logout
  ///
  /// In tr, this message translates to:
  /// **'Oturumun sona erdi. Lütfen tekrar giriş yap.'**
  String get coreSessionEnded;

  /// Shown on login after refresh token reuse
  ///
  /// In tr, this message translates to:
  /// **'Güvenlik nedeniyle oturumun kapatıldı. Lütfen tekrar giriş yap.'**
  String get coreSessionEndedSecurity;

  /// ObservationStatus expert_review
  ///
  /// In tr, this message translates to:
  /// **'Uzman incelemesinde'**
  String get coreStatusExpertReview;

  /// ObservationStatus pending
  ///
  /// In tr, this message translates to:
  /// **'Sırada'**
  String get coreStatusPending;

  /// ObservationStatus processing
  ///
  /// In tr, this message translates to:
  /// **'İnceleniyor'**
  String get coreStatusProcessing;

  /// ObservationStatus rejected
  ///
  /// In tr, this message translates to:
  /// **'Reddedildi'**
  String get coreStatusRejected;

  /// ObservationStatus verified
  ///
  /// In tr, this message translates to:
  /// **'Doğrulandı'**
  String get coreStatusVerified;

  /// Unknown enum value
  ///
  /// In tr, this message translates to:
  /// **'Bilinmiyor'**
  String get coreUnknownValue;

  /// VerificationMethod automatic
  ///
  /// In tr, this message translates to:
  /// **'Otomatik doğrulama'**
  String get coreVerificationAutomatic;

  /// VerificationMethod community
  ///
  /// In tr, this message translates to:
  /// **'Topluluk onayı'**
  String get coreVerificationCommunity;

  /// VerificationMethod expert
  ///
  /// In tr, this message translates to:
  /// **'Uzman onayı'**
  String get coreVerificationExpert;

  /// ContentVisibility followers
  ///
  /// In tr, this message translates to:
  /// **'Takipçiler'**
  String get coreVisibilityFollowers;

  /// ContentVisibility private
  ///
  /// In tr, this message translates to:
  /// **'Yalnızca ben'**
  String get coreVisibilityPrivate;

  /// ContentVisibility public
  ///
  /// In tr, this message translates to:
  /// **'Herkese açık'**
  String get coreVisibilityPublic;

  /// weak_password issue contains_email
  ///
  /// In tr, this message translates to:
  /// **'Şifre e-posta adresinin bir bölümünü içeremez.'**
  String get coreWeakPasswordContainsEmail;

  /// weak_password issue repetitive
  ///
  /// In tr, this message translates to:
  /// **'Şifre aynı karakterin tekrarından oluşamaz.'**
  String get coreWeakPasswordRepetitive;

  /// weak_password issue sequential
  ///
  /// In tr, this message translates to:
  /// **'Şifre ardışık karakterlerden oluşamaz.'**
  String get coreWeakPasswordSequential;

  /// weak_password issue too_common
  ///
  /// In tr, this message translates to:
  /// **'Bu şifre çok yaygın; daha özgün bir şifre seç.'**
  String get coreWeakPasswordTooCommon;

  /// weak_password issue too_long
  ///
  /// In tr, this message translates to:
  /// **'Şifre en fazla 256 karakter olabilir.'**
  String get coreWeakPasswordTooLong;

  /// weak_password issue too_short
  ///
  /// In tr, this message translates to:
  /// **'Şifre en az 10 karakter olmalı.'**
  String get coreWeakPasswordTooShort;

  /// Bookmark button
  ///
  /// In tr, this message translates to:
  /// **'Kaydet'**
  String get feedBookmark;

  /// Snackbar after bookmarking
  ///
  /// In tr, this message translates to:
  /// **'Kaydedilenlere eklendi.'**
  String get feedBookmarked;

  /// Cancels replying
  ///
  /// In tr, this message translates to:
  /// **'Yanıtı iptal et'**
  String get feedCancelReply;

  /// Snackbar after deleting a comment
  ///
  /// In tr, this message translates to:
  /// **'Yorum silindi.'**
  String get feedCommentDeleted;

  /// Snackbar for a held comment
  ///
  /// In tr, this message translates to:
  /// **'Yorumun inceleniyor; onaylanınca herkes görebilecek.'**
  String get feedCommentHeld;

  /// Comment field hint
  ///
  /// In tr, this message translates to:
  /// **'Yorum yaz…'**
  String get feedCommentHint;

  /// Comments button on a post card
  ///
  /// In tr, this message translates to:
  /// **'Yorumlar'**
  String get feedCommentsButton;

  /// No comments yet
  ///
  /// In tr, this message translates to:
  /// **'Henüz yorum yok. İlk yorumu sen yaz.'**
  String get feedCommentsEmpty;

  /// Comments section title
  ///
  /// In tr, this message translates to:
  /// **'Yorumlar'**
  String get feedCommentsTitle;

  /// Adds a photo from the gallery
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf ekle'**
  String get feedComposeAddPhoto;

  /// Note text field label
  ///
  /// In tr, this message translates to:
  /// **'Ne paylaşmak istersin?'**
  String get feedComposeBodyLabel;

  /// Photo caption field label
  ///
  /// In tr, this message translates to:
  /// **'Açıklama (isteğe bağlı)'**
  String get feedComposeCaptionLabel;

  /// 422 invalid_post
  ///
  /// In tr, this message translates to:
  /// **'Gönderi geçersiz. Not için metin, fotoğraf gönderisi için 1-4 fotoğraf gerekir.'**
  String get feedComposeInvalidPost;

  /// Validation: photo post without photos
  ///
  /// In tr, this message translates to:
  /// **'En az bir fotoğraf ekle.'**
  String get feedComposeNeedPhoto;

  /// Validation: empty note
  ///
  /// In tr, this message translates to:
  /// **'Bir metin yaz.'**
  String get feedComposeNeedText;

  /// Note post kind
  ///
  /// In tr, this message translates to:
  /// **'Not'**
  String get feedComposeNote;

  /// Photo post kind
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf'**
  String get feedComposePhoto;

  /// Photo limit hint
  ///
  /// In tr, this message translates to:
  /// **'En fazla 4 fotoğraf ekleyebilirsin.'**
  String get feedComposePhotoLimit;

  /// Snackbar after publishing
  ///
  /// In tr, this message translates to:
  /// **'Gönderin paylaşıldı.'**
  String get feedComposePublished;

  /// Removes a picked photo
  ///
  /// In tr, this message translates to:
  /// **'Fotoğrafı kaldır'**
  String get feedComposeRemovePhoto;

  /// Publish button
  ///
  /// In tr, this message translates to:
  /// **'Paylaş'**
  String get feedComposeSubmit;

  /// Compose screen title
  ///
  /// In tr, this message translates to:
  /// **'Yeni gönderi'**
  String get feedComposeTitle;

  /// Feed app bar button to create a post
  ///
  /// In tr, this message translates to:
  /// **'Gönderi paylaş'**
  String get feedComposeTooltip;

  /// Upload progress
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraflar yükleniyor ({done}/{total})'**
  String feedComposeUploading(int done, int total);

  /// Visibility selector label
  ///
  /// In tr, this message translates to:
  /// **'Kimler görebilir?'**
  String get feedComposeVisibility;

  /// Delete comment dialog message
  ///
  /// In tr, this message translates to:
  /// **'Bu yorum kalıcı olarak silinecek.'**
  String get feedDeleteCommentMessage;

  /// Delete comment dialog title
  ///
  /// In tr, this message translates to:
  /// **'Yorum silinsin mi?'**
  String get feedDeleteCommentTitle;

  /// Delete post dialog message
  ///
  /// In tr, this message translates to:
  /// **'Gönderi ve yorumları kalıcı olarak silinecek.'**
  String get feedDeletePostMessage;

  /// Delete post dialog title
  ///
  /// In tr, this message translates to:
  /// **'Gönderi silinsin mi?'**
  String get feedDeletePostTitle;

  /// Edit without changes
  ///
  /// In tr, this message translates to:
  /// **'Değiştirilecek bir şey yok.'**
  String get feedEditNoChanges;

  /// Snackbar after editing
  ///
  /// In tr, this message translates to:
  /// **'Değişiklikler kaydedildi.'**
  String get feedEditSaved;

  /// Edit post screen title
  ///
  /// In tr, this message translates to:
  /// **'Gönderiyi düzenle'**
  String get feedEditTitle;

  /// Marker of an edited post
  ///
  /// In tr, this message translates to:
  /// **'düzenlendi'**
  String get feedEdited;

  /// Empty explore feed message
  ///
  /// In tr, this message translates to:
  /// **'Şimdilik paylaşılan bir gözlem yok.'**
  String get feedEmptyExplore;

  /// Empty explore feed title
  ///
  /// In tr, this message translates to:
  /// **'Keşfedilecek bir şey yok'**
  String get feedEmptyExploreTitle;

  /// Empty home feed message
  ///
  /// In tr, this message translates to:
  /// **'Henüz akışında bir şey yok. İlk gözlemini ekle ya da Keşfet sekmesine göz at.'**
  String get feedEmptyHome;

  /// Empty home feed button to capture
  ///
  /// In tr, this message translates to:
  /// **'Gözlem ekle'**
  String get feedEmptyHomeAction;

  /// Empty home feed title
  ///
  /// In tr, this message translates to:
  /// **'Akışın henüz boş'**
  String get feedEmptyHomeTitle;

  /// Explanation of a held post
  ///
  /// In tr, this message translates to:
  /// **'Gönderin inceleniyor; onaylanınca herkes görebilecek.'**
  String get feedHeldInfo;

  /// Label of a post held for moderation (author only)
  ///
  /// In tr, this message translates to:
  /// **'İncelemede'**
  String get feedHeldLabel;

  /// Collapses replies
  ///
  /// In tr, this message translates to:
  /// **'Yanıtları gizle'**
  String get feedHideReplies;

  /// 422 invalid_parent
  ///
  /// In tr, this message translates to:
  /// **'Bu yoruma yanıt verilemiyor.'**
  String get feedInvalidParent;

  /// Like button
  ///
  /// In tr, this message translates to:
  /// **'Beğen'**
  String get feedLike;

  /// Observation date on cards
  ///
  /// In tr, this message translates to:
  /// **'Gözlem: {date}'**
  String feedObservedOn(String date);

  /// Semantics of the observation photo
  ///
  /// In tr, this message translates to:
  /// **'Gözlemi aç'**
  String get feedOpenObservation;

  /// Photo position indicator
  ///
  /// In tr, this message translates to:
  /// **'{index}/{count}'**
  String feedPhotoPosition(int index, int count);

  /// Snackbar after deleting a post
  ///
  /// In tr, this message translates to:
  /// **'Gönderi silindi.'**
  String get feedPostDeleted;

  /// A post or comment answered 404
  ///
  /// In tr, this message translates to:
  /// **'Bu içerik artık mevcut değil.'**
  String get feedPostGone;

  /// Overflow menu of an own post
  ///
  /// In tr, this message translates to:
  /// **'Gönderi seçenekleri'**
  String get feedPostMenu;

  /// Post detail title
  ///
  /// In tr, this message translates to:
  /// **'Gönderi'**
  String get feedPostTitle;

  /// Feed error text after a 429 wait has run out; the retry button is enabled again
  ///
  /// In tr, this message translates to:
  /// **'Bekleme süresi doldu. Şimdi tekrar deneyebilirsin.'**
  String get feedRateLimitEnded;

  /// Expands a long post text
  ///
  /// In tr, this message translates to:
  /// **'Devamı'**
  String get feedReadMore;

  /// Snackbar after the feed snapshot expired
  ///
  /// In tr, this message translates to:
  /// **'Akış yenilendi'**
  String get feedRefreshed;

  /// Label of a post removed by moderators (author only)
  ///
  /// In tr, this message translates to:
  /// **'Kaldırıldı'**
  String get feedRemovedLabel;

  /// Removed post without a reason
  ///
  /// In tr, this message translates to:
  /// **'Bu gönderi moderatörler tarafından kaldırıldı.'**
  String get feedRemovedNoReason;

  /// Moderation reason of a removed post
  ///
  /// In tr, this message translates to:
  /// **'Bu gönderi kaldırıldı: {reason}'**
  String feedRemovedReason(String reason);

  /// Reply action on a top-level comment
  ///
  /// In tr, this message translates to:
  /// **'Yanıtla'**
  String get feedReply;

  /// Reply field hint
  ///
  /// In tr, this message translates to:
  /// **'Yanıt yaz…'**
  String get feedReplyHint;

  /// Reply target banner
  ///
  /// In tr, this message translates to:
  /// **'{name} kişisine yanıt veriyorsun'**
  String feedReplyingTo(String name);

  /// Action reporting another user's comment
  ///
  /// In tr, this message translates to:
  /// **'Şikayet et'**
  String get feedReportComment;

  /// Menu item reporting another user's post
  ///
  /// In tr, this message translates to:
  /// **'Şikayet et'**
  String get feedReportPost;

  /// Saved filter: all
  ///
  /// In tr, this message translates to:
  /// **'Tümü'**
  String get feedSavedAll;

  /// Empty saved list message
  ///
  /// In tr, this message translates to:
  /// **'Beğendiğin gönderileri ve türleri kaydet, burada bulursun.'**
  String get feedSavedEmpty;

  /// Empty saved list title
  ///
  /// In tr, this message translates to:
  /// **'Kaydedilen bir şey yok'**
  String get feedSavedEmptyTitle;

  /// Saved filter: posts
  ///
  /// In tr, this message translates to:
  /// **'Gönderiler'**
  String get feedSavedPosts;

  /// Removes a saved item
  ///
  /// In tr, this message translates to:
  /// **'Kaldır'**
  String get feedSavedRemove;

  /// Snackbar after removing a saved item
  ///
  /// In tr, this message translates to:
  /// **'Kaydedilenlerden çıkarıldı.'**
  String get feedSavedRemoved;

  /// Saved filter: species
  ///
  /// In tr, this message translates to:
  /// **'Türler'**
  String get feedSavedSpecies;

  /// Saved items screen title
  ///
  /// In tr, this message translates to:
  /// **'Kaydedilenler'**
  String get feedSavedTitle;

  /// Feed app bar button to saved items
  ///
  /// In tr, this message translates to:
  /// **'Kaydedilenler'**
  String get feedSavedTooltip;

  /// Saved post no longer visible
  ///
  /// In tr, this message translates to:
  /// **'Bu içerik artık görüntülenemiyor.'**
  String get feedSavedUnavailable;

  /// Expands replies
  ///
  /// In tr, this message translates to:
  /// **'Yanıtları göster ({count})'**
  String feedShowReplies(int count);

  /// Explore feed tab
  ///
  /// In tr, this message translates to:
  /// **'Keşfet'**
  String get feedTabExplore;

  /// Home feed tab
  ///
  /// In tr, this message translates to:
  /// **'Senin için'**
  String get feedTabHome;

  /// Remove bookmark button
  ///
  /// In tr, this message translates to:
  /// **'Kaydedilenlerden çıkar'**
  String get feedUnbookmark;

  /// Unlike button
  ///
  /// In tr, this message translates to:
  /// **'Beğeniyi geri al'**
  String get feedUnlike;

  /// Contest without category restriction
  ///
  /// In tr, this message translates to:
  /// **'Tüm kategoriler'**
  String get hubAllCategories;

  /// Announcement kind contest
  ///
  /// In tr, this message translates to:
  /// **'Yarışma'**
  String get hubAnnouncementKindContest;

  /// Announcement kind event
  ///
  /// In tr, this message translates to:
  /// **'Etkinlik'**
  String get hubAnnouncementKindEvent;

  /// Announcement kind maintenance
  ///
  /// In tr, this message translates to:
  /// **'Bakım'**
  String get hubAnnouncementKindMaintenance;

  /// Unknown announcement kind
  ///
  /// In tr, this message translates to:
  /// **'Duyuru'**
  String get hubAnnouncementKindOther;

  /// Announcement kind system
  ///
  /// In tr, this message translates to:
  /// **'Sistem'**
  String get hubAnnouncementKindSystem;

  /// 404 announcement_not_found
  ///
  /// In tr, this message translates to:
  /// **'Duyuru bulunamadı.'**
  String get hubAnnouncementNotFound;

  /// Title of the announcement detail screen
  ///
  /// In tr, this message translates to:
  /// **'Duyuru'**
  String get hubAnnouncementTitle;

  /// Empty announcements
  ///
  /// In tr, this message translates to:
  /// **'Henüz duyuru yok.'**
  String get hubAnnouncementsEmpty;

  /// Badge tier bronze
  ///
  /// In tr, this message translates to:
  /// **'Bronz'**
  String get hubBadgeTierBronze;

  /// Badge tier gold
  ///
  /// In tr, this message translates to:
  /// **'Altın'**
  String get hubBadgeTierGold;

  /// Badge tier platinum
  ///
  /// In tr, this message translates to:
  /// **'Platin'**
  String get hubBadgeTierPlatinum;

  /// Badge tier silver
  ///
  /// In tr, this message translates to:
  /// **'Gümüş'**
  String get hubBadgeTierSilver;

  /// Badge tier special or unknown
  ///
  /// In tr, this message translates to:
  /// **'Özel'**
  String get hubBadgeTierSpecial;

  /// Contest categories line
  ///
  /// In tr, this message translates to:
  /// **'Kategoriler: {names}'**
  String hubCategoriesLabel(String names);

  /// 409 contest_closed on join
  ///
  /// In tr, this message translates to:
  /// **'Bu yarışmaya artık katılım yapılamıyor.'**
  String get hubContestClosed;

  /// 404 contest_not_found
  ///
  /// In tr, this message translates to:
  /// **'Yarışma bulunamadı.'**
  String get hubContestNotFound;

  /// Contest status active
  ///
  /// In tr, this message translates to:
  /// **'Devam ediyor'**
  String get hubContestStatusActive;

  /// Contest status archived
  ///
  /// In tr, this message translates to:
  /// **'Arşivde'**
  String get hubContestStatusArchived;

  /// Contest status finished
  ///
  /// In tr, this message translates to:
  /// **'Sona erdi'**
  String get hubContestStatusFinished;

  /// Contest status draft or unknown
  ///
  /// In tr, this message translates to:
  /// **'Taslak'**
  String get hubContestStatusOther;

  /// Contest status scheduled
  ///
  /// In tr, this message translates to:
  /// **'Yakında'**
  String get hubContestStatusScheduled;

  /// Title of the contest detail screen
  ///
  /// In tr, this message translates to:
  /// **'Yarışma'**
  String get hubContestTitle;

  /// Contests segment: active
  ///
  /// In tr, this message translates to:
  /// **'Aktif'**
  String get hubContestsActive;

  /// Empty active contests
  ///
  /// In tr, this message translates to:
  /// **'Şu anda aktif yarışma yok.'**
  String get hubContestsEmptyActive;

  /// Empty past contests
  ///
  /// In tr, this message translates to:
  /// **'Geçmiş yarışma yok.'**
  String get hubContestsEmptyPast;

  /// Empty upcoming contests
  ///
  /// In tr, this message translates to:
  /// **'Yakında başlayacak yarışma yok.'**
  String get hubContestsEmptyUpcoming;

  /// Contests segment: past
  ///
  /// In tr, this message translates to:
  /// **'Geçmiş'**
  String get hubContestsPast;

  /// Contests segment: upcoming
  ///
  /// In tr, this message translates to:
  /// **'Yakında'**
  String get hubContestsUpcoming;

  /// Countdown longer than a day
  ///
  /// In tr, this message translates to:
  /// **'{days} gün {time}'**
  String hubCountdownDays(int days, String time);

  /// Countdown label of an active contest
  ///
  /// In tr, this message translates to:
  /// **'Bitmesine'**
  String get hubCountdownEnds;

  /// Countdown label of a scheduled contest
  ///
  /// In tr, this message translates to:
  /// **'Başlamasına'**
  String get hubCountdownStarts;

  /// Date range of an event
  ///
  /// In tr, this message translates to:
  /// **'{start} - {end}'**
  String hubDateRange(String start, String end);

  /// Coarse time left of an active contest
  ///
  /// In tr, this message translates to:
  /// **'{count} gün kaldı'**
  String hubDaysLeft(int count);

  /// End date of a past contest
  ///
  /// In tr, this message translates to:
  /// **'Bitiş: {date}'**
  String hubEndedOn(String date);

  /// Contest counts endemic species only
  ///
  /// In tr, this message translates to:
  /// **'Yalnızca endemik türler'**
  String get hubEndemicOnly;

  /// Active contest ends within an hour
  ///
  /// In tr, this message translates to:
  /// **'Bitmek üzere'**
  String get hubEndsSoon;

  /// Empty my entries
  ///
  /// In tr, this message translates to:
  /// **'Henüz sayılan gözlemin yok. Yarışma süresince doğrulanan herkese açık gözlemlerin buraya eklenir.'**
  String get hubEntriesEmpty;

  /// Title of my contest entries
  ///
  /// In tr, this message translates to:
  /// **'Yarışmadaki gözlemlerim'**
  String get hubEntriesTitle;

  /// Entry count of a leaderboard row
  ///
  /// In tr, this message translates to:
  /// **'{count} gözlem'**
  String hubEntryCount(int count);

  /// Entry status counted
  ///
  /// In tr, this message translates to:
  /// **'Sayıldı'**
  String get hubEntryCounted;

  /// Entry status disqualified
  ///
  /// In tr, this message translates to:
  /// **'Sayılmadı'**
  String get hubEntryDisqualified;

  /// Entry whose observation no longer exists
  ///
  /// In tr, this message translates to:
  /// **'Gözlem artık mevcut değil'**
  String get hubEntryGone;

  /// Entry status pending
  ///
  /// In tr, this message translates to:
  /// **'Değerlendiriliyor'**
  String get hubEntryPending;

  /// Points of a counted entry
  ///
  /// In tr, this message translates to:
  /// **'+{points} puan'**
  String hubEntryPoints(String points);

  /// Event kind bioblitz
  ///
  /// In tr, this message translates to:
  /// **'BioBlitz'**
  String get hubEventKindBioblitz;

  /// Event kind ceremony
  ///
  /// In tr, this message translates to:
  /// **'Tören'**
  String get hubEventKindCeremony;

  /// Event kind field_trip
  ///
  /// In tr, this message translates to:
  /// **'Arazi gezisi'**
  String get hubEventKindFieldTrip;

  /// Event kind online
  ///
  /// In tr, this message translates to:
  /// **'Çevrim içi'**
  String get hubEventKindOnline;

  /// Event kind other or unknown
  ///
  /// In tr, this message translates to:
  /// **'Diğer'**
  String get hubEventKindOther;

  /// Event kind workshop
  ///
  /// In tr, this message translates to:
  /// **'Atölye'**
  String get hubEventKindWorkshop;

  /// 404 event_not_found
  ///
  /// In tr, this message translates to:
  /// **'Etkinlik bulunamadı.'**
  String get hubEventNotFound;

  /// Event status cancelled
  ///
  /// In tr, this message translates to:
  /// **'İptal edildi'**
  String get hubEventStatusCancelled;

  /// Event status completed
  ///
  /// In tr, this message translates to:
  /// **'Tamamlandı'**
  String get hubEventStatusCompleted;

  /// Event status draft or unknown
  ///
  /// In tr, this message translates to:
  /// **'Taslak'**
  String get hubEventStatusOther;

  /// Event status published
  ///
  /// In tr, this message translates to:
  /// **'Yayında'**
  String get hubEventStatusPublished;

  /// Title of the event detail screen
  ///
  /// In tr, this message translates to:
  /// **'Etkinlik'**
  String get hubEventTitle;

  /// Empty past events
  ///
  /// In tr, this message translates to:
  /// **'Geçmiş etkinlik yok.'**
  String get hubEventsEmptyPast;

  /// Empty upcoming events
  ///
  /// In tr, this message translates to:
  /// **'Yaklaşan etkinlik yok.'**
  String get hubEventsEmptyUpcoming;

  /// Events segment: past
  ///
  /// In tr, this message translates to:
  /// **'Geçmiş'**
  String get hubEventsPast;

  /// Events segment: upcoming
  ///
  /// In tr, this message translates to:
  /// **'Yaklaşan'**
  String get hubEventsUpcoming;

  /// Finished contest with final results
  ///
  /// In tr, this message translates to:
  /// **'Sonuçlar açıklandı'**
  String get hubFinalized;

  /// Finished contest without final results
  ///
  /// In tr, this message translates to:
  /// **'Sonuçlar hesaplanıyor'**
  String get hubFinalizing;

  /// Event gallery title
  ///
  /// In tr, this message translates to:
  /// **'Arşiv galerisi'**
  String get hubGalleryTitle;

  /// Leaderboard row of a hidden participant
  ///
  /// In tr, this message translates to:
  /// **'Gizli katılımcı'**
  String get hubHiddenParticipant;

  /// Coarse time left of an active contest in hours
  ///
  /// In tr, this message translates to:
  /// **'{count} saat kaldı'**
  String hubHoursLeft(int count);

  /// Join a contest
  ///
  /// In tr, this message translates to:
  /// **'Katıl'**
  String get hubJoin;

  /// Text after joining a contest
  ///
  /// In tr, this message translates to:
  /// **'Katıldın! Yarışma süresince doğrulanan herkese açık gözlemlerin otomatik olarak sayılır.'**
  String get hubJoined;

  /// Link to the leaderboard
  ///
  /// In tr, this message translates to:
  /// **'Liderlik tablosu'**
  String get hubLeaderboard;

  /// Empty leaderboard
  ///
  /// In tr, this message translates to:
  /// **'Henüz sıralamada kimse yok.'**
  String get hubLeaderboardEmpty;

  /// Leaderboard header when finalized
  ///
  /// In tr, this message translates to:
  /// **'Kesin sonuçlar'**
  String get hubLeaderboardFinal;

  /// Leaderboard header while not finalized
  ///
  /// In tr, this message translates to:
  /// **'Canlı'**
  String get hubLeaderboardLive;

  /// A tapped link could not be opened
  ///
  /// In tr, this message translates to:
  /// **'Bağlantı açılamadı.'**
  String get hubLinkFailed;

  /// Linked contest card title
  ///
  /// In tr, this message translates to:
  /// **'Bağlı yarışma'**
  String get hubLinkedContest;

  /// Per-user entry limit
  ///
  /// In tr, this message translates to:
  /// **'Kişi başı en fazla {count} gözlem sayılır'**
  String hubMaxEntries(int count);

  /// The user's standing in a contest
  ///
  /// In tr, this message translates to:
  /// **'Puanın {score} · Sıran {rank} · {count} gözlem'**
  String hubMeSummary(String score, String rank, int count);

  /// Link to my contest entries
  ///
  /// In tr, this message translates to:
  /// **'Gözlemlerim'**
  String get hubMyEntries;

  /// Observation date of an entry
  ///
  /// In tr, this message translates to:
  /// **'Gözlem: {date}'**
  String hubObservedOn(String date);

  /// Button to the linked contest
  ///
  /// In tr, this message translates to:
  /// **'Yarışmaya git'**
  String get hubOpenContest;

  /// Button to the linked event
  ///
  /// In tr, this message translates to:
  /// **'Etkinliğe git'**
  String get hubOpenEvent;

  /// Number of contest participants
  ///
  /// In tr, this message translates to:
  /// **'{count} katılımcı'**
  String hubParticipants(int count);

  /// Semantics label of the pin icon
  ///
  /// In tr, this message translates to:
  /// **'Sabitlendi'**
  String get hubPinned;

  /// Score of a leaderboard row
  ///
  /// In tr, this message translates to:
  /// **'{score} puan'**
  String hubPoints(String score);

  /// Prize badge card title
  ///
  /// In tr, this message translates to:
  /// **'Ödül rozeti'**
  String get hubPrizeTitle;

  /// Contest region line
  ///
  /// In tr, this message translates to:
  /// **'Bölge: {name}'**
  String hubRegionLabel(String name);

  /// Expandable contest rules
  ///
  /// In tr, this message translates to:
  /// **'Katılım şartları'**
  String get hubRulesTitle;

  /// Contest scoring endemic_count
  ///
  /// In tr, this message translates to:
  /// **'Endemik tür sayısı'**
  String get hubScoringEndemicCount;

  /// Scoring rule line
  ///
  /// In tr, this message translates to:
  /// **'Puanlama: {rule}'**
  String hubScoringLabel(String rule);

  /// Unknown contest scoring
  ///
  /// In tr, this message translates to:
  /// **'Puanlama'**
  String get hubScoringOther;

  /// Contest scoring rarity_weighted
  ///
  /// In tr, this message translates to:
  /// **'Nadirlik ağırlıklı puan'**
  String get hubScoringRarityWeighted;

  /// Contest scoring unique_species
  ///
  /// In tr, this message translates to:
  /// **'Farklı tür sayısı'**
  String get hubScoringUniqueSpecies;

  /// Contest scoring verified_count
  ///
  /// In tr, this message translates to:
  /// **'Doğrulanmış gözlem sayısı'**
  String get hubScoringVerifiedCount;

  /// Coarse time until an upcoming contest starts
  ///
  /// In tr, this message translates to:
  /// **'{count} gün sonra başlıyor'**
  String hubStartsInDays(int count);

  /// Coarse time until an upcoming contest starts in hours
  ///
  /// In tr, this message translates to:
  /// **'{count} saat sonra başlıyor'**
  String hubStartsInHours(int count);

  /// Upcoming contest starts within an hour
  ///
  /// In tr, this message translates to:
  /// **'Birazdan başlıyor'**
  String get hubStartsSoon;

  /// Hub tab: announcements
  ///
  /// In tr, this message translates to:
  /// **'Duyurular'**
  String get hubTabAnnouncements;

  /// Hub tab: contests
  ///
  /// In tr, this message translates to:
  /// **'Yarışmalar'**
  String get hubTabContests;

  /// Hub tab: community events
  ///
  /// In tr, this message translates to:
  /// **'Etkinlikler'**
  String get hubTabEvents;

  /// Title of the events hub
  ///
  /// In tr, this message translates to:
  /// **'Etkinlikler'**
  String get hubTitle;

  /// Entry without species
  ///
  /// In tr, this message translates to:
  /// **'Tür belirlenmedi'**
  String get hubUnknownSpecies;

  /// Announcement expiry
  ///
  /// In tr, this message translates to:
  /// **'{date} tarihine kadar geçerli'**
  String hubValidUntil(String date);

  /// Winner label
  ///
  /// In tr, this message translates to:
  /// **'Kazandın!'**
  String get hubWinner;

  /// Winners block title
  ///
  /// In tr, this message translates to:
  /// **'Kazananlar'**
  String get hubWinnersTitle;

  /// Pinned footer with the user's rank
  ///
  /// In tr, this message translates to:
  /// **'Senin sıran: {rank}'**
  String hubYourRank(String rank);

  /// Caption of an observation drawn as an area
  ///
  /// In tr, this message translates to:
  /// **'Yaklaşık konum'**
  String get mapApproximateArea;

  /// Default tile attribution
  ///
  /// In tr, this message translates to:
  /// **'© OpenStreetMap katkıcıları'**
  String get mapAttributionDefault;

  /// Tooltip of a tapped heatmap cell
  ///
  /// In tr, this message translates to:
  /// **'Bu bölgede {count} doğrulanmış gözlem'**
  String mapCellTooltip(int count);

  /// Semantics label of a cluster marker
  ///
  /// In tr, this message translates to:
  /// **'{count} gözlemden oluşan küme'**
  String mapClusterSemantics(int count);

  /// Empty viewport
  ///
  /// In tr, this message translates to:
  /// **'Bu alanda henüz doğrulanmış gözlem yok.'**
  String get mapEmpty;

  /// Category chip that clears the category filter
  ///
  /// In tr, this message translates to:
  /// **'Tümü'**
  String get mapFilterAllCategories;

  /// Month selector value without a month filter
  ///
  /// In tr, this message translates to:
  /// **'Tüm aylar'**
  String get mapFilterAllMonths;

  /// Month selector with a chosen month
  ///
  /// In tr, this message translates to:
  /// **'Ay: {month}'**
  String mapFilterMonthLabel(String month);

  /// Button that opens the species picker for the map filter
  ///
  /// In tr, this message translates to:
  /// **'Tür seç'**
  String get mapFilterSpecies;

  /// Tooltip of the button that clears the species filter
  ///
  /// In tr, this message translates to:
  /// **'Tür filtresini kaldır'**
  String get mapFilterSpeciesClear;

  /// Toggle chip of the heatmap layer
  ///
  /// In tr, this message translates to:
  /// **'Yoğunluk'**
  String get mapLayerHeatmap;

  /// Toggle chip of the points and clusters layer
  ///
  /// In tr, this message translates to:
  /// **'Gözlemler'**
  String get mapLayerPoints;

  /// Legend row of a generalized observation area
  ///
  /// In tr, this message translates to:
  /// **'Yarı saydam alan: yaklaşık konumlu gözlem'**
  String get mapLegendArea;

  /// Tooltip of the legend button
  ///
  /// In tr, this message translates to:
  /// **'Harita açıklaması'**
  String get mapLegendButton;

  /// Legend note about cell drawing
  ///
  /// In tr, this message translates to:
  /// **'Bölgeler, merkezleri çevresinde yaklaşık büyüklükte daireler olarak çizilir.'**
  String get mapLegendCells;

  /// Legend row of a cluster
  ///
  /// In tr, this message translates to:
  /// **'Sayılı daire: gözlem kümesi, dokununca yakınlaşır'**
  String get mapLegendCluster;

  /// Legend row of the heatmap gradient
  ///
  /// In tr, this message translates to:
  /// **'Yoğunluk katmanı: bölgedeki doğrulanmış gözlem sayısı'**
  String get mapLegendHeatmap;

  /// High end of the heatmap gradient
  ///
  /// In tr, this message translates to:
  /// **'Çok'**
  String get mapLegendHigh;

  /// Low end of the heatmap gradient
  ///
  /// In tr, this message translates to:
  /// **'Az'**
  String get mapLegendLow;

  /// Legend row of a point marker
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraflı daire: tam konumu paylaşılmış gözlem'**
  String get mapLegendPoint;

  /// Legend note about sensitive species
  ///
  /// In tr, this message translates to:
  /// **'Endemik, korunan ve hassas türler hiçbir zaman nokta olarak gösterilmez; yalnızca yoğunluk katmanında yer alır.'**
  String get mapLegendSensitive;

  /// Title of the legend sheet
  ///
  /// In tr, this message translates to:
  /// **'Harita açıklaması'**
  String get mapLegendTitle;

  /// List section of the busiest heatmap cells
  ///
  /// In tr, this message translates to:
  /// **'En yoğun bölgeler'**
  String get mapListCells;

  /// List section of clusters
  ///
  /// In tr, this message translates to:
  /// **'Kümeler'**
  String get mapListClusters;

  /// Row of a cluster or heatmap cell in the list view
  ///
  /// In tr, this message translates to:
  /// **'{count} gözlem'**
  String mapListCount(int count);

  /// Heatmap summary row of the list view
  ///
  /// In tr, this message translates to:
  /// **'{cells} bölgede toplam {count} gözlem'**
  String mapListHeatmapSummary(int cells, int count);

  /// List section of points
  ///
  /// In tr, this message translates to:
  /// **'Gözlemler'**
  String get mapListPoints;

  /// App bar action that shows the list alternative
  ///
  /// In tr, this message translates to:
  /// **'Liste görünümü'**
  String get mapListShow;

  /// App bar action that shows the map again
  ///
  /// In tr, this message translates to:
  /// **'Harita görünümü'**
  String get mapMapShow;

  /// Button of the point card that opens the observation detail
  ///
  /// In tr, this message translates to:
  /// **'Detay'**
  String get mapPointDetail;

  /// Observation date on the point card
  ///
  /// In tr, this message translates to:
  /// **'Gözlem: {date}'**
  String mapPointObservedOn(String date);

  /// Semantics label of a point marker
  ///
  /// In tr, this message translates to:
  /// **'{species} gözlemi'**
  String mapPointSemantics(String species);

  /// Info line when the species filter is a location-sensitive species
  ///
  /// In tr, this message translates to:
  /// **'Bu tür hassas olduğu için yalnızca yoğunluk haritasında gösterilir.'**
  String get mapSensitiveInfo;

  /// Hint when the viewport is too large to load
  ///
  /// In tr, this message translates to:
  /// **'Daha fazla yakınlaştır'**
  String get mapZoomIn;

  /// Archive a conversation
  ///
  /// In tr, this message translates to:
  /// **'Arşivle'**
  String get messagesActionArchive;

  /// Clear the conversation history for the viewer
  ///
  /// In tr, this message translates to:
  /// **'Sohbeti temizle'**
  String get messagesActionClear;

  /// Mute a conversation
  ///
  /// In tr, this message translates to:
  /// **'Sessize al'**
  String get messagesActionMute;

  /// Open the counterpart's profile
  ///
  /// In tr, this message translates to:
  /// **'Profili görüntüle'**
  String get messagesActionOpenProfile;

  /// Move a conversation back to the inbox
  ///
  /// In tr, this message translates to:
  /// **'Arşivden çıkar'**
  String get messagesActionUnarchive;

  /// Unmute a conversation
  ///
  /// In tr, this message translates to:
  /// **'Sesi aç'**
  String get messagesActionUnmute;

  /// Empty archive hint
  ///
  /// In tr, this message translates to:
  /// **'Arşivlediğin sohbetler burada görünür.'**
  String get messagesArchiveEmptyMessage;

  /// Empty archive title
  ///
  /// In tr, this message translates to:
  /// **'Arşivde sohbet yok'**
  String get messagesArchiveEmptyTitle;

  /// Snackbar after archiving
  ///
  /// In tr, this message translates to:
  /// **'Sohbet arşivlendi.'**
  String get messagesArchivedDone;

  /// Tooltip of the attach button
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf veya gözlem ekle'**
  String get messagesAttach;

  /// Attach sheet: share an own observation
  ///
  /// In tr, this message translates to:
  /// **'Gözlem paylaş'**
  String get messagesAttachObservation;

  /// Attach sheet: send a photo from the gallery
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf gönder'**
  String get messagesAttachPhoto;

  /// Neutral box for an unavailable attachment
  ///
  /// In tr, this message translates to:
  /// **'Bu içerik artık görüntülenemiyor.'**
  String get messagesAttachmentUnavailable;

  /// 422 cannot_message_self
  ///
  /// In tr, this message translates to:
  /// **'Kendine mesaj gönderemezsin.'**
  String get messagesCannotMessageSelf;

  /// Shown instead of the composer when can_send is false
  ///
  /// In tr, this message translates to:
  /// **'Bu kişiye mesaj gönderemezsin.'**
  String get messagesCannotSend;

  /// Confirmation text before clearing a conversation
  ///
  /// In tr, this message translates to:
  /// **'Bu sohbetteki mesajlar yalnızca senin için silinecek. Karşı taraf mesajları görmeye devam eder.'**
  String get messagesClearConfirm;

  /// Snackbar after clearing
  ///
  /// In tr, this message translates to:
  /// **'Sohbet temizlendi.'**
  String get messagesClearedDone;

  /// Hint of the message composer
  ///
  /// In tr, this message translates to:
  /// **'Mesaj yaz'**
  String get messagesComposerHint;

  /// The conversation is gone
  ///
  /// In tr, this message translates to:
  /// **'Bu sohbet artık mevcut değil.'**
  String get messagesConversationGone;

  /// Confirmation before deleting an own message
  ///
  /// In tr, this message translates to:
  /// **'Mesaj sohbetten kaldırılacak; yerinde “Bu mesaj silindi” yazacak.'**
  String get messagesDeleteConfirm;

  /// Delete an own message
  ///
  /// In tr, this message translates to:
  /// **'Mesajı sil'**
  String get messagesDeleteMessage;

  /// Body of a deleted message
  ///
  /// In tr, this message translates to:
  /// **'Bu mesaj silindi'**
  String get messagesDeletedBody;

  /// Drop a failed outgoing message
  ///
  /// In tr, this message translates to:
  /// **'Vazgeç'**
  String get messagesDiscard;

  /// Empty inbox hint
  ///
  /// In tr, this message translates to:
  /// **'Bir profilden ya da Yeni mesaj düğmesiyle sohbet başlatabilirsin.'**
  String get messagesInboxEmptyMessage;

  /// Empty inbox title
  ///
  /// In tr, this message translates to:
  /// **'Henüz mesajın yok'**
  String get messagesInboxEmptyTitle;

  /// Tooltip of the chat menu
  ///
  /// In tr, this message translates to:
  /// **'Sohbet seçenekleri'**
  String get messagesMoreActions;

  /// Snackbar after muting
  ///
  /// In tr, this message translates to:
  /// **'Sohbet sessize alındı.'**
  String get messagesMutedDone;

  /// Accessibility label of the muted icon
  ///
  /// In tr, this message translates to:
  /// **'Sessize alındı'**
  String get messagesMutedSemantics;

  /// Button that starts a conversation by username
  ///
  /// In tr, this message translates to:
  /// **'Yeni mesaj'**
  String get messagesNewMessage;

  /// Title of the new message dialog
  ///
  /// In tr, this message translates to:
  /// **'Kime yazmak istiyorsun?'**
  String get messagesNewMessageTitle;

  /// 403 messaging_not_allowed
  ///
  /// In tr, this message translates to:
  /// **'Bu kişi şu anda mesaj kabul etmiyor.'**
  String get messagesNotAllowed;

  /// 403 not_message_sender
  ///
  /// In tr, this message translates to:
  /// **'Yalnızca kendi mesajlarını silebilirsin.'**
  String get messagesNotSender;

  /// Label of an observation card in a chat
  ///
  /// In tr, this message translates to:
  /// **'Paylaşılan gözlem'**
  String get messagesObservationCard;

  /// Date line of a shared observation
  ///
  /// In tr, this message translates to:
  /// **'Gözlem tarihi: {date}'**
  String messagesObservedOn(String date);

  /// Loading text while a conversation is opened
  ///
  /// In tr, this message translates to:
  /// **'Sohbet açılıyor…'**
  String get messagesOpening;

  /// Accessibility label of a message photo
  ///
  /// In tr, this message translates to:
  /// **'Mesajdaki fotoğraf'**
  String get messagesPhotoSemantics;

  /// Inbox preview of a deleted message
  ///
  /// In tr, this message translates to:
  /// **'Bu mesaj silindi'**
  String get messagesPreviewDeleted;

  /// Inbox preview of a conversation without messages
  ///
  /// In tr, this message translates to:
  /// **'Henüz mesaj yok'**
  String get messagesPreviewEmpty;

  /// Inbox preview of a shared observation
  ///
  /// In tr, this message translates to:
  /// **'Gözlem paylaşıldı'**
  String get messagesPreviewObservation;

  /// Inbox preview of a photo message
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf'**
  String get messagesPreviewPhoto;

  /// Inbox preview of an own last message
  ///
  /// In tr, this message translates to:
  /// **'Sen: {text}'**
  String messagesPreviewYou(String text);

  /// Action of the long-press sheet of another user's message
  ///
  /// In tr, this message translates to:
  /// **'Mesajı şikayet et'**
  String get messagesReportMessage;

  /// Read receipt: the counterpart read it
  ///
  /// In tr, this message translates to:
  /// **'Görüldü'**
  String get messagesSeen;

  /// 409 client_message_id_conflict
  ///
  /// In tr, this message translates to:
  /// **'Bu mesaj gönderilemedi. Lütfen yeniden yaz.'**
  String get messagesSendConflict;

  /// Status of an outgoing message that failed
  ///
  /// In tr, this message translates to:
  /// **'Gönderilemedi. Tekrar denemek için dokun.'**
  String get messagesSendFailed;

  /// Status of an outgoing message in flight
  ///
  /// In tr, this message translates to:
  /// **'Gönderiliyor…'**
  String get messagesSending;

  /// Read receipt: delivered
  ///
  /// In tr, this message translates to:
  /// **'Gönderildi'**
  String get messagesSent;

  /// Observation picker is empty
  ///
  /// In tr, this message translates to:
  /// **'Paylaşılabilecek doğrulanmış bir gözlemin yok.'**
  String get messagesShareEmpty;

  /// Title of the observation picker
  ///
  /// In tr, this message translates to:
  /// **'Paylaşmak istediğin gözlemi seç'**
  String get messagesShareTitle;

  /// Confirm button of the new message dialog
  ///
  /// In tr, this message translates to:
  /// **'Sohbeti başlat'**
  String get messagesStartChat;

  /// Archive segment of the messages tab
  ///
  /// In tr, this message translates to:
  /// **'Arşiv'**
  String get messagesTabArchive;

  /// Inbox segment of the messages tab
  ///
  /// In tr, this message translates to:
  /// **'Gelen kutusu'**
  String get messagesTabInbox;

  /// Composer text is too long
  ///
  /// In tr, this message translates to:
  /// **'Mesaj en fazla 4000 karakter olabilir.'**
  String get messagesTooLong;

  /// Snackbar after unarchiving
  ///
  /// In tr, this message translates to:
  /// **'Sohbet gelen kutusuna taşındı.'**
  String get messagesUnarchivedDone;

  /// Species line when a shared observation has no species
  ///
  /// In tr, this message translates to:
  /// **'Tür belirlenmedi'**
  String get messagesUnknownSpecies;

  /// Name shown when the counterpart is not visible (deleted, frozen, blocked)
  ///
  /// In tr, this message translates to:
  /// **'Kullanıcı'**
  String get messagesUnknownUser;

  /// Snackbar after unmuting
  ///
  /// In tr, this message translates to:
  /// **'Sohbetin sesi açıldı.'**
  String get messagesUnmutedDone;

  /// Accessibility label of an inbox row's unread count
  ///
  /// In tr, this message translates to:
  /// **'{count} okunmamış mesaj'**
  String messagesUnreadCount(int count);

  /// Username lookup found nobody
  ///
  /// In tr, this message translates to:
  /// **'Bu kullanıcı adıyla bir hesap bulunamadı.'**
  String get messagesUserNotFound;

  /// Username field of the new message dialog
  ///
  /// In tr, this message translates to:
  /// **'Kullanıcı adı'**
  String get messagesUsernameLabel;

  /// Resolve with ban_user
  ///
  /// In tr, this message translates to:
  /// **'Kaldır ve hesabı yasakla'**
  String get moderationActionBan;

  /// Handled action ban_user
  ///
  /// In tr, this message translates to:
  /// **'İçerik kaldırıldı, hesap yasaklandı'**
  String get moderationActionBanned;

  /// Resolve with dismiss
  ///
  /// In tr, this message translates to:
  /// **'Yok say'**
  String get moderationActionDismiss;

  /// Handled action dismiss
  ///
  /// In tr, this message translates to:
  /// **'Yok sayıldı'**
  String get moderationActionDismissed;

  /// Resolve with remove_content
  ///
  /// In tr, this message translates to:
  /// **'İçeriği kaldır'**
  String get moderationActionRemove;

  /// Handled action remove_content
  ///
  /// In tr, this message translates to:
  /// **'İçerik kaldırıldı'**
  String get moderationActionRemoved;

  /// Direct comment removal
  ///
  /// In tr, this message translates to:
  /// **'Yorumu kaldır'**
  String get moderationCommentRemove;

  /// Direct comment restore
  ///
  /// In tr, this message translates to:
  /// **'Yorumu yeniden yayımla'**
  String get moderationCommentRestore;

  /// Ban resolution confirmation
  ///
  /// In tr, this message translates to:
  /// **'İçerik kaldırılacak ve @{username} hesabı yasaklanacak; hesabın bütün oturumları hemen kapanır.'**
  String moderationConfirmBan(String username);

  /// Direct removal confirmation
  ///
  /// In tr, this message translates to:
  /// **'İçerik kaldırılacak; açık şikâyetleri işlem yapıldı olarak kapanır.'**
  String get moderationConfirmContentRemove;

  /// Direct restore confirmation
  ///
  /// In tr, this message translates to:
  /// **'İçerik yeniden yayımlanacak; açık şikâyetleri yok sayılır.'**
  String get moderationConfirmContentRestore;

  /// Dismiss confirmation
  ///
  /// In tr, this message translates to:
  /// **'Bu içeriğin bütün açık şikâyetleri yok sayılacak. Beklemedeki içerik yayımlanır.'**
  String get moderationConfirmDismiss;

  /// Remove confirmation
  ///
  /// In tr, this message translates to:
  /// **'İçerik kaldırılacak ve bütün açık şikâyetleri kapanacak.'**
  String get moderationConfirmRemove;

  /// Remove confirmation for targets without restore
  ///
  /// In tr, this message translates to:
  /// **'İçerik kaldırılacak ve bütün açık şikâyetleri kapanacak. Bu işlem geri alınamaz.'**
  String get moderationConfirmRemovePermanent;

  /// Direct ban confirmation
  ///
  /// In tr, this message translates to:
  /// **'@{username} hesabı yasaklanacak; bütün oturumları hemen kapanır. Doğrudan yasakta gerekçe saklanmaz: gerekçeyi şikâyet kararının notuna yaz.'**
  String moderationConfirmUserBan(String username);

  /// Unban confirmation
  ///
  /// In tr, this message translates to:
  /// **'@{username} hesabının yasağı kaldırılacak.'**
  String moderationConfirmUserUnban(String username);

  /// Content status held
  ///
  /// In tr, this message translates to:
  /// **'Beklemede'**
  String get moderationContentHeld;

  /// Content status published
  ///
  /// In tr, this message translates to:
  /// **'Yayında'**
  String get moderationContentPublished;

  /// Content status removed
  ///
  /// In tr, this message translates to:
  /// **'Kaldırıldı'**
  String get moderationContentRemoved;

  /// Report time
  ///
  /// In tr, this message translates to:
  /// **'Şikâyet tarihi: {date}'**
  String moderationCreatedAt(String date);

  /// Decision hint
  ///
  /// In tr, this message translates to:
  /// **'Karar, bu içeriğin bütün açık şikâyetlerini birlikte kapatır.'**
  String get moderationDecisionHint;

  /// Message or observation deleted (by its owner or by a moderator)
  ///
  /// In tr, this message translates to:
  /// **'Silinmiş'**
  String get moderationDeleted;

  /// Content deleted by its author
  ///
  /// In tr, this message translates to:
  /// **'Sahibi sildi'**
  String get moderationDeletedByAuthor;

  /// Direct action success
  ///
  /// In tr, this message translates to:
  /// **'İşlem tamamlandı.'**
  String get moderationDone;

  /// Empty handled history
  ///
  /// In tr, this message translates to:
  /// **'Bu süzgece uyan karar yok.'**
  String get moderationEmptyHandled;

  /// Empty open queue
  ///
  /// In tr, this message translates to:
  /// **'Bekleyen şikâyet yok.'**
  String get moderationEmptyOpen;

  /// 409 report_already_resolved
  ///
  /// In tr, this message translates to:
  /// **'Bu şikâyet zaten karara bağlanmış.'**
  String get moderationErrorAlreadyResolved;

  /// 409 not_banned
  ///
  /// In tr, this message translates to:
  /// **'Bu hesap yasaklı değil.'**
  String get moderationErrorNotBanned;

  /// 404 report_not_found
  ///
  /// In tr, this message translates to:
  /// **'Şikâyet bulunamadı.'**
  String get moderationErrorReportNotFound;

  /// 422 cannot_moderate_self
  ///
  /// In tr, this message translates to:
  /// **'Kendi içeriğin hakkında karar veremezsin.'**
  String get moderationErrorSelf;

  /// 403 cannot_target_staff
  ///
  /// In tr, this message translates to:
  /// **'Moderatör hesapları yasaklanamaz.'**
  String get moderationErrorStaff;

  /// 404 on a target
  ///
  /// In tr, this message translates to:
  /// **'İçerik ya da hesap artık yok.'**
  String get moderationErrorTargetGone;

  /// Filter value: no filter
  ///
  /// In tr, this message translates to:
  /// **'Tümü'**
  String get moderationFilterAll;

  /// Reason filter label
  ///
  /// In tr, this message translates to:
  /// **'Neden'**
  String get moderationFilterReason;

  /// Source filter label
  ///
  /// In tr, this message translates to:
  /// **'Kaynak'**
  String get moderationFilterSource;

  /// Target type filter label
  ///
  /// In tr, this message translates to:
  /// **'Hedef'**
  String get moderationFilterType;

  /// Handled time
  ///
  /// In tr, this message translates to:
  /// **'Karar tarihi: {date}'**
  String moderationHandledAt(String date);

  /// Handling moderator
  ///
  /// In tr, this message translates to:
  /// **'Karar veren: @{username}'**
  String moderationHandledBy(String username);

  /// Observation location hidden
  ///
  /// In tr, this message translates to:
  /// **'Konum gizli'**
  String get moderationLocationHidden;

  /// Observation public location kind
  ///
  /// In tr, this message translates to:
  /// **'Herkese açık konum: {kind}'**
  String moderationLocationShown(String kind);

  /// User created at
  ///
  /// In tr, this message translates to:
  /// **'Üyelik: {date}'**
  String moderationMemberSince(String date);

  /// Profile menu entry of the moderator panel
  ///
  /// In tr, this message translates to:
  /// **'Moderatör paneli'**
  String get moderationMenuEntry;

  /// Message kind observation card
  ///
  /// In tr, this message translates to:
  /// **'Gözlem kartı'**
  String get moderationMessageCard;

  /// Message kind image
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraflı mesaj'**
  String get moderationMessageImage;

  /// Message preview note
  ///
  /// In tr, this message translates to:
  /// **'Yalnız şikâyet edilen mesaj gösterilir.'**
  String get moderationMessageOnly;

  /// Message sender
  ///
  /// In tr, this message translates to:
  /// **'Gönderen: @{username}'**
  String moderationMessageSender(String username);

  /// Message kind text
  ///
  /// In tr, this message translates to:
  /// **'Mesaj'**
  String get moderationMessageText;

  /// Observation without species
  ///
  /// In tr, this message translates to:
  /// **'Tür belirlenmemiş'**
  String get moderationNoSpecies;

  /// Empty body
  ///
  /// In tr, this message translates to:
  /// **'Metin yok'**
  String get moderationNoText;

  /// Note field helper
  ///
  /// In tr, this message translates to:
  /// **'Notu yalnız moderatörler görür.'**
  String get moderationNoteHelper;

  /// Note field label
  ///
  /// In tr, this message translates to:
  /// **'Gerekçe notu (isteğe bağlı)'**
  String get moderationNoteLabel;

  /// Observation date
  ///
  /// In tr, this message translates to:
  /// **'Gözlem tarihi: {date}'**
  String moderationObservedAt(String date);

  /// Open reports on the target
  ///
  /// In tr, this message translates to:
  /// **'{count, plural, =1{Bu içerik için 1 açık şikâyet} other{Bu içerik için {count} açık şikâyet}}'**
  String moderationOpenCount(int count);

  /// Target owner line
  ///
  /// In tr, this message translates to:
  /// **'İçerik sahibi: @{username}'**
  String moderationOwner(String username);

  /// Target owner erased
  ///
  /// In tr, this message translates to:
  /// **'İçerik sahibi: silinmiş hesap'**
  String get moderationOwnerGone;

  /// Post kind note
  ///
  /// In tr, this message translates to:
  /// **'Not gönderisi'**
  String get moderationPostKindNote;

  /// Post kind observation
  ///
  /// In tr, this message translates to:
  /// **'Gözlem gönderisi'**
  String get moderationPostKindObservation;

  /// Post kind photo
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf gönderisi'**
  String get moderationPostKindPhoto;

  /// Direct post removal
  ///
  /// In tr, this message translates to:
  /// **'Gönderiyi kaldır'**
  String get moderationPostRemove;

  /// Direct post restore
  ///
  /// In tr, this message translates to:
  /// **'Gönderiyi yeniden yayımla'**
  String get moderationPostRestore;

  /// Priority chip
  ///
  /// In tr, this message translates to:
  /// **'Öncelik {value}'**
  String moderationPriority(int value);

  /// Priority 0 chip
  ///
  /// In tr, this message translates to:
  /// **'Acil'**
  String get moderationPriorityUrgent;

  /// Comment is a reply
  ///
  /// In tr, this message translates to:
  /// **'Yanıt'**
  String get moderationReply;

  /// Report detail title
  ///
  /// In tr, this message translates to:
  /// **'Şikâyet ayrıntısı'**
  String get moderationReportTitle;

  /// Reporter line
  ///
  /// In tr, this message translates to:
  /// **'Şikâyet eden: @{username}'**
  String moderationReporter(String username);

  /// Reporter erased
  ///
  /// In tr, this message translates to:
  /// **'Şikâyet eden: silinmiş hesap'**
  String get moderationReporterGone;

  /// Resolution note
  ///
  /// In tr, this message translates to:
  /// **'Moderatör notu: {note}'**
  String moderationResolutionNote(String note);

  /// Resolution success
  ///
  /// In tr, this message translates to:
  /// **'{count, plural, =1{Karar kaydedildi, 1 şikâyet kapandı.} other{Karar kaydedildi, {count} şikâyet kapandı.}}'**
  String moderationResolved(int count);

  /// Role user
  ///
  /// In tr, this message translates to:
  /// **'Kullanıcı'**
  String get moderationRoleUser;

  /// System moderation rule blocked_terms
  ///
  /// In tr, this message translates to:
  /// **'Yasaklı ifade'**
  String get moderationRuleBlockedTerms;

  /// System moderation rule coordinate_disclosure
  ///
  /// In tr, this message translates to:
  /// **'Koordinat paylaşımı'**
  String get moderationRuleCoordinateDisclosure;

  /// System moderation rule image_labels
  ///
  /// In tr, this message translates to:
  /// **'Görsel denetimi'**
  String get moderationRuleImageLabels;

  /// System moderation rule link_limit
  ///
  /// In tr, this message translates to:
  /// **'Bağlantı sınırı'**
  String get moderationRuleLinkLimit;

  /// A system moderation rule the app does not know
  ///
  /// In tr, this message translates to:
  /// **'Diğer kural'**
  String get moderationRuleOther;

  /// System moderation rule reserved_names
  ///
  /// In tr, this message translates to:
  /// **'Ayrılmış ad'**
  String get moderationRuleReservedNames;

  /// System moderation rule moderation_unavailable
  ///
  /// In tr, this message translates to:
  /// **'Denetim hizmetine ulaşılamadı'**
  String get moderationRuleUnavailable;

  /// Decision section
  ///
  /// In tr, this message translates to:
  /// **'Karar'**
  String get moderationSectionDecision;

  /// Direct actions section
  ///
  /// In tr, this message translates to:
  /// **'Doğrudan işlemler'**
  String get moderationSectionDirect;

  /// Target preview section
  ///
  /// In tr, this message translates to:
  /// **'Şikâyet edilen içerik'**
  String get moderationSectionTarget;

  /// Report source system
  ///
  /// In tr, this message translates to:
  /// **'Otomatik denetim'**
  String get moderationSourceSystem;

  /// Report source user
  ///
  /// In tr, this message translates to:
  /// **'Kullanıcı şikâyeti'**
  String get moderationSourceUser;

  /// Actioned history chip
  ///
  /// In tr, this message translates to:
  /// **'İşlem yapılanlar'**
  String get moderationStatusActioned;

  /// Dismissed history chip
  ///
  /// In tr, this message translates to:
  /// **'Yok sayılanlar'**
  String get moderationStatusDismissed;

  /// Open queue chip
  ///
  /// In tr, this message translates to:
  /// **'Bekleyenler'**
  String get moderationStatusOpen;

  /// System rule line
  ///
  /// In tr, this message translates to:
  /// **'Otomatik denetim kuralı: {rule}'**
  String moderationSystemRule(String rule);

  /// Target no longer exists
  ///
  /// In tr, this message translates to:
  /// **'Bu içerik artık yok.'**
  String get moderationTargetGone;

  /// Moderator panel title
  ///
  /// In tr, this message translates to:
  /// **'Moderatör paneli'**
  String get moderationTitle;

  /// User status active
  ///
  /// In tr, this message translates to:
  /// **'Etkin'**
  String get moderationUserActive;

  /// Direct ban
  ///
  /// In tr, this message translates to:
  /// **'Hesabı yasakla'**
  String get moderationUserBan;

  /// User status banned
  ///
  /// In tr, this message translates to:
  /// **'Yasaklı'**
  String get moderationUserBanned;

  /// User status deleted
  ///
  /// In tr, this message translates to:
  /// **'Silinmiş'**
  String get moderationUserDeleted;

  /// User status frozen
  ///
  /// In tr, this message translates to:
  /// **'Dondurulmuş'**
  String get moderationUserFrozen;

  /// Direct unban
  ///
  /// In tr, this message translates to:
  /// **'Yasağı kaldır'**
  String get moderationUserUnban;

  /// The location permission was refused
  ///
  /// In tr, this message translates to:
  /// **'Konum izni verilmedi. Yakınındaki içerikler için konum iznini açabilirsin.'**
  String get nearbyDenied;

  /// The location permission was refused for good
  ///
  /// In tr, this message translates to:
  /// **'Konum izni kapalı. İzni uygulama ayarlarından açabilirsin.'**
  String get nearbyDeniedForever;

  /// Empty discoverable list
  ///
  /// In tr, this message translates to:
  /// **'Bu bölge için öneri yok.'**
  String get nearbyDiscoverableEmpty;

  /// Header of the discoverable list with the month name
  ///
  /// In tr, this message translates to:
  /// **'{month} için öneriler'**
  String nearbyDiscoverableHeader(String month);

  /// Sheet tab of species likely to be found here
  ///
  /// In tr, this message translates to:
  /// **'Burada keşfedilebilir'**
  String get nearbyDiscoverableTab;

  /// Info line while the near-me feed option is on
  ///
  /// In tr, this message translates to:
  /// **'Yakınındaki gözlemler öne çıkarılıyor; yalnızca yaklaşık bölgen kullanılıyor.'**
  String get nearbyFeedActive;

  /// Feed filter chip that ranks posts near the user's coarse cell
  ///
  /// In tr, this message translates to:
  /// **'Yakınımda'**
  String get nearbyFeedChip;

  /// Chip when the area is inside the species' habitat
  ///
  /// In tr, this message translates to:
  /// **'Yaşam alanı uygun'**
  String get nearbyInHabitat;

  /// Map button that moves the camera to the user's resolution-6 cell
  ///
  /// In tr, this message translates to:
  /// **'Konumuma git'**
  String get nearbyMyLocation;

  /// Number of observations near the cell for a discoverable species
  ///
  /// In tr, this message translates to:
  /// **'{count, plural, =1{Yakında 1 gözlem} other{Yakında {count} gözlem}}'**
  String nearbyNearbyObservations(int count);

  /// Body of the location explanation before the system prompt when the user turns on the feed's near-me option
  ///
  /// In tr, this message translates to:
  /// **'Akışta yakınındaki gözlemleri öne çıkarmak için konumun kabaca kullanılır. Konum cihazında yaklaşık 36 km²\'lik bir bölgeye çevrilir; tam konumun saklanmaz ve gönderilmez. “Yakınımda” açık kaldıkça akış ve harita isteklerinde yalnızca bu bölge gönderilir. Seçeneği istediğin an kapatabilirsin; izin vermezsen akış konumsuz devam eder.'**
  String get nearbyRationaleFeedBody;

  /// Body of the location explanation before the system prompt when the user taps the map's go-to-my-location button
  ///
  /// In tr, this message translates to:
  /// **'Haritayı bulunduğun bölgeye götürmek için konumun kabaca kullanılır. Konum cihazında yaklaşık 36 km²\'lik bir bölgeye çevrilir; tam konumun saklanmaz ve gönderilmez. Harita bu bölgenin merkezine gider ve o bölgenin gözlemlerini yükler; akıştaki “Yakınımda” seçeneği kapalı kalır.'**
  String get nearbyRationaleMapBody;

  /// Empty recent list
  ///
  /// In tr, this message translates to:
  /// **'Yakında son gözlem yok.'**
  String get nearbyRecentEmpty;

  /// Sheet tab of recently verified observations nearby
  ///
  /// In tr, this message translates to:
  /// **'Son gözlemler'**
  String get nearbyRecentTab;

  /// The device location service is off
  ///
  /// In tr, this message translates to:
  /// **'Konum servisi kapalı. Cihazın konum ayarından açabilirsin.'**
  String get nearbyServiceDisabled;

  /// Map button that opens the discoverable and recent sheet
  ///
  /// In tr, this message translates to:
  /// **'Yakında neler var?'**
  String get nearbySheetButton;

  /// No coarse position could be read
  ///
  /// In tr, this message translates to:
  /// **'Konumun şu an alınamadı. Biraz sonra yeniden dene.'**
  String get nearbyUnavailable;

  /// No cell could be computed for the area
  ///
  /// In tr, this message translates to:
  /// **'Bu bölge için öneriler gösterilemiyor.'**
  String get nearbyUnsupported;

  /// Chip that recomputes near from the map centre
  ///
  /// In tr, this message translates to:
  /// **'Bu bölge için göster'**
  String get nearbyUseViewport;

  /// Shown when the sheet uses the map centre instead of the user's cell
  ///
  /// In tr, this message translates to:
  /// **'Konum izni olmadan harita merkezine göre gösteriliyor.'**
  String get nearbyViewportNotice;

  /// Auto verify threshold title
  ///
  /// In tr, this message translates to:
  /// **'Otomatik doğrulama eşiği'**
  String get panelHelpAutoVerify;

  /// Auto verify threshold text
  ///
  /// In tr, this message translates to:
  /// **'Toplam güven puanı {value} ve üzerindeyse gözlem otomatik doğrulanır.'**
  String panelHelpAutoVerifyText(String value);

  /// Guide tab
  ///
  /// In tr, this message translates to:
  /// **'Kullanım kılavuzu'**
  String get panelHelpGuideTab;

  /// Habitat distance title
  ///
  /// In tr, this message translates to:
  /// **'Yayılış alanı mesafesi'**
  String get panelHelpHabitatDistance;

  /// Habitat distance text
  ///
  /// In tr, this message translates to:
  /// **'Yayılış alanından {km} km uzaktaki gözlemler habitat puanı almaz.'**
  String panelHelpHabitatDistanceText(String km);

  /// Min prediction confidence title
  ///
  /// In tr, this message translates to:
  /// **'En düşük tahmin güveni'**
  String get panelHelpMinConfidence;

  /// Min confidence text
  ///
  /// In tr, this message translates to:
  /// **'Model tahmini {value} güvenin altındaysa tür belirlenmez.'**
  String panelHelpMinConfidenceText(String value);

  /// Outcomes section
  ///
  /// In tr, this message translates to:
  /// **'Gözlem durumları'**
  String get panelHelpOutcomes;

  /// Rejection reasons section
  ///
  /// In tr, this message translates to:
  /// **'Ret nedenleri'**
  String get panelHelpRejectionReasons;

  /// Rule without score
  ///
  /// In tr, this message translates to:
  /// **'Ön koşul'**
  String get panelHelpRuleGate;

  /// Rule weight
  ///
  /// In tr, this message translates to:
  /// **'Ağırlık {weight}'**
  String panelHelpRuleWeight(String weight);

  /// Rules section title
  ///
  /// In tr, this message translates to:
  /// **'Doğrulama adımları'**
  String get panelHelpRulesSteps;

  /// Verification rules tab
  ///
  /// In tr, this message translates to:
  /// **'Doğrulama kuralları'**
  String get panelHelpRulesTab;

  /// Help action to support tickets
  ///
  /// In tr, this message translates to:
  /// **'Destek'**
  String get panelHelpSupport;

  /// Thresholds section
  ///
  /// In tr, this message translates to:
  /// **'Eşikler'**
  String get panelHelpThresholds;

  /// Help title
  ///
  /// In tr, this message translates to:
  /// **'Yardım'**
  String get panelHelpTitle;

  /// Announcement
  ///
  /// In tr, this message translates to:
  /// **'Yeni duyuru: {title}'**
  String panelNotificationAnnouncement(String title);

  /// Announcement without title
  ///
  /// In tr, this message translates to:
  /// **'Yeni duyuru'**
  String get panelNotificationAnnouncementPlain;

  /// Badge awarded
  ///
  /// In tr, this message translates to:
  /// **'Yeni rozet kazandın: {badge}'**
  String panelNotificationBadge(String badge);

  /// Badge awarded without name
  ///
  /// In tr, this message translates to:
  /// **'Yeni rozet kazandın'**
  String get panelNotificationBadgePlain;

  /// Comment replied
  ///
  /// In tr, this message translates to:
  /// **'{name} yorumuna yanıt verdi'**
  String panelNotificationCommentReplied(String name);

  /// Comment replied without name
  ///
  /// In tr, this message translates to:
  /// **'Yorumuna yanıt verildi'**
  String get panelNotificationCommentRepliedPlain;

  /// Contest finished without rank
  ///
  /// In tr, this message translates to:
  /// **'Yarışma sona erdi'**
  String get panelNotificationContestEnded;

  /// Contest result
  ///
  /// In tr, this message translates to:
  /// **'Yarışma sona erdi: {rank}. sıra, {score} puan'**
  String panelNotificationContestResult(int rank, String score);

  /// Contest winner
  ///
  /// In tr, this message translates to:
  /// **'Tebrikler! Yarışmayı {rank}. sırada bitirdin.'**
  String panelNotificationContestWinner(int rank);

  /// Follow accepted
  ///
  /// In tr, this message translates to:
  /// **'{name} takip isteğini kabul etti'**
  String panelNotificationFollowAccepted(String name);

  /// Follow accepted without name
  ///
  /// In tr, this message translates to:
  /// **'Takip isteğin kabul edildi'**
  String get panelNotificationFollowAcceptedPlain;

  /// Follow request
  ///
  /// In tr, this message translates to:
  /// **'{name} seni takip etmek istiyor'**
  String panelNotificationFollowRequest(String name);

  /// Follow request without name
  ///
  /// In tr, this message translates to:
  /// **'Yeni bir takip isteğin var'**
  String get panelNotificationFollowRequestPlain;

  /// Unknown notification kind
  ///
  /// In tr, this message translates to:
  /// **'Yeni bildirim'**
  String get panelNotificationGeneric;

  /// Observation in expert review
  ///
  /// In tr, this message translates to:
  /// **'Gözlemin uzman incelemesine gönderildi'**
  String get panelNotificationInReview;

  /// Message received
  ///
  /// In tr, this message translates to:
  /// **'{name} sana mesaj gönderdi'**
  String panelNotificationMessage(String name);

  /// Message received without name
  ///
  /// In tr, this message translates to:
  /// **'Yeni bir mesajın var'**
  String get panelNotificationMessagePlain;

  /// New follower
  ///
  /// In tr, this message translates to:
  /// **'{name} seni takip etmeye başladı'**
  String panelNotificationNewFollower(String name);

  /// New follower without name
  ///
  /// In tr, this message translates to:
  /// **'Yeni bir takipçin var'**
  String get panelNotificationNewFollowerPlain;

  /// Post commented
  ///
  /// In tr, this message translates to:
  /// **'{name} gönderine yorum yaptı'**
  String panelNotificationPostCommented(String name);

  /// Post commented without name
  ///
  /// In tr, this message translates to:
  /// **'Gönderine yorum yapıldı'**
  String get panelNotificationPostCommentedPlain;

  /// Post liked
  ///
  /// In tr, this message translates to:
  /// **'{name} gönderini beğendi'**
  String panelNotificationPostLiked(String name);

  /// Post liked without name
  ///
  /// In tr, this message translates to:
  /// **'Gönderin beğenildi'**
  String get panelNotificationPostLikedPlain;

  /// Observation rejected
  ///
  /// In tr, this message translates to:
  /// **'Gözlemin reddedildi: {reason}'**
  String panelNotificationRejected(String reason);

  /// Verification revoked as duplicate
  ///
  /// In tr, this message translates to:
  /// **'Gözleminin doğrulaması kaldırıldı: kopya fotoğraf'**
  String get panelNotificationRevoked;

  /// Support ticket answered
  ///
  /// In tr, this message translates to:
  /// **'Destek talebin yanıtlandı'**
  String get panelNotificationTicketAnswered;

  /// Observation verified
  ///
  /// In tr, this message translates to:
  /// **'Gözlemin doğrulandı: {species}'**
  String panelNotificationVerified(String species);

  /// Observation verified without species
  ///
  /// In tr, this message translates to:
  /// **'Gözlemin doğrulandı'**
  String get panelNotificationVerifiedPlain;

  /// S22 empty state
  ///
  /// In tr, this message translates to:
  /// **'Henüz bildirimin yok.'**
  String get panelNotificationsEmpty;

  /// S22 read-all action
  ///
  /// In tr, this message translates to:
  /// **'Tümünü okundu işaretle'**
  String get panelNotificationsReadAll;

  /// S22 title
  ///
  /// In tr, this message translates to:
  /// **'Bildirimler'**
  String get panelNotificationsTitle;

  /// S22 unread filter
  ///
  /// In tr, this message translates to:
  /// **'Yalnızca okunmamışlar'**
  String get panelNotificationsUnreadOnly;

  /// Step outcome error
  ///
  /// In tr, this message translates to:
  /// **'Hata'**
  String get panelOutcomeError;

  /// Step outcome failed
  ///
  /// In tr, this message translates to:
  /// **'Başarısız'**
  String get panelOutcomeFailed;

  /// Step outcome inconclusive
  ///
  /// In tr, this message translates to:
  /// **'Belirsiz'**
  String get panelOutcomeInconclusive;

  /// Step outcome passed
  ///
  /// In tr, this message translates to:
  /// **'Geçti'**
  String get panelOutcomePassed;

  /// Step outcome skipped
  ///
  /// In tr, this message translates to:
  /// **'Atlandı'**
  String get panelOutcomeSkipped;

  /// Reason conflict
  ///
  /// In tr, this message translates to:
  /// **'Tahmin ile kullanıcı önerisi çelişiyor'**
  String get panelReasonConflict;

  /// Reason duplicate_conflict
  ///
  /// In tr, this message translates to:
  /// **'Olası kopya fotoğraf'**
  String get panelReasonDuplicateConflict;

  /// Reason exif_location_mismatch
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf konumu uyuşmuyor'**
  String get panelReasonExifMismatch;

  /// Reason low_confidence
  ///
  /// In tr, this message translates to:
  /// **'Düşük güven skoru'**
  String get panelReasonLowConfidence;

  /// Reason media_unavailable
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf okunamadı'**
  String get panelReasonMediaUnavailable;

  /// Reason mock_classifier
  ///
  /// In tr, this message translates to:
  /// **'Test sınıflandırıcısı'**
  String get panelReasonMockClassifier;

  /// Reason no_prediction
  ///
  /// In tr, this message translates to:
  /// **'Model tahmini yok'**
  String get panelReasonNoPrediction;

  /// Reason retries_exhausted
  ///
  /// In tr, this message translates to:
  /// **'Otomatik doğrulama tamamlanamadı'**
  String get panelReasonRetriesExhausted;

  /// All categories chip
  ///
  /// In tr, this message translates to:
  /// **'Tümü'**
  String get panelReviewAll;

  /// Approve button
  ///
  /// In tr, this message translates to:
  /// **'Onayla'**
  String get panelReviewApprove;

  /// Approve confirm
  ///
  /// In tr, this message translates to:
  /// **'Gözlem \"{species}\" olarak onaylanacak.'**
  String panelReviewApproveConfirm(String species);

  /// Approve disabled hint
  ///
  /// In tr, this message translates to:
  /// **'Onaylanacak tür yok; türü düzelt'**
  String get panelReviewApproveDisabled;

  /// Comment field
  ///
  /// In tr, this message translates to:
  /// **'Not (isteğe bağlı)'**
  String get panelReviewComment;

  /// Confirm dialog button
  ///
  /// In tr, this message translates to:
  /// **'Kararı gönder'**
  String get panelReviewConfirm;

  /// Confirm dialog title
  ///
  /// In tr, this message translates to:
  /// **'Kararı onayla'**
  String get panelReviewConfirmTitle;

  /// Correct button
  ///
  /// In tr, this message translates to:
  /// **'Türü düzelt'**
  String get panelReviewCorrect;

  /// Correct confirm
  ///
  /// In tr, this message translates to:
  /// **'Gözlem \"{species}\" olarak düzeltilip onaylanacak.'**
  String panelReviewCorrectConfirm(String species);

  /// Created at
  ///
  /// In tr, this message translates to:
  /// **'Yüklenme zamanı: {date}'**
  String panelReviewCreatedAt(String date);

  /// Decision saved
  ///
  /// In tr, this message translates to:
  /// **'Karar kaydedildi'**
  String get panelReviewDecisionSaved;

  /// Deleted observation
  ///
  /// In tr, this message translates to:
  /// **'silinmiş'**
  String get panelReviewDeleted;

  /// S24 title
  ///
  /// In tr, this message translates to:
  /// **'Gözlem incelemesi'**
  String get panelReviewDetailTitle;

  /// Duplicate copies settled
  ///
  /// In tr, this message translates to:
  /// **'{count} kopya gözlem de reddedildi'**
  String panelReviewDuplicateCopies(int count);

  /// Step duration
  ///
  /// In tr, this message translates to:
  /// **'{ms} ms'**
  String panelReviewDuration(int ms);

  /// S23 empty
  ///
  /// In tr, this message translates to:
  /// **'İnceleme bekleyen gözlem yok.'**
  String get panelReviewEmpty;

  /// EXIF distance
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf konumu farkı: {km} km'**
  String panelReviewExifDistance(int km);

  /// External reference section
  ///
  /// In tr, this message translates to:
  /// **'Dış referans'**
  String get panelReviewExternal;

  /// observation_not_found
  ///
  /// In tr, this message translates to:
  /// **'Bu gözlem artık incelemede değil.'**
  String get panelReviewGone;

  /// Habitat section
  ///
  /// In tr, this message translates to:
  /// **'Habitat'**
  String get panelReviewHabitat;

  /// In season
  ///
  /// In tr, this message translates to:
  /// **'Mevsime uygun'**
  String get panelReviewInSeason;

  /// Inside range
  ///
  /// In tr, this message translates to:
  /// **'Yayılış alanı içinde'**
  String get panelReviewInsideRange;

  /// Location section
  ///
  /// In tr, this message translates to:
  /// **'Konum'**
  String get panelReviewLocation;

  /// External matched
  ///
  /// In tr, this message translates to:
  /// **'Eşleşti'**
  String get panelReviewMatched;

  /// Meta section
  ///
  /// In tr, this message translates to:
  /// **'Bilgiler'**
  String get panelReviewMeta;

  /// No predicted species
  ///
  /// In tr, this message translates to:
  /// **'Model tahmini yok'**
  String get panelReviewNoPrediction;

  /// Expert without specialties
  ///
  /// In tr, this message translates to:
  /// **'Uzmanlık alanın tanımlı değil; yalnızca kategorisiz gözlemleri görürsün.'**
  String get panelReviewNoSpecialties;

  /// External not matched
  ///
  /// In tr, this message translates to:
  /// **'Eşleşmedi'**
  String get panelReviewNotMatched;

  /// Observed at
  ///
  /// In tr, this message translates to:
  /// **'Gözlem zamanı: {date}'**
  String panelReviewObservedAt(String date);

  /// Out of season
  ///
  /// In tr, this message translates to:
  /// **'Mevsim dışı'**
  String get panelReviewOutOfSeason;

  /// species_outside_specialty
  ///
  /// In tr, this message translates to:
  /// **'Bu tür uzmanlık alanının dışında.'**
  String get panelReviewOutsideSpecialty;

  /// own_observation
  ///
  /// In tr, this message translates to:
  /// **'Kendi gözlemini inceleyemezsin.'**
  String get panelReviewOwn;

  /// Prediction section
  ///
  /// In tr, this message translates to:
  /// **'Tahmin'**
  String get panelReviewPrediction;

  /// Distance to range
  ///
  /// In tr, this message translates to:
  /// **'Yayılış alanına {km} km'**
  String panelReviewRangeDistance(int km);

  /// Species reference image
  ///
  /// In tr, this message translates to:
  /// **'Ansiklopedi referans görseli'**
  String get panelReviewReferenceImage;

  /// Region caption
  ///
  /// In tr, this message translates to:
  /// **'Konum bölgesi'**
  String get panelReviewRegion;

  /// Region caption with area
  ///
  /// In tr, this message translates to:
  /// **'Konum bölgesi (yaklaşık {area} km²)'**
  String panelReviewRegionArea(String area);

  /// Reject button
  ///
  /// In tr, this message translates to:
  /// **'Reddet'**
  String get panelReviewReject;

  /// Reject confirm
  ///
  /// In tr, this message translates to:
  /// **'Gözlem \"{reason}\" nedeniyle reddedilecek.'**
  String panelReviewRejectConfirm(String reason);

  /// Reject reason sheet title
  ///
  /// In tr, this message translates to:
  /// **'Ret nedeni'**
  String get panelReviewRejectTitle;

  /// Sensitive chip
  ///
  /// In tr, this message translates to:
  /// **'Hassas'**
  String get panelReviewSensitive;

  /// Similar images section
  ///
  /// In tr, this message translates to:
  /// **'Benzer görseller ({count})'**
  String panelReviewSimilar(int count);

  /// Similarity unknown
  ///
  /// In tr, this message translates to:
  /// **'Benzerlik bilinmiyor'**
  String get panelReviewSimilarUnknown;

  /// Similarity
  ///
  /// In tr, this message translates to:
  /// **'Benzerlik {value}'**
  String panelReviewSimilarity(String value);

  /// species_required
  ///
  /// In tr, this message translates to:
  /// **'Onaylanacak tür yok; türü düzelterek onayla.'**
  String get panelReviewSpeciesRequired;

  /// stale_version
  ///
  /// In tr, this message translates to:
  /// **'Gözlem bu sırada değişti; güncel hali yüklendi.'**
  String get panelReviewStale;

  /// User suggestion
  ///
  /// In tr, this message translates to:
  /// **'Kullanıcı önerisi: {species}'**
  String panelReviewSuggestion(String species);

  /// not_reviewable
  ///
  /// In tr, this message translates to:
  /// **'Bu gözlem için başka bir uzman karar verdi.'**
  String get panelReviewTaken;

  /// S23 title
  ///
  /// In tr, this message translates to:
  /// **'Uzman paneli'**
  String get panelReviewTitle;

  /// Confidence score
  ///
  /// In tr, this message translates to:
  /// **'Toplam skor: {value}'**
  String panelReviewTotalScore(String value);

  /// Trail section
  ///
  /// In tr, this message translates to:
  /// **'Doğrulama geçmişi'**
  String get panelReviewTrail;

  /// External undecided
  ///
  /// In tr, this message translates to:
  /// **'Belirsiz'**
  String get panelReviewUndecided;

  /// unknown_species
  ///
  /// In tr, this message translates to:
  /// **'Seçilen tür artık geçerli değil.'**
  String get panelReviewUnknownSpecies;

  /// Waiting days
  ///
  /// In tr, this message translates to:
  /// **'{count} gündür bekliyor'**
  String panelReviewWaitingDays(int count);

  /// Waiting hours
  ///
  /// In tr, this message translates to:
  /// **'{count} saattir bekliyor'**
  String panelReviewWaitingHours(int count);

  /// Waiting minutes
  ///
  /// In tr, this message translates to:
  /// **'{count} dakikadır bekliyor'**
  String panelReviewWaitingMinutes(int count);

  /// Step aggregate
  ///
  /// In tr, this message translates to:
  /// **'Toplam skor'**
  String get panelStepAggregate;

  /// Step duplicate_check
  ///
  /// In tr, this message translates to:
  /// **'Kopya kontrolü'**
  String get panelStepDuplicate;

  /// Step expert_decision
  ///
  /// In tr, this message translates to:
  /// **'Uzman kararı'**
  String get panelStepExpert;

  /// Step external_reference
  ///
  /// In tr, this message translates to:
  /// **'Dış referans'**
  String get panelStepExternal;

  /// Step habitat_match
  ///
  /// In tr, this message translates to:
  /// **'Habitat uyumu'**
  String get panelStepHabitat;

  /// Step content_moderation
  ///
  /// In tr, this message translates to:
  /// **'İçerik denetimi'**
  String get panelStepModeration;

  /// Step visual_recognition
  ///
  /// In tr, this message translates to:
  /// **'Görsel tanıma'**
  String get panelStepVisual;

  /// ticket_closed
  ///
  /// In tr, this message translates to:
  /// **'Bu talep zaten kapatılmış.'**
  String get panelSupportAlreadyClosed;

  /// Ticket has a staff answer
  ///
  /// In tr, this message translates to:
  /// **'Yanıt geldi'**
  String get panelSupportAnswered;

  /// Body invalid
  ///
  /// In tr, this message translates to:
  /// **'Açıklama 10 ile 5000 karakter arasında olmalı.'**
  String get panelSupportBodyInvalid;

  /// Body field
  ///
  /// In tr, this message translates to:
  /// **'Açıklama'**
  String get panelSupportBodyLabel;

  /// Category abuse
  ///
  /// In tr, this message translates to:
  /// **'Kötüye kullanım'**
  String get panelSupportCategoryAbuse;

  /// Category account
  ///
  /// In tr, this message translates to:
  /// **'Hesap'**
  String get panelSupportCategoryAccount;

  /// Category bug
  ///
  /// In tr, this message translates to:
  /// **'Hata bildirimi'**
  String get panelSupportCategoryBug;

  /// Category picker label
  ///
  /// In tr, this message translates to:
  /// **'Konu'**
  String get panelSupportCategoryLabel;

  /// Category other
  ///
  /// In tr, this message translates to:
  /// **'Diğer'**
  String get panelSupportCategoryOther;

  /// Category missing
  ///
  /// In tr, this message translates to:
  /// **'Bir konu seç.'**
  String get panelSupportCategoryRequired;

  /// Category verification
  ///
  /// In tr, this message translates to:
  /// **'Doğrulama'**
  String get panelSupportCategoryVerification;

  /// Close ticket button
  ///
  /// In tr, this message translates to:
  /// **'Talebi kapat'**
  String get panelSupportClose;

  /// Close ticket dialog text
  ///
  /// In tr, this message translates to:
  /// **'Kapatılan talep yeniden açılamaz.'**
  String get panelSupportCloseMessage;

  /// Close ticket dialog title
  ///
  /// In tr, this message translates to:
  /// **'Talep kapatılsın mı?'**
  String get panelSupportCloseTitle;

  /// Ticket closed snackbar
  ///
  /// In tr, this message translates to:
  /// **'Talep kapatıldı.'**
  String get panelSupportClosed;

  /// Ticket created snackbar
  ///
  /// In tr, this message translates to:
  /// **'Destek talebin gönderildi.'**
  String get panelSupportCreated;

  /// Ticket created date
  ///
  /// In tr, this message translates to:
  /// **'Oluşturulma: {date}'**
  String panelSupportCreatedAt(String date);

  /// Empty support hint
  ///
  /// In tr, this message translates to:
  /// **'Bir sorun yaşarsan buradan bize yazabilirsin.'**
  String get panelSupportEmptyMessage;

  /// Empty support list
  ///
  /// In tr, this message translates to:
  /// **'Henüz destek talebin yok'**
  String get panelSupportEmptyTitle;

  /// New ticket button
  ///
  /// In tr, this message translates to:
  /// **'Yeni talep'**
  String get panelSupportNew;

  /// New ticket title
  ///
  /// In tr, this message translates to:
  /// **'Yeni destek talebi'**
  String get panelSupportNewTitle;

  /// No response yet
  ///
  /// In tr, this message translates to:
  /// **'Henüz yanıt yok. Ekibimiz en kısa sürede dönecek.'**
  String get panelSupportNoResponse;

  /// ticket_not_found
  ///
  /// In tr, this message translates to:
  /// **'Bu talep bulunamadı.'**
  String get panelSupportNotFound;

  /// Response heading
  ///
  /// In tr, this message translates to:
  /// **'Yanıt'**
  String get panelSupportResponseTitle;

  /// Ticket closed
  ///
  /// In tr, this message translates to:
  /// **'Kapatıldı'**
  String get panelSupportStatusClosed;

  /// Ticket in progress
  ///
  /// In tr, this message translates to:
  /// **'İşlemde'**
  String get panelSupportStatusInProgress;

  /// Ticket open
  ///
  /// In tr, this message translates to:
  /// **'Açık'**
  String get panelSupportStatusOpen;

  /// Ticket resolved
  ///
  /// In tr, this message translates to:
  /// **'Çözüldü'**
  String get panelSupportStatusResolved;

  /// Subject invalid
  ///
  /// In tr, this message translates to:
  /// **'Başlık 3 ile 200 karakter arasında olmalı.'**
  String get panelSupportSubjectInvalid;

  /// Subject field
  ///
  /// In tr, this message translates to:
  /// **'Başlık'**
  String get panelSupportSubjectLabel;

  /// Submit ticket
  ///
  /// In tr, this message translates to:
  /// **'Gönder'**
  String get panelSupportSubmit;

  /// Ticket detail title
  ///
  /// In tr, this message translates to:
  /// **'Destek talebi'**
  String get panelSupportTicketTitle;

  /// Support list title
  ///
  /// In tr, this message translates to:
  /// **'Destek talepleri'**
  String get panelSupportTitle;

  /// too_many_open_tickets
  ///
  /// In tr, this message translates to:
  /// **'Çok fazla açık talebin var. Önce birini kapat ya da yanıt bekle.'**
  String get panelSupportTooManyOpen;

  /// Shown when the camera permission was refused
  ///
  /// In tr, this message translates to:
  /// **'Kamera izni kapalı. Fotoğraf çekmek için uygulama ayarlarından kamera iznini açabilir ya da galeriden bir fotoğraf seçebilirsin.'**
  String get permissionCameraDenied;

  /// Body of the camera permission explanation
  ///
  /// In tr, this message translates to:
  /// **'Gözlemini fotoğrafla kaydetmek için kameraya erişmemiz gerekir. Fotoğraf yalnızca sen gönderdiğinde yüklenir. İstersen kamera yerine galeriden bir fotoğraf seçebilirsin.'**
  String get permissionCameraRationaleBody;

  /// Continues from the camera explanation to the system prompt
  ///
  /// In tr, this message translates to:
  /// **'Kamerayı aç'**
  String get permissionCameraRationaleContinue;

  /// Title of the explanation shown before the camera permission prompt
  ///
  /// In tr, this message translates to:
  /// **'Neden kamera?'**
  String get permissionCameraRationaleTitle;

  /// Location row text after the location permission was refused for good
  ///
  /// In tr, this message translates to:
  /// **'Konum izni kapalı. İzni uygulama ayarlarından açabilir ya da konumu haritadan seçebilirsin.'**
  String get permissionLocationDeniedForever;

  /// Opens the app's page in the system settings after a permission was refused
  ///
  /// In tr, this message translates to:
  /// **'Ayarları aç'**
  String get permissionOpenAppSettings;

  /// Opens the device location settings when the location service is off
  ///
  /// In tr, this message translates to:
  /// **'Konum ayarlarını aç'**
  String get permissionOpenLocationSettings;

  /// Snackbar when the system settings could not be opened
  ///
  /// In tr, this message translates to:
  /// **'Ayarlar açılamadı. İzni cihazın ayarlarından verebilirsin.'**
  String get permissionSettingsUnavailable;

  /// Accept request
  ///
  /// In tr, this message translates to:
  /// **'Kabul et'**
  String get socialAccept;

  /// Earned badge marker
  ///
  /// In tr, this message translates to:
  /// **'Kazanıldı'**
  String get socialBadgeEarned;

  /// Badge award date
  ///
  /// In tr, this message translates to:
  /// **'Kazanıldı: {date}'**
  String socialBadgeEarnedOn(String date);

  /// Badge earned several times
  ///
  /// In tr, this message translates to:
  /// **'x{count}'**
  String socialBadgeRepeat(int count);

  /// Empty badges
  ///
  /// In tr, this message translates to:
  /// **'İlk doğrulanmış türünü keşfettiğinde ilk rozetini kazanacaksın.'**
  String get socialBadgesEmpty;

  /// Empty badges of another user
  ///
  /// In tr, this message translates to:
  /// **'Henüz rozet kazanılmamış.'**
  String get socialBadgesEmptyOther;

  /// Badge catalogue title
  ///
  /// In tr, this message translates to:
  /// **'Rozetler'**
  String get socialBadgesTitle;

  /// Block action
  ///
  /// In tr, this message translates to:
  /// **'Engelle'**
  String get socialBlock;

  /// Block confirmation
  ///
  /// In tr, this message translates to:
  /// **'{name} engellensin mi? Birbirinizin içeriğini göremeyeceksiniz ve takip ilişkiniz kalkacak.'**
  String socialBlockConfirm(String name);

  /// Blocked snackbar
  ///
  /// In tr, this message translates to:
  /// **'Kullanıcı engellendi.'**
  String get socialBlockedDone;

  /// Empty blocked list
  ///
  /// In tr, this message translates to:
  /// **'Engellediğin kimse yok.'**
  String get socialBlockedEmpty;

  /// Blocked profile notice
  ///
  /// In tr, this message translates to:
  /// **'Bu kullanıcıyı engelledin.'**
  String get socialBlockedProfile;

  /// Blocked date
  ///
  /// In tr, this message translates to:
  /// **'Engellenme: {date}'**
  String socialBlockedSince(String date);

  /// Blocked list title
  ///
  /// In tr, this message translates to:
  /// **'Engellenen hesaplar'**
  String get socialBlockedTitle;

  /// Badge criterion
  ///
  /// In tr, this message translates to:
  /// **'Bir yarışmada ilk {rank} içinde bitir'**
  String socialCriterionContestTop(int rank);

  /// Badge criterion
  ///
  /// In tr, this message translates to:
  /// **'Bir yarışmayı birinci bitir'**
  String get socialCriterionContestWinner;

  /// Badge criterion
  ///
  /// In tr, this message translates to:
  /// **'{threshold} yarışma kazan'**
  String socialCriterionContestWins(int threshold);

  /// Badge criterion
  ///
  /// In tr, this message translates to:
  /// **'{threshold} endemik tür keşfet'**
  String socialCriterionEndemic(int threshold);

  /// Badge criterion
  ///
  /// In tr, this message translates to:
  /// **'{threshold} farklı tür keşfet'**
  String socialCriterionUniqueSpecies(int threshold);

  /// Badge criterion
  ///
  /// In tr, this message translates to:
  /// **'{category} kategorisinde {threshold} farklı tür'**
  String socialCriterionUniqueSpeciesCategory(String category, int threshold);

  /// Badge criterion
  ///
  /// In tr, this message translates to:
  /// **'{threshold} doğrulanmış gözlem'**
  String socialCriterionVerified(int threshold);

  /// Decline request
  ///
  /// In tr, this message translates to:
  /// **'Reddet'**
  String get socialDecline;

  /// Button to edit profile
  ///
  /// In tr, this message translates to:
  /// **'Profili düzenle'**
  String get socialEditProfile;

  /// Follow button
  ///
  /// In tr, this message translates to:
  /// **'Takip et'**
  String get socialFollow;

  /// Follower removed snackbar
  ///
  /// In tr, this message translates to:
  /// **'Takipçi çıkarıldı.'**
  String get socialFollowerRemoved;

  /// Empty followers
  ///
  /// In tr, this message translates to:
  /// **'Henüz takipçi yok.'**
  String get socialFollowersEmpty;

  /// Followers title
  ///
  /// In tr, this message translates to:
  /// **'Takipçiler'**
  String get socialFollowersTitle;

  /// Empty following
  ///
  /// In tr, this message translates to:
  /// **'Henüz kimse takip edilmiyor.'**
  String get socialFollowingEmpty;

  /// Following state button
  ///
  /// In tr, this message translates to:
  /// **'Takip ediliyor'**
  String get socialFollowingState;

  /// Following title
  ///
  /// In tr, this message translates to:
  /// **'Takip edilenler'**
  String get socialFollowingTitle;

  /// Follows you label
  ///
  /// In tr, this message translates to:
  /// **'Seni takip ediyor'**
  String get socialFollowsYou;

  /// Inventory category section subtitle
  ///
  /// In tr, this message translates to:
  /// **'{species} tür · {observations} gözlem'**
  String socialInventoryCategoryCounts(int species, int observations);

  /// Inventory category whose names the API returns as null (no longer active)
  ///
  /// In tr, this message translates to:
  /// **'Diğer'**
  String get socialInventoryCategoryOther;

  /// Own empty inventory
  ///
  /// In tr, this message translates to:
  /// **'Doğrulanan gözlemlerindeki türler burada kategori kategori listelenecek.'**
  String get socialInventoryEmpty;

  /// Another user's empty inventory (as far as the viewer may see)
  ///
  /// In tr, this message translates to:
  /// **'Görüntülenebilecek doğrulanmış tür yok.'**
  String get socialInventoryEmptyOther;

  /// First observation date of one inventory species row
  ///
  /// In tr, this message translates to:
  /// **'İlk: {date}'**
  String socialInventoryFirstSeen(String date);

  /// Species of a category the inventory does not list (the API lists at most 500)
  ///
  /// In tr, this message translates to:
  /// **'ve {count} tür daha'**
  String socialInventoryMore(int count);

  /// Observation count of one inventory species row
  ///
  /// In tr, this message translates to:
  /// **'{count} gözlem'**
  String socialInventorySpeciesCount(int count);

  /// 404 user_not_found on another user's inventory; the reason is not guessed
  ///
  /// In tr, this message translates to:
  /// **'Bu kullanıcının envanteri görüntülenemiyor.'**
  String get socialInventoryUnavailable;

  /// IUCN status chip
  ///
  /// In tr, this message translates to:
  /// **'IUCN: {code}'**
  String socialIucn(String code);

  /// Empty own journal
  ///
  /// In tr, this message translates to:
  /// **'Doğrulanan gözlemlerin burada kronolojik olarak listelenecek.'**
  String get socialJournalEmpty;

  /// Empty journal of another user
  ///
  /// In tr, this message translates to:
  /// **'Henüz doğrulanmış gözlem yok.'**
  String get socialJournalEmptyOther;

  /// First of species chip
  ///
  /// In tr, this message translates to:
  /// **'İlk keşif'**
  String get socialJournalFirst;

  /// 404 user_not_found on another user's journal; the reason is not guessed
  ///
  /// In tr, this message translates to:
  /// **'Bu kullanıcının ajandası görüntülenemiyor.'**
  String get socialJournalUnavailable;

  /// Menu: app settings
  ///
  /// In tr, this message translates to:
  /// **'Uygulama ayarları'**
  String get socialMenuAppSettings;

  /// Menu: badge catalogue
  ///
  /// In tr, this message translates to:
  /// **'Tüm rozetler'**
  String get socialMenuBadges;

  /// Menu: blocked users
  ///
  /// In tr, this message translates to:
  /// **'Engellenen hesaplar'**
  String get socialMenuBlocked;

  /// Menu: follow requests
  ///
  /// In tr, this message translates to:
  /// **'Takip istekleri'**
  String get socialMenuFollowRequests;

  /// Menu: help
  ///
  /// In tr, this message translates to:
  /// **'Yardım'**
  String get socialMenuHelp;

  /// Menu: events hub
  ///
  /// In tr, this message translates to:
  /// **'Etkinlikler'**
  String get socialMenuHub;

  /// Menu: notifications
  ///
  /// In tr, this message translates to:
  /// **'Bildirimler'**
  String get socialMenuNotifications;

  /// Menu: my reports
  ///
  /// In tr, this message translates to:
  /// **'Şikayetlerim'**
  String get socialMenuReports;

  /// Menu: expert panel
  ///
  /// In tr, this message translates to:
  /// **'Uzman Paneli'**
  String get socialMenuReviewPanel;

  /// Menu: settings
  ///
  /// In tr, this message translates to:
  /// **'Ayarlar'**
  String get socialMenuSettings;

  /// Menu: encyclopedia
  ///
  /// In tr, this message translates to:
  /// **'Tür ansiklopedisi'**
  String get socialMenuSpecies;

  /// Menu: support
  ///
  /// In tr, this message translates to:
  /// **'Destek'**
  String get socialMenuSupport;

  /// Profile menu tooltip
  ///
  /// In tr, this message translates to:
  /// **'Menü'**
  String get socialMenuTooltip;

  /// Message button
  ///
  /// In tr, this message translates to:
  /// **'Mesaj'**
  String get socialMessage;

  /// Button to own observations
  ///
  /// In tr, this message translates to:
  /// **'Gözlemlerim'**
  String get socialMyObservations;

  /// Empty posts tab
  ///
  /// In tr, this message translates to:
  /// **'Henüz gönderi yok.'**
  String get socialPostsEmpty;

  /// 404 user_not_found on another user's posts; the reason is not guessed
  ///
  /// In tr, this message translates to:
  /// **'Bu kullanıcının gönderileri görüntülenemiyor.'**
  String get socialPostsUnavailable;

  /// Private profile notice
  ///
  /// In tr, this message translates to:
  /// **'Bu hesap gizli. Gönderilerini ve gözlemlerini görmek için takip et.'**
  String get socialPrivateProfile;

  /// Followers count label
  ///
  /// In tr, this message translates to:
  /// **'Takipçi'**
  String get socialProfileFollowers;

  /// Following count label
  ///
  /// In tr, this message translates to:
  /// **'Takip'**
  String get socialProfileFollowing;

  /// Posts count label
  ///
  /// In tr, this message translates to:
  /// **'Gönderi'**
  String get socialProfilePosts;

  /// Profile not available
  ///
  /// In tr, this message translates to:
  /// **'Bu profil görüntülenemiyor.'**
  String get socialProfileUnavailable;

  /// Report reason
  ///
  /// In tr, this message translates to:
  /// **'Telif hakkı ihlali'**
  String get socialReasonCopyright;

  /// Report reason
  ///
  /// In tr, this message translates to:
  /// **'Taciz veya zorbalık'**
  String get socialReasonHarassment;

  /// Report reason
  ///
  /// In tr, this message translates to:
  /// **'Uygunsuz içerik'**
  String get socialReasonInappropriate;

  /// Report reason
  ///
  /// In tr, this message translates to:
  /// **'Yanlış bilgi'**
  String get socialReasonMisinformation;

  /// Report reason
  ///
  /// In tr, this message translates to:
  /// **'Diğer'**
  String get socialReasonOther;

  /// Report reason
  ///
  /// In tr, this message translates to:
  /// **'Hassas bir türün konumu paylaşılmış'**
  String get socialReasonSensitiveLocation;

  /// Report reason
  ///
  /// In tr, this message translates to:
  /// **'İstenmeyen içerik (spam)'**
  String get socialReasonSpam;

  /// Remove follower button
  ///
  /// In tr, this message translates to:
  /// **'Çıkar'**
  String get socialRemoveFollower;

  /// Remove follower confirmation
  ///
  /// In tr, this message translates to:
  /// **'{name} takipçilerinden çıkarılsın mı?'**
  String socialRemoveFollowerConfirm(String name);

  /// Report action
  ///
  /// In tr, this message translates to:
  /// **'Şikayet et'**
  String get socialReport;

  /// Report date
  ///
  /// In tr, this message translates to:
  /// **'Gönderildi: {date}'**
  String socialReportCreated(String date);

  /// Report details field
  ///
  /// In tr, this message translates to:
  /// **'Açıklama (isteğe bağlı)'**
  String get socialReportDetails;

  /// Report handled date
  ///
  /// In tr, this message translates to:
  /// **'Sonuçlandı: {date}'**
  String socialReportHandled(String date);

  /// Report reason heading
  ///
  /// In tr, this message translates to:
  /// **'Neden şikayet ediyorsun?'**
  String get socialReportReason;

  /// Report sent snackbar
  ///
  /// In tr, this message translates to:
  /// **'Şikayetin alındı. Moderatörler inceleyecek.'**
  String get socialReportSent;

  /// Report status
  ///
  /// In tr, this message translates to:
  /// **'İşlem yapıldı'**
  String get socialReportStatusActioned;

  /// Report status
  ///
  /// In tr, this message translates to:
  /// **'Sonuçlandı, işlem gerekmedi'**
  String get socialReportStatusDismissed;

  /// Report status
  ///
  /// In tr, this message translates to:
  /// **'Açık'**
  String get socialReportStatusOpen;

  /// Report status
  ///
  /// In tr, this message translates to:
  /// **'İnceleniyor'**
  String get socialReportStatusReviewing;

  /// Report submit
  ///
  /// In tr, this message translates to:
  /// **'Şikayeti gönder'**
  String get socialReportSubmit;

  /// Report sheet title
  ///
  /// In tr, this message translates to:
  /// **'Şikayet et'**
  String get socialReportTitle;

  /// Empty my reports
  ///
  /// In tr, this message translates to:
  /// **'Henüz şikayette bulunmadın.'**
  String get socialReportsEmpty;

  /// My reports title
  ///
  /// In tr, this message translates to:
  /// **'Şikayetlerim'**
  String get socialReportsTitle;

  /// Request accepted snackbar
  ///
  /// In tr, this message translates to:
  /// **'İstek kabul edildi.'**
  String get socialRequestAccepted;

  /// Request declined snackbar
  ///
  /// In tr, this message translates to:
  /// **'İstek reddedildi.'**
  String get socialRequestDeclined;

  /// Pending follow request button
  ///
  /// In tr, this message translates to:
  /// **'İstek gönderildi'**
  String get socialRequested;

  /// No follow requests
  ///
  /// In tr, this message translates to:
  /// **'Bekleyen takip isteği yok.'**
  String get socialRequestsEmpty;

  /// Follow requests title
  ///
  /// In tr, this message translates to:
  /// **'Takip istekleri'**
  String get socialRequestsTitle;

  /// Active months heading
  ///
  /// In tr, this message translates to:
  /// **'Görülebildiği aylar'**
  String get socialSpeciesActiveMonths;

  /// All categories chip
  ///
  /// In tr, this message translates to:
  /// **'Tümü'**
  String get socialSpeciesAll;

  /// Bookmark species tooltip
  ///
  /// In tr, this message translates to:
  /// **'Türü kaydet'**
  String get socialSpeciesBookmark;

  /// Species bookmarked snackbar
  ///
  /// In tr, this message translates to:
  /// **'Tür kaydedildi.'**
  String get socialSpeciesBookmarked;

  /// Empty browse
  ///
  /// In tr, this message translates to:
  /// **'Bu kategoride henüz tür yok.'**
  String get socialSpeciesEmptyBrowse;

  /// Empty search
  ///
  /// In tr, this message translates to:
  /// **'\"{query}\" için sonuç bulunamadı.'**
  String socialSpeciesEmptySearch(String query);

  /// Endemic filter chip
  ///
  /// In tr, this message translates to:
  /// **'Endemik'**
  String get socialSpeciesEndemic;

  /// Endemic region
  ///
  /// In tr, this message translates to:
  /// **'Endemik bölge: {region}'**
  String socialSpeciesEndemicRegion(String region);

  /// GBIF link
  ///
  /// In tr, this message translates to:
  /// **'GBIF kaydı'**
  String get socialSpeciesGbif;

  /// Species 404
  ///
  /// In tr, this message translates to:
  /// **'Tür bulunamadı.'**
  String get socialSpeciesNotFound;

  /// Public observations heading
  ///
  /// In tr, this message translates to:
  /// **'Herkese açık gözlemler'**
  String get socialSpeciesObservations;

  /// No public observations
  ///
  /// In tr, this message translates to:
  /// **'Bu türün henüz herkese açık gözlemi yok.'**
  String get socialSpeciesObservationsEmpty;

  /// S11 action opening capture with the species preselected
  ///
  /// In tr, this message translates to:
  /// **'Bunu gözlemledim'**
  String get socialSpeciesObserve;

  /// Photo credit
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf: {attribution} ({license})'**
  String socialSpeciesPhotoCredit(String attribution, String license);

  /// Photo credit without licence
  ///
  /// In tr, this message translates to:
  /// **'Fotoğraf: {attribution}'**
  String socialSpeciesPhotoCreditShort(String attribution);

  /// Opens the photo source
  ///
  /// In tr, this message translates to:
  /// **'Kaynağı aç'**
  String get socialSpeciesPhotoSource;

  /// Protected filter chip
  ///
  /// In tr, this message translates to:
  /// **'Koruma altında'**
  String get socialSpeciesProtected;

  /// Rarity heading
  ///
  /// In tr, this message translates to:
  /// **'Nadirlik'**
  String get socialSpeciesRarity;

  /// Encyclopedia search hint
  ///
  /// In tr, this message translates to:
  /// **'Tür ara'**
  String get socialSpeciesSearchHint;

  /// Search needs two characters
  ///
  /// In tr, this message translates to:
  /// **'Aramak için en az 2 harf yaz'**
  String get socialSpeciesSearchMin;

  /// Sensitive species note
  ///
  /// In tr, this message translates to:
  /// **'Hassas tür: konumu genelleştirilir'**
  String get socialSpeciesSensitive;

  /// S11 action opening the map filtered to the species
  ///
  /// In tr, this message translates to:
  /// **'Haritada göster'**
  String get socialSpeciesShowOnMap;

  /// Taxonomy heading
  ///
  /// In tr, this message translates to:
  /// **'Sınıflandırma'**
  String get socialSpeciesTaxonomy;

  /// Encyclopedia title
  ///
  /// In tr, this message translates to:
  /// **'Tür ansiklopedisi'**
  String get socialSpeciesTitle;

  /// Remove species bookmark tooltip
  ///
  /// In tr, this message translates to:
  /// **'Kayıtlı türlerden çıkar'**
  String get socialSpeciesUnbookmark;

  /// Species bookmark removed snackbar
  ///
  /// In tr, this message translates to:
  /// **'Tür kaydedilenlerden çıkarıldı.'**
  String get socialSpeciesUnbookmarked;

  /// Badges tab
  ///
  /// In tr, this message translates to:
  /// **'Rozetler'**
  String get socialTabBadges;

  /// S12/S13 tab with the per-category species breakdown
  ///
  /// In tr, this message translates to:
  /// **'Envanter'**
  String get socialTabInventory;

  /// Journal tab
  ///
  /// In tr, this message translates to:
  /// **'Ajanda'**
  String get socialTabJournal;

  /// Posts tab
  ///
  /// In tr, this message translates to:
  /// **'Gönderiler'**
  String get socialTabPosts;

  /// Saved tab
  ///
  /// In tr, this message translates to:
  /// **'Kaydedilenler'**
  String get socialTabSaved;

  /// Report target
  ///
  /// In tr, this message translates to:
  /// **'Yorum'**
  String get socialTargetComment;

  /// Report target
  ///
  /// In tr, this message translates to:
  /// **'Mesaj'**
  String get socialTargetMessage;

  /// Report target
  ///
  /// In tr, this message translates to:
  /// **'Gözlem'**
  String get socialTargetObservation;

  /// Report target
  ///
  /// In tr, this message translates to:
  /// **'Gönderi'**
  String get socialTargetPost;

  /// Report target
  ///
  /// In tr, this message translates to:
  /// **'Kullanıcı'**
  String get socialTargetUser;

  /// Class
  ///
  /// In tr, this message translates to:
  /// **'Sınıf'**
  String get socialTaxonClass;

  /// Family
  ///
  /// In tr, this message translates to:
  /// **'Familya'**
  String get socialTaxonFamily;

  /// Genus
  ///
  /// In tr, this message translates to:
  /// **'Cins'**
  String get socialTaxonGenus;

  /// Kingdom
  ///
  /// In tr, this message translates to:
  /// **'Âlem'**
  String get socialTaxonKingdom;

  /// Order
  ///
  /// In tr, this message translates to:
  /// **'Takım'**
  String get socialTaxonOrder;

  /// Phylum
  ///
  /// In tr, this message translates to:
  /// **'Şube'**
  String get socialTaxonPhylum;

  /// Taxon rank
  ///
  /// In tr, this message translates to:
  /// **'Basamak'**
  String get socialTaxonRank;

  /// S11 taxonomy: value of the rank row for taxon_rank 'class'
  ///
  /// In tr, this message translates to:
  /// **'Sınıf'**
  String get socialTaxonRankClass;

  /// S11 taxonomy: value of the rank row for taxon_rank 'family'
  ///
  /// In tr, this message translates to:
  /// **'Familya'**
  String get socialTaxonRankFamily;

  /// S11 taxonomy: value of the rank row for taxon_rank 'form'
  ///
  /// In tr, this message translates to:
  /// **'Form'**
  String get socialTaxonRankForm;

  /// S11 taxonomy: value of the rank row for taxon_rank 'genus'
  ///
  /// In tr, this message translates to:
  /// **'Cins'**
  String get socialTaxonRankGenus;

  /// S11 taxonomy: value of the rank row for taxon_rank 'kingdom'
  ///
  /// In tr, this message translates to:
  /// **'Âlem'**
  String get socialTaxonRankKingdom;

  /// S11 taxonomy: value of the rank row for taxon_rank 'order'
  ///
  /// In tr, this message translates to:
  /// **'Takım'**
  String get socialTaxonRankOrder;

  /// S11 taxonomy: value of the rank row for taxon_rank 'phylum'
  ///
  /// In tr, this message translates to:
  /// **'Şube'**
  String get socialTaxonRankPhylum;

  /// S11 taxonomy: value of the rank row for taxon_rank 'species'
  ///
  /// In tr, this message translates to:
  /// **'Tür'**
  String get socialTaxonRankSpecies;

  /// S11 taxonomy: value of the rank row for taxon_rank 'subspecies'
  ///
  /// In tr, this message translates to:
  /// **'Alttür'**
  String get socialTaxonRankSubspecies;

  /// S11 taxonomy: value of the rank row for taxon_rank 'variety'
  ///
  /// In tr, this message translates to:
  /// **'Varyete'**
  String get socialTaxonRankVariety;

  /// Badge tier
  ///
  /// In tr, this message translates to:
  /// **'Bronz'**
  String get socialTierBronze;

  /// Badge tier
  ///
  /// In tr, this message translates to:
  /// **'Altın'**
  String get socialTierGold;

  /// Badge tier
  ///
  /// In tr, this message translates to:
  /// **'Platin'**
  String get socialTierPlatinum;

  /// Badge tier
  ///
  /// In tr, this message translates to:
  /// **'Gümüş'**
  String get socialTierSilver;

  /// Badge tier
  ///
  /// In tr, this message translates to:
  /// **'Özel'**
  String get socialTierSpecial;

  /// Journal endemic species
  ///
  /// In tr, this message translates to:
  /// **'{count} endemik'**
  String socialTotalsEndemic(int count);

  /// Journal first sightings
  ///
  /// In tr, this message translates to:
  /// **'{count} ilk keşif'**
  String socialTotalsFirst(int count);

  /// Journal total observations
  ///
  /// In tr, this message translates to:
  /// **'{count} gözlem'**
  String socialTotalsObservations(int count);

  /// Journal unique species
  ///
  /// In tr, this message translates to:
  /// **'{count} tür'**
  String socialTotalsSpecies(int count);

  /// Unblock action
  ///
  /// In tr, this message translates to:
  /// **'Engeli kaldır'**
  String get socialUnblock;

  /// Unblocked snackbar
  ///
  /// In tr, this message translates to:
  /// **'Engel kaldırıldı.'**
  String get socialUnblockedDone;

  /// Unfollow confirm button
  ///
  /// In tr, this message translates to:
  /// **'Takibi bırak'**
  String get socialUnfollow;

  /// Unfollow confirmation
  ///
  /// In tr, this message translates to:
  /// **'{name} takipten çıkarılsın mı?'**
  String socialUnfollowConfirm(String name);

  /// Semantics of the progress ring on the Ekle tab without a percentage
  ///
  /// In tr, this message translates to:
  /// **'Gözlem gönderiliyor'**
  String get uploadBusySemantics;

  /// Snackbar when an upload finished while another tab was shown
  ///
  /// In tr, this message translates to:
  /// **'Gözlemin alındı, doğrulanıyor.'**
  String get uploadDoneInBackground;

  /// Snackbar when an upload failed while another tab was shown
  ///
  /// In tr, this message translates to:
  /// **'Gözlemin gönderilemedi.'**
  String get uploadFailedInBackground;

  /// Semantics of the error mark on the Ekle tab
  ///
  /// In tr, this message translates to:
  /// **'Gözlem gönderilemedi'**
  String get uploadFailedSemantics;

  /// Semantics of the progress ring on the Ekle tab with a known percentage
  ///
  /// In tr, this message translates to:
  /// **'Gözlem yükleniyor, yüzde {percent}'**
  String uploadInProgressSemantics(int percent);

  /// Minimises the upload progress sheet; the upload goes on while the user uses other tabs
  ///
  /// In tr, this message translates to:
  /// **'Arka planda sürdür'**
  String get uploadMinimize;

  /// Snackbar action opening the Ekle tab after a failed upload
  ///
  /// In tr, this message translates to:
  /// **'Aç'**
  String get uploadShowCapture;

  /// Snackbar action opening the observation just sent
  ///
  /// In tr, this message translates to:
  /// **'Göster'**
  String get uploadShowObservation;
}

class _AppLocalizationsDelegate
    extends LocalizationsDelegate<AppLocalizations> {
  const _AppLocalizationsDelegate();

  @override
  Future<AppLocalizations> load(Locale locale) {
    return SynchronousFuture<AppLocalizations>(lookupAppLocalizations(locale));
  }

  @override
  bool isSupported(Locale locale) =>
      <String>['tr'].contains(locale.languageCode);

  @override
  bool shouldReload(_AppLocalizationsDelegate old) => false;
}

AppLocalizations lookupAppLocalizations(Locale locale) {
  // Lookup logic when only language code is specified.
  switch (locale.languageCode) {
    case 'tr':
      return AppLocalizationsTr();
  }

  throw FlutterError(
    'AppLocalizations.delegate failed to load unsupported locale "$locale". This is likely '
    'an issue with the localizations generation tool. Please file an issue '
    'on GitHub with a reproducible sample app and the gen-l10n configuration '
    'that was used.',
  );
}
