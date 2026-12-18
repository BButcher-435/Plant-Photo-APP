# API eksikleri

Demo uygulamasının ihtiyaç duyduğu ama `api/openapi_phase4.json`
sözleşmesinde bulunmayan yetenekler. Her birim kendi maddelerini bu
dosyanın sonuna ekler. Biçim:

```
### <kısa başlık>
- Gereken: <hangi ekran neyi göstermek/yapmak istiyor>
- Mevcut API: <ilgili işlemler ve neden yetmediği>
- Geçici çözüm: <FakeApi davranışı, HTTP modunda arayüzde ne gizleniyor>
- Önerilen sözleşme: <yöntem, yol, yanıt alanları; yalnızca öneri>
- İlk görüldüğü kilometre taşı: Dx
```

## found-ui

Temel arayüz birimi API çağrısı yapmıyor; bu birim için eksik yok.

## found-data

### Hücre sınırı yanıtlarda yok
- Gereken: Gözlem ayrıntısı (S09) ve harita (S06) genelleştirilmiş konumu
  altıgen hücre çokgeni olarak çizmek istiyor.
- Mevcut API: `ObservationLocationOut.cell` yalnız `{h3, resolution}` ve
  hücre merkezini (`latitude`, `longitude`) veriyor. Demo kararı gereği
  cihazda H3 hesabı yapılmıyor, bu yüzden sınır çıkarılamıyor.
- Geçici çözüm: Hücre merkezinin çevresine çözünürlüğe göre boyutlanan bir
  daire çiziliyor; sahte sunucu sahte hücre kimlikleri ve merkezleri
  döndürüyor.
- Önerilen sözleşme: `H3CellOut` içine isteğe bağlı `boundary:
  [[lat, lng], ...]` (6 köşe) alanı.
- İlk görüldüğü kilometre taşı: D0

### Kullanılmayan yükleme niyetinin iptali yok
- Gereken: Kullanıcı yüklemeyi iptal ettiğinde açılmış niyetin serbest
  bırakılması (saatlik `media-upload` sınırını boşa harcamamak için).
- Mevcut API: `POST /media/uploads` dışında medya işlemi yok; niyetler
  sunucuda kendiliğinden sona eriyor.
