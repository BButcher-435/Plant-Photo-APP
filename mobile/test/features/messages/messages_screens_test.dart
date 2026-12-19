import 'package:circuif/app/unread_badges.dart';
import 'package:circuif/design_system/theme.dart';
import 'package:circuif/fake_api/fake_backend.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:circuif/features/messages/presentation/chat_screen.dart';
import 'package:circuif/features/messages/presentation/conversation_with_user_screen.dart';
import 'package:circuif/features/messages/presentation/inbox_screen.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'messages_test_support.dart';

Widget _app(ProviderContainer container, Widget child) =>
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        theme: CircuifTheme.light(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: child,
      ),
    );

void main() {
  late ProviderContainer container;
  late FakeBackend backend;

  Future<void> start(WidgetTester tester) async {
    await tester.runAsync(() async {
      (container, backend, _) = await signedInContainer();
    });
  }

  Future<void> finish(WidgetTester tester) async {
    await tester.pumpWidget(const SizedBox());
    container.dispose();
  }

  testWidgets('inbox lists conversations, unread counts and the tab badge', (
    tester,
  ) async {
    await start(tester);
    await tester.pumpWidget(_app(container, const InboxScreen()));
    await tester.pumpAndSettle();

    final inbox = await tester.runAsync(
      () => container.read(messagesRepositoryProvider).listConversations(),
    );
    final elif = inbox!.items.first;
    expect(find.byKey(ValueKey('inbox.item.${elif.id}')), findsOneWidget);
    expect(find.text('Elif Yıldız'), findsOneWidget);
    expect(find.text('Ayşe Uzman'), findsOneWidget);
    expect(
      find.byKey(ValueKey('inbox.item.${elif.id}.unread')),
      findsOneWidget,
    );
    expect(container.read(messagesUnreadCountProvider), 2);

    await tester.tap(find.byKey(const ValueKey('inbox.segment.archive')));
    await tester.pumpAndSettle();
    expect(find.text('can.demir'), findsOneWidget);
    expect(find.text('Elif Yıldız'), findsNothing);
    await finish(tester);
  });

  testWidgets('chat shows history, sends a text and shows it as sent', (
    tester,
  ) async {
    await start(tester);
    final inbox = await tester.runAsync(
      () => container.read(messagesRepositoryProvider).listConversations(),
    );
    final expert = inbox!.items.last;
    await tester.pumpWidget(
      _app(container, ChatScreen(conversationId: expert.id)),
    );
    await tester.pumpAndSettle();

    expect(find.byKey(const ValueKey('chat.title')), findsOneWidget);
    expect(find.text('Ayşe Uzman'), findsOneWidget);
    expect(
      find.text('Evet, tanım doğru. Çiçeklenme dönemi de uyuyor.'),
      findsOneWidget,
    );
    expect(find.textContaining('Paylaşılan gözlem'), findsOneWidget);

    await tester.enterText(
      find.byKey(const ValueKey('chat.input')),
      'Yarın görüşürüz',
    );
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('chat.send')));
    await tester.pumpAndSettle();
    expect(find.text('Yarın görüşürüz'), findsOneWidget);
    expect(find.textContaining('Gönderildi'), findsWidgets);
    expect(find.textContaining('Gönderilemedi'), findsNothing);
    await finish(tester);
  });

  testWidgets('a long press on the counterpart\'s message offers a report', (
    tester,
  ) async {
    await start(tester);
    final inbox = await tester.runAsync(
      () => container.read(messagesRepositoryProvider).listConversations(),
    );
    final expert = inbox!.items.last;
    await tester.pumpWidget(
      _app(container, ChatScreen(conversationId: expert.id)),
    );
    await tester.pumpAndSettle();

    await tester.longPress(
      find.text('Evet, tanım doğru. Çiçeklenme dönemi de uyuyor.'),
    );
    await tester.pumpAndSettle();
    final report = find.byWidgetPredicate(
      (w) =>
          w.key is ValueKey<String> &&
          (w.key! as ValueKey<String>).value.startsWith('chat.report.'),
    );
    expect(report, findsOneWidget);
    await tester.tap(report);
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('report.sheet')), findsOneWidget);
    await finish(tester);
  });

  testWidgets('an own observation is shared as a card', (tester) async {
    await start(tester);
    final inbox = await tester.runAsync(
      () => container.read(messagesRepositoryProvider).listConversations(),
    );
    final elif = inbox!.items.first;
    await tester.pumpWidget(
      _app(container, ChatScreen(conversationId: elif.id)),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('chat.attach')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('chat.attach.observation')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('chat.share.sheet')), findsOneWidget);
    final first = find.byWidgetPredicate(
      (w) =>
          w.key is ValueKey<String> &&
          (w.key! as ValueKey<String>).value.startsWith('chat.share.item.'),
    );
    expect(first, findsWidgets);
    final id = (tester.widget(first.first).key! as ValueKey<String>).value
        .substring('chat.share.item.'.length);
    await tester.tap(first.first);
    await tester.pumpAndSettle();
    expect(find.byKey(ValueKey('chat.observation.$id')), findsOneWidget);
    expect(find.textContaining('Gönderiliyor'), findsNothing);
    await finish(tester);
  });

  testWidgets('a conversation is opened from a user id', (tester) async {
    await start(tester);
    final elifId = backend.userIdsByKey['elif']!;
    await tester.pumpWidget(
      _app(container, ConversationWithUserScreen(userId: elifId)),
    );
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('chat.screen')), findsOneWidget);
    expect(
      find.text('Hafta sonu birlikte gözleme çıkalım mı?'),
      findsOneWidget,
    );
    await finish(tester);
  });

  testWidgets('opening a conversation with oneself shows the error', (
    tester,
  ) async {
    await start(tester);
    final me = backend.userIdsByKey['demo']!;
    await tester.pumpWidget(
      _app(container, ConversationWithUserScreen(userId: me)),
    );
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('chatOpen.error')), findsOneWidget);
    expect(find.text('Kendine mesaj gönderemezsin.'), findsOneWidget);
    await finish(tester);
  });
}
