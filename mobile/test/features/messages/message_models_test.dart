import 'package:circuif/core/models/enums.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:flutter_test/flutter_test.dart';

Map<String, Object?> _textMessage({
  int seq = 7,
  bool mine = false,
  bool deleted = false,
}) => {
  'id': '01a287f7-4824-72e2-ba07-dff23744d745',
  'conversation_id': '01a287f7-465a-7add-9a0b-9c404a2cf25a',
  'seq': seq,
  'kind': 'text',
  'is_mine': mine,
  'client_message_id': mine ? '9e2f2c78-2242-41a4-b2e6-b120b1414d97' : null,
  'body': deleted ? null : 'Tamam, termosu ben getiririm!',
  'attachment': null,
  'deleted': deleted,
  'created_at': '2026-12-18T07:04:19.744322Z',
};

Map<String, Object?> _conversation() => {
  'id': '01a287f7-465a-7add-9a0b-9c404a2cf25a',
  'counterpart': {
    'id': '01a287f6-ece8-7ac7-9071-fc7c400d02d0',
    'username': 'mehmet.kus',
    'display_name': 'Mehmet Demir',
    'avatar_url': null,
  },
  'can_send': true,
  'is_muted': false,
  'is_archived': false,
  'unread_count': 1,
  'last_read_seq': 6,
  'counterpart_last_read_seq': 7,
  'cleared_through_seq': 0,
  'last_seq': 7,
  'last_message': _textMessage(),
  'last_message_at': '2026-12-18T07:04:19.744322Z',
  'created_at': '2026-12-18T07:04:19.284102Z',
};