- Geçici çözüm: İstemci yalnızca gerektiğinde yeni niyet açıyor (depolama
  403'ünde en çok bir kez).
- Önerilen sözleşme: `DELETE /media/uploads/{media_id}` (204).
- İlk görüldüğü kilometre taşı: D0

## w1-account

### Konum hassasiyeti uygulamasının sonucu izlenemiyor
- Gereken: Gizlilik ekranı "Mevcut gözlemlerime de uygula" işleminin
  bittiğini ve kaç gözlemin değiştiğini göstermek istiyor.
- Mevcut API: `POST /settings/location-precision/apply` yalnız
  `{status: "scheduled"}` döndürüyor; işin durumu için bir uç nokta yok.
- Geçici çözüm: Arayüz "uygulanıyor, birkaç dakika sürebilir" diyor;
  sahte mod işi anında yapıyor.
- Önerilen sözleşme: `GET /settings/location-precision/apply` ->
  `{status: scheduled|running|done, updated_count}`.
- İlk görüldüğü kilometre taşı: D8

## w1-messages

### Kullanıcı arama yok (yalnız tam kullanıcı adı)
- Gereken: "Yeni mesaj" ekranında yazmaya başlayınca eşleşen kullanıcıları
  listelemek.
- Mevcut API: `GET /users/lookup?username=` yalnız tam kullanıcı adıyla tek
  profil döndürüyor; ad ya da önekle arama yok.
- Geçici çözüm: İletişim kutusu tam kullanıcı adı istiyor; bulunamazsa
  "Bu kullanıcı adıyla bir hesap bulunamadı." gösteriliyor. Asıl giriş
  noktası profil ekranındaki mesaj düğmesi.
- Önerilen sözleşme: `GET /users/search?q=&limit=&cursor=` ->
  `CursorPage[PublicUserOut]` (engellenenler ve dondurulmuşlar hariç).
- İlk görüldüğü kilometre taşı: D7

## w1-feed

### Yorum düzenleme yok
- Gereken: Gönderi ayrıntısında kullanıcının kendi yorumunu düzeltmesi.
- Mevcut API: Yorumlar için yalnız `POST /posts/{post_id}/comments`,
  `GET .../comments`, `GET /comments/{comment_id}/replies` ve
  `DELETE /comments/{comment_id}` var; `PATCH` yok.
- Geçici çözüm: Arayüzde "Düzenle" yok; kullanıcı yorumu silip yeniden
  yazabiliyor.
- Önerilen sözleşme: `PATCH /comments/{comment_id}` `{body}` ->
  `CommentOut`.
- İlk görüldüğü kilometre taşı: D2

### Gönderi fotoğraflarının süresi dolan bağlantıları tek tek yenilenemiyor
- Gereken: Akışta uzun süre açık kalan fotoğraf gönderilerinin önceden
  imzalanmış (`X-Amz-Signature`, yaklaşık 300 s) bağlantıları dolunca
  yalnız o gönderinin bağlantılarını tazelemek.
- Mevcut API: `GET /posts/{post_id}` gönderinin tamamını döndürüyor
  (yeterli ama her fotoğraf hatasında tam gönderi isteği gerekir); akış
  sayfası yeniden yüklenmeden toplu tazeleme yok.
- Geçici çözüm: Fotoğraf yüklenemezse "Fotoğraf yüklenemedi" yer tutucusu
  görünüyor; aşağı çekip yenileme ve gönderi ayrıntısı yeni bağlantı
  getiriyor.
- Önerilen sözleşme: gerek yok; istemci tarafında `GET /posts/{post_id}`
  ile otomatik tazeleme sonraki sürümde eklenebilir.
- İlk görüldüğü kilometre taşı: D2

## w1-capture

Bu birim için yeni eksik yok. S09 ve S07 akışı yalnız sözleşmedeki
işlemleri kullanıyor; genelleştirilmiş konumun çokgen yerine daire olarak
çizilmesi found-data'nın "Hücre sınırı yanıtlarda yok" maddesine dayanıyor,
kullanılmayan yükleme niyeti de aynı birimin "Kullanılmayan yükleme
niyetinin iptali yok" maddesine.

## w2-map

### "Burada keşfedilebilir" ve "Son gözlemler" cihaz hücresi olmadan kullanılamıyor
- Gereken: S06 alt sayfası (keşfedilebilir türler ve yakındaki son
  gözlemler) ve "Konumuma git" düğmesi.
- Mevcut API: `GET /map/discoverable` ve `GET /map/recent` zorunlu `near`
  (cihazda hesaplanan çözünürlük 5-7 H3 hücresi) istiyor. Demo kararı
  gereği cihazda H3 hesabı yok ve `near` hiç gönderilmiyor; görünür alan
  (`bbox`) ya da harita merkezi bu işlemlere verilemiyor.
- Geçici çözüm: Alt sayfa, iki sekmesi ve "Konumuma git" düğmesi
  gösterilmiyor; harita Türkiye'de (zoom 5) açılıyor. Sahte sunucuda da bu
  işlemler yok.
- Önerilen sözleşme: iki işleme `near` yerine kullanılabilen isteğe bağlı
  `bbox` (`min_lon,min_lat,max_lon,max_lat`, harita görünümü; kişisel veri
  değil) parametresi; sunucu merkez hücreyi kendisi hesaplar.
- İlk görüldüğü kilometre taşı: D5

### Isı haritası ve küme hücrelerinin sınırı yok
- Gereken: `/map/heatmap` hücrelerini ve genelleştirilmiş harita
  noktalarını altıgen olarak çizmek.
- Mevcut API: `HeatmapCellOut` ve `MapClusterOut` yalnız `h3`, `count` ve
  `center` veriyor; `MapPointOut.cell` yalnız hücre kimliği.
- Geçici çözüm: found-data'nın "Hücre sınırı yanıtlarda yok" maddesindeki
  gibi hücre merkezi çevresinde çözünürlüğe göre boyutlanan daireler
  (küçük yakınlaştırmada en az birkaç piksel) çiziliyor.
- Önerilen sözleşme: hücre nesnelerine isteğe bağlı `boundary` (6 köşe).
- İlk görüldüğü kilometre taşı: D5

## w2-panel

### Destek talebinde yazışma yok
- Gereken: destek talebi ayrıntısında kullanıcı ile ekip arasında birden
  çok mesajlı yazışma ve kullanıcının talebe ek açıklama yazabilmesi.
- Mevcut API: `TicketOut` yalnız tek bir `response` alanı taşıyor; talebe
  mesaj ekleyen ya da talebi düzenleyen bir kullanıcı işlemi yok
  (`PATCH` yalnız `/admin/support/tickets/{ticket_id}` altında).
- Geçici çözüm: ayrıntı ekranı talebin metnini ve varsa tek ekip
  yanıtını gösteriyor; ek bilgi için yeni talep açılıyor.
- Önerilen sözleşme: `GET|POST /support/tickets/{ticket_id}/messages`
  (`{id, author: "user"|"staff", body, created_at}`, imleçli liste).
- İlk görüldüğü kilometre taşı: D8

### Uzman incelemesinde bölge sınırı yok
- Gereken: S24'te `location.region` altıgeninin çokgen olarak çizilmesi.
- Mevcut API: `ReviewRegionOut` yalnız `h3`, `resolution` ve `center`
  veriyor; cihazda H3 hesabı yok (demo kararı).
- Geçici çözüm: found-data'nın "Hücre sınırı yanıtlarda yok" maddesindeki
  gibi bölge merkezinin çevresinde çözünürlüğe göre boyutlanan yarı saydam
  daire (`location.cell`), iğne yok; altında "Konum bölgesi (yaklaşık
  36 km²)".
