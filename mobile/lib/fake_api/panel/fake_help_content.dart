/// Help texts of the fake server (`GET /help/guide`,
/// `GET /help/verification-rules`), in the API's Turkish wording.
library;

/// `HelpGuideOut` of the fake server.
const Map<String, Object?> fakeHelpGuideJson = {
  'lang': 'tr',
  'version': '1',
  'sections': [
    {
      'id': 'getting_started',
      'title': "Circuif'e hoş geldin",
      'body':
          'Circuif, doğada karşılaştığın bitkileri, hayvanları, ağaçları, '
          'böcekleri, kayaçları ve dağları fotoğraflayıp doğrulanmış bir doğa '
          'kütüphanesine dönüştürdüğün bir topluluktur.\n\n'
          '- **Keşfet:** Haritada yakındaki doğrulanmış gözlemleri gör.\n'
          '- **Paylaş:** Gözlemini yükle, doğrulansın ve ajandana eklensin.\n'
          '- **Yarış:** Yarışmalara katıl, rozet kazan.',
    },
    {
      'id': 'upload',
      'title': 'Gözlem yükleme',
      'body':
          '1. Fotoğrafı çek ya da galeriden seç.\n'
          '2. Konum, fotoğrafın konum bilgisinden ya da cihazından alınır; '
          'gerekirse haritada düzeltebilirsin.\n'
          '3. İstersen kısa bir not ekle ve gönder.\n\n'
          'Gözlemin önce **beklemede** olur, ardından otomatik doğrulamadan '
          'geçer.',
    },
    {
      'id': 'location_privacy',
      'title': 'Konum gizliliği',
      'body':
          'Ham GPS konumun hiçbir zaman başka kullanıcılara gösterilmez.\n\n'
          '- **Tam konum:** Hassas olmayan türlerde nokta olarak gösterilir.\n'
          '- **Genelleştirilmiş:** Konum birkaç kilometrelik bir hücre olarak '
          'gösterilir.\n'
          '- **Gizli:** Konum hiç gösterilmez.\n\n'
          'Endemik, korunan ya da tehdit altındaki türlerin konumu her zaman '
          'en az genelleştirilmiş gösterilir.',
    },
    {
      'id': 'verification',
      'title': 'Tür doğrulama',
      'body':
          'Her gözlem otomatik bir doğrulama hattından geçer: içerik denetimi, '
          'kopya fotoğraf kontrolü, görsel tür tanıma, habitat ve mevsim '
          'uyumu ve bir dış referans kaynağıyla karşılaştırma. Toplam güven '
          'puanı eşiği geçerse gözlem doğrulanır; belirsiz kalırsa bir uzman '
          'inceler.',
    },
    {
      'id': 'support',
      'title': 'Destek',
      'body':
          'Bir sorun yaşarsan Yardım > Destek bölümünden bir destek talebi '
          'aç: konuyu seç, kısa bir başlık ve açıklama yaz. Ekibin yanıtı '
          'talebinde görünür ve sana bildirim gelir.',
    },
  ],
};

