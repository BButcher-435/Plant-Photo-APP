import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/features/notifications/application/notifications_badge.dart';
import 'package:circuif/features/notifications/domain/notification_models.dart';
import 'package:circuif/features/notifications/domain/notifications_repository.dart';
import 'package:flutter_test/flutter_test.dart';

final class _CountingRepository implements NotificationsRepository {
  int calls = 0;
  int count = 3;
  bool fail = false;

  @override
  Future<int> unreadCount() async {
    calls++;
    if (fail) {
      throw const NetworkException();
    }
    return count;
  }

  @override
  Future<CursorPage<NotificationOut>> list({
    bool unreadOnly = false,
    String? cursor,
    int limit = 20,
  }) async => const CursorPage.empty();

  @override
  Future<void> markRead(String notificationId) async {}

  @override
  Future<void> readAll() async {}
}

void main() {
  testWidgets('S04 cadence: start, every 60 s, none in background, resume', (
    tester,
  ) async {
    final repo = _CountingRepository();
    final shown = <int>[];
    final controller = NotificationsBadgeController(
      repository: repo,
      onCount: shown.add,
    )..start();
    await tester.pump();
    expect(repo.calls, 1);
    expect(shown, [3]);

    repo.count = 150;
    await tester.pump(const Duration(seconds: 60));
    expect(repo.calls, 2);
    expect(shown.last, 150);

    controller.setForeground(false);
    await tester.pump(const Duration(seconds: 180));
    expect(repo.calls, 2);

    repo
      ..count = 0
      ..fail = true;
    controller.setForeground(true);
    await tester.pump();
    expect(repo.calls, 3);
    expect(shown.last, 150, reason: 'a failure keeps the last count');

    repo.fail = false;
    await controller.refresh();
    expect(shown.last, 0);
    controller.dispose();
    await tester.pump(const Duration(seconds: 120));
    expect(repo.calls, 4);
  });
}