- Önerilen sözleşme: `ReviewRegionOut` için isteğe bağlı `boundary`
  (6 köşe).
- İlk görüldüğü kilometre taşı: D8

## w2-social

### Engellenen kullanıcının profilinde engel durumu yok
- Gereken: S13 bir kullanıcıyı engelledikten sonra (ya da engelli bir
  kullanıcıya bağlantıdan gelindiğinde) "Bu kullanıcıyı engelledin" ve
  "Engeli kaldır" göstermek istiyor.
- Mevcut API: `GET /users/{user_id}` engel ilişkisinde 404
  `user_not_found` döndürüyor; `ProfileOut` içinde `viewer_blocked` gibi
  bir alan yok. Engel durumu yalnız `GET /me/blocks` taranarak bulunabilir.
- Geçici çözüm: Bu oturumda engellenen kullanıcılar yerelde tutulup
  profilde engeli kaldırma sunuluyor; diğer durumlarda "Bu profil
  görüntülenemiyor." ve kalıcı liste "Engellenen hesaplar" ekranında.
- Önerilen sözleşme: `GET /users/{user_id}/block` -> `{blocked: bool}`
  (tür yer imindeki gibi) ya da engelleyen için 404 yerine
  `ProfileOut.viewer_blocked: true` olan küçük bir profil.
- İlk görüldüğü kilometre taşı: D6

### Şikâyetlerim listesinde hedefin önizlemesi yok
- Gereken: "Şikayetlerim" her satırda neyin şikâyet edildiğini (kullanıcı
  adı, gönderi/yorum metninin başı) göstermek istiyor.
- Mevcut API: `MyReportOut` yalnız `target_type` ve `target_id` taşıyor;
  önizleme yalnız yönetici uç noktasında (`ReportTargetPreviewOut`).
- Geçici çözüm: Satırda hedef türü, neden, durum ve tarihler gösteriliyor.
- Önerilen sözleşme: `MyReportOut.target_preview` (yönetici
  önizlemesinin raporlayana görünür, kısaltılmış hâli) ya da `null`.
- İlk görüldüğü kilometre taşı: D6

## w2-hub

Bu birim için yeni eksik yok. S15-S20 yalnız sözleşmedeki okuma
işlemlerini ve `POST /contests/{slug}/join` işlemini kullanıyor; S19 için
Faz 4'teki `GET /announcements/{announcement_id}` kullanılıyor (API_NOTES.md
15.2'deki "tek duyuru uç noktası yok" notu Faz 4 ile geçersiz).

## İyileştirme i-h3: kapanan maddeler (2026-12-18)