/// `VerificationRulesOut` of the fake server.
const Map<String, Object?> fakeVerificationRulesJson = {
  'lang': 'tr',
  'version': '1',
  'rules': [
    {
      'name': 'content_moderation',
      'version': '1',
      'step': 'content_moderation',
      'on_error': 'skip',
      'weight': null,
      'title': 'İçerik denetimi',
      'description':
          'Fotoğrafın okunabilir, yeterli kalitede ve doğaya ait olup '
          'olmadığı kontrol edilir. Bu kontrol puana katılmaz; geçilmesi '
          'gereken bir ön koşuldur.',
    },
    {
      'name': 'duplicate_check',
      'version': '2',
      'step': 'duplicate_check',
      'on_error': 'retry',
      'weight': null,
      'title': 'Kopya fotoğraf kontrolü',
      'description':
          'Fotoğrafın daha önce yüklenmiş bir gözlemin ya da ansiklopedideki '
          'bir referans görselin kopyası olup olmadığına bakılır.',
    },
    {
      'name': 'visual_recognition',
      'version': '1',
      'step': 'visual_recognition',
      'on_error': 'retry',
      'weight': 0.5,
      'title': 'Görsel tür tanıma',
      'description':
          'Bir görüntü tanıma modeli fotoğraftaki türü tahmin eder; tahminin '
          'güveni puana katılır.',
    },
    {
      'name': 'habitat_match',
      'version': '1',
      'step': 'habitat_match',
      'on_error': 'retry',
      'weight': 0.3,
      'title': 'Habitat ve mevsim uyumu',
      'description':
          'Gözlemin konumu türün bilinen yayılış alanıyla karşılaştırılır. '
          'Gözlem türün etkin olduğu aylar dışındaysa puan yarıya iner.',
    },
    {
      'name': 'external_reference',
      'version': '2',
      'step': 'external_reference',
      'on_error': 'retry',
      'weight': 0.2,
      'title': 'Dış referans karşılaştırması',
      'description':
          'Türün bölgedeki kayıtları bağımsız bir biyoçeşitlilik kaynağıyla '
          'karşılaştırılır.',
    },
  ],
  'thresholds': {
    'auto_verify_threshold': 0.8,
    'min_prediction_confidence': 0.3,
    'habitat_max_distance_km': 50.0,
  },
  'outcomes': [
    {
      'status': 'pending',
      'title': 'Beklemede',
      'description': 'Gözlem kaydedildi ve doğrulama sırasını bekliyor.',
    },
    {
      'status': 'processing',
      'title': 'Doğrulanıyor',
      'description': 'Doğrulama hattı şu anda gözlemi inceliyor.',
    },
    {
      'status': 'verified',
      'title': 'Doğrulandı',
      'description':
          'Güven puanı eşiği geçti ya da bir uzman onayladı. Gözlem keşif '
          'ajandana eklenir.',
    },
    {
      'status': 'expert_review',
      'title': 'Uzman incelemesinde',
      'description':
          'Otomatik sonuç belirsiz kaldı. İlgili kategorideki bir uzman '
          'gözlemi onaylayacak, türü düzeltecek ya da reddedecek.',
    },
    {
      'status': 'rejected',
      'title': 'Reddedildi',
      'description': 'Gözlem doğrulanamadı; nedeni gözlem ayrıntısında yazar.',
    },
  ],
  'rejection_reasons': [
    {
      'code': 'duplicate',
      'title': 'Kopya fotoğraf',
      'description': 'Fotoğraf daha önce yüklenmiş bir gözlemin kopyası.',
    },
    {
      'code': 'not_nature',
      'title': 'Doğayla ilgisiz',
      'description': 'Fotoğrafta bir doğa unsuru görünmüyor.',
    },
    {
      'code': 'low_quality',
      'title': 'Düşük kalite',
      'description': 'Fotoğraf çok küçük, bulanık ya da karanlık.',
    },
    {
      'code': 'misidentified',
      'title': 'Yanlış tanımlama',
      'description':
          'Bir uzman, fotoğraftaki canlının belirtilen tür olmadığına karar '
          'verdi.',
    },
    {
      'code': 'out_of_range',
      'title': 'Yayılış alanı dışında',
      'description': 'Gözlemin konumu türün bilinen yayılış alanının dışında.',
    },
    {
      'code': 'inappropriate',
      'title': 'Uygunsuz içerik',
      'description': 'Fotoğraf topluluk kurallarına uymuyor.',
    },
    {
      'code': 'other',
      'title': 'Diğer',
      'description': 'Başka bir nedenle doğrulanamadı.',
    },
  ],
  'location_privacy': {
    'sensitive_cell_resolution': 6,
    'sensitive_cell_edge_km': 3.7,
    'generalized_cell_resolution': 7,
    'generalized_cell_edge_km': 1.4,
    'title': 'Konum gizliliği',
    'description':
        'Genelleştirilmiş konumlar bir hücrenin merkezi olarak gösterilir. '
        'Hassas türlerde hücre daha büyüktür; ham konum hiçbir zaman '
        'paylaşılmaz.',
  },
};