void main() {
  test('parses a conversation page with its sync cursor', () {
    final page = ConversationPage.fromJson({
      'items': [_conversation()],
      'next_cursor': null,
      'sync_cursor': 'opaque-sync',
    });
    expect(page.syncCursor, 'opaque-sync');
    expect(page.nextCursor, isNull);
    final c = page.items.single;
    expect(c.counterpart!.visibleName, 'Mehmet Demir');
    expect(c.unreadCount, 1);
    expect(c.counterpartLastReadSeq, 7);
    expect(c.lastMessage!.body, 'Tamam, termosu ben getiririm!');
    expect(c.lastMessageAt!.isUtc, isTrue);
  });

  test('parses a null counterpart (deleted or blocked user)', () {
    final json = _conversation()
      ..['counterpart'] = null
      ..['counterpart_last_read_seq'] = null
      ..['can_send'] = false;
    final c = ConversationOut.fromJson(json);
    expect(c.counterpart, isNull);
    expect(c.canSend, isFalse);
    expect(c.counterpartLastReadSeq, isNull);
  });

  test('parses image and observation card attachments', () {
    final image = MessageOut.fromJson({
      ..._textMessage(seq: 4, mine: true),
      'kind': 'image',
      'body': 'Zirve yolundan bir kare.',
      'attachment': {
        'status': 'ready',
        'image': {
          'thumb_url':
              'http://storage.test/derived/thumb.webp?X-Amz-Signature=a',
          'display_url':
              'http://storage.test/derived/display.webp?X-Amz-Signature=b',
          'width': 1280,
          'height': 960,
          'expires_at': '2026-12-18T07:29:11.102093Z',
        },
        'observation': null,
      },
    });
    expect(image.kind, MessageKind.image);
    expect(image.attachment!.isReady, isTrue);
    expect(image.attachment!.image!.width, 1280);
    expect(image.attachment!.image!.expiresAt, isNotNull);

    final card = MessageOut.fromJson({
      ..._textMessage(seq: 3, mine: true),
      'kind': 'observation_card',
      'attachment': {
        'status': 'ready',
        'image': null,
        'observation': {
          'id': '01a287f6-f6bf-7ef8-a79f-de62d4b65a0e',
          'species': {
            'id': '01a287f6-eb5d-7ed8-9cd1-befa1d2ee938',
            'scientific_name': 'Anemone coronaria',
            'common_name_tr': 'Anemon lalesi',
            'common_name_en': 'Poppy anemone',
            'category_code': 'flower',
            'is_endemic': true,
            'is_protected': false,
            'is_location_sensitive': true,
          },
          'category_code': 'flower',
          'observed_at': '2026-04-08T06:40:00Z',
          'verified_at': '2026-12-18T07:04:01.974392Z',
          'media': {
            'thumb_url': 'http://storage.test/t.webp',
            'display_url': null,
          },
          'location': {
            'visibility': 'generalized',
            'latitude': 10.5,
            'longitude': 20.5,
            'public_altitude_m': null,
            'cell': {'h3': '863f646f7ffffff', 'resolution': 6},
          },
          'observer': null,
        },
      },
    });
    expect(card.kind, MessageKind.observationCard);
    final o = card.attachment!.observation!;
    expect(o.species!.commonNameTr, 'Anemon lalesi');
    expect(o.location.visibility, LocationVisibility.generalized);
    expect(o.observer, isNull);
  });

  test('parses unavailable attachments and unknown kinds', () {
    final m = MessageOut.fromJson({
      ..._textMessage(),
      'kind': 'sticker',
      'attachment': {
        'status': 'unavailable',
        'image': null,
        'observation': null,
      },
    });
    expect(m.kind, MessageKind.unknown);
    expect(m.attachment!.isReady, isFalse);
  });

  test('parses every sync item type and ignores unknown ones', () {
    final page = SyncPage.fromJson({
      'cursor': 'next',
      'has_more': true,
      'items': [
        {'type': 'message', 'conversation_id': 'c1', 'message': _textMessage()},
        {
          'type': 'read',
          'conversation_id': 'c1',
          'last_read_seq': 7,
          'unread_count': 0,
          'counterpart_last_read_seq': 6,
        },
        {'type': 'conversation', 'conversation_id': 'c1', 'conversation': null},
        {
          'type': 'conversation',
          'conversation_id': 'c2',
          'conversation': _conversation(),
        },
        {'type': 'typing', 'conversation_id': 'c3'},
      ],
    });
    expect(page.cursor, 'next');
    expect(page.hasMore, isTrue);
    expect(page.items[0], isA<SyncMessageItem>());
    final read = page.items[1] as SyncReadItem;
    expect(read.lastReadSeq, 7);
    expect(read.counterpartLastReadSeq, 6);
    expect((page.items[2] as SyncConversationItem).conversation, isNull);
    expect((page.items[3] as SyncConversationItem).conversation, isNotNull);
    expect(page.items[4], isA<SyncUnknownItem>());
  });

  test('send requests carry only the fields of their kind', () {
    expect(
      const SendMessageRequest.text(
        clientMessageId: 'id-1',
        body: 'Merhaba',
      ).toJson(),
      {'client_message_id': 'id-1', 'kind': 'text', 'body': 'Merhaba'},
    );
    expect(
      const SendMessageRequest.image(
        clientMessageId: 'id-2',
        mediaId: 'm1',
      ).toJson(),
      {'client_message_id': 'id-2', 'kind': 'image', 'media_id': 'm1'},
    );
    expect(
      const SendMessageRequest.observation(
        clientMessageId: 'id-3',
        observationId: 'o1',
        body: 'Bak',
      ).toJson(),
      {
        'client_message_id': 'id-3',
        'kind': 'observation_card',
        'body': 'Bak',
        'observation_id': 'o1',
      },
    );
    expect(const UpdateConversationRequest(isMuted: true).toJson(), {
      'is_muted': true,
    });
  });

  test('a deleted copy keeps identity and drops content', () {
    final m = MessageOut.fromJson(_textMessage(mine: true));
    final d = m.asDeleted();
    expect(d.id, m.id);
    expect(d.seq, m.seq);
    expect(d.deleted, isTrue);
    expect(d.body, isNull);
    expect(MessageOut.fromJson(d.toJson()).deleted, isTrue);
  });
}