- "Hücre sınırı yanıtlarda yok", "Isı haritası ve küme hücrelerinin sınırı
  yok" ve inceleme bölgesinin daire olarak çizilmesi: cihazda `h3_flutter`
  ile sınırlar hesaplanıyor, hücreler altıgen çiziliyor. API değişikliği
  gerekmiyor (yerel kütüphane yüklenemezse daire geri dönüşü duruyor).
- "'Burada keşfedilebilir' ve 'Son gözlemler' cihaz hücresi olmadan
  kullanılamıyor": `near` artık cihazda hesaplanıyor (kullanıcının
  çözünürlük 6 hücresi ya da harita merkezinin hücresi); iki sekme haritada
  kullanılıyor. Önerilen `center` parametresine gerek kalmadı.

## İyileştirme r-profile: envanter (2026-12-18)

### Envanter satırlarında tür görseli yok
- Gereken: S12/S13 "Envanter" sekmesindeki tür satırları tür ansiklopedisi
  kartları gibi küçük bir görsel göstermek istiyor.
- Mevcut API: `JournalSpeciesTallyOut.species` bir `ObservationSpeciesOut`;
  `cover_image_url` yok (yalnız `SpeciesSummary` ve `SpeciesDetail`
  taşıyor).
- Geçici çözüm: Bölüm başlığında kategori simgesi; satırda ad, bilimsel
  ad, ilk gözlem tarihi, gözlem sayısı ve "Endemik" / "Koruma altında"
  çipleri. Görsel için her tür ayrıca istenmiyor.
- Önerilen sözleşme: `JournalSpeciesTallyOut.species` için
  `cover_image_url` (null olabilir) taşıyan bir tür özeti.
- İlk görüldüğü kilometre taşı: M6

### Kategori başına 500'den fazla tür sayfalanamıyor
- Gereken: Bir kategoride 500'den fazla tür gözlemlemiş kullanıcının
  envanteri bütün türleri listelemek istiyor.
- Mevcut API: `GET /journal/summary` kategori başına en çok 500 türü
  (en eskiden yeniye) döndürüyor; `unique_species` doğru sayıyı veriyor,
  kalanlar için imleç ya da kategori süzgeci yok.
- Geçici çözüm: Bölümün sonunda "ve {n} tür daha" yazıyor; ajanda
  sekmesi bütün gözlemleri sayfalı listelediği için tek tek ulaşılabiliyor.
- Önerilen sözleşme: `GET /journal/summary?category=<code>&cursor=` ile
  tek kategorinin türleri sayfalı.
- İlk görüldüğü kilometre taşı: M6

## m-moderator: moderatör paneli (2026-12-18)

### Doğrudan yasaklamada gerekçe alanı yok
- Gereken: Moderatör bir hesabı doğrudan yasaklarken ya da yasağı
  kaldırırken gerekçesini kaydetmek istiyor.
- Mevcut API: `POST /admin/users/{user_id}/ban` ve `/unban` gövde almıyor;
  gerekçe yalnız şikâyet çözümünde (`ResolveRequest.note`, `ban_user`)
  ve gönderi/yorum kaldırmada (`ModerationNoteIn.note`) saklanıyor.
- Geçici çözüm: Doğrudan yasak onay penceresinde not alanı yok; pencere
  gerekçenin şikâyet kararının notuna yazılmasını öneriyor ("Kaldır ve
  hesabı yasakla" kararı notu saklar).
- Önerilen sözleşme: iki uç noktaya isteğe bağlı `ModerationNoteIn`
  gövdesi ve yasak kaydının moderatöre gösterilmesi.
- İlk görüldüğü kilometre taşı: Faz 5 (moderatör paneli)

### Yasaklı hesapların listesi yok
- Gereken: Moderatör yasakladığı hesapları görüp yasağı kaldırabilmek
  istiyor.
- Mevcut API: Yasaklı hesap listesi yok; yasak yalnız bir şikâyetin
  `target_owner.status` alanından görülüp kaldırılabiliyor.
- Geçici çözüm: Yasağı kaldır düğmesi şikâyet ayrıntısında, sahibi yasaklı
  olan şikâyetlerde (işlem yapılanlar listesinden de açılabiliyor).
- Önerilen sözleşme: `GET /admin/users?status=banned` (imleçli).
- İlk görüldüğü kilometre taşı: Faz 5 (moderatör paneli)
