import 'package:circuif/app/app.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/session_state.dart';
import 'package:circuif/core/connectivity/connectivity_providers.dart';
import 'package:circuif/core/connectivity/connectivity_service.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/user.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

/// Session controller fixed on a signed-in user, without requests.
class _SignedIn extends SessionController {
  @override
  SessionState build() => const SessionSignedIn(
    UserMe(
      id: 'u1',
      email: 'demo@example.com',
      role: UserRole.user,
      status: UserStatus.active,
      username: 'demo',
      displayName: 'Deniz Demo',
      avatarUrl: null,
      specialties: [],
    ),
  );
}

void main() {
  testWidgets('the shell shows the offline banner while the device is '
      'offline and keeps the tab', (tester) async {
    final connectivity = FakeConnectivityService(startOnline: false);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          sessionControllerProvider.overrideWith(_SignedIn.new),
          connectivityServiceProvider.overrideWithValue(connectivity),
        ],
        child: const CircuifApp(),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('nav.bar')), findsOneWidget);
    expect(find.byKey(const ValueKey('shell.offlineBanner')), findsOneWidget);
    expect(
      find.text('Çevrimdışısın. Gösterilen bilgiler güncel olmayabilir.'),
      findsOneWidget,
    );

    int selectedTab() => tester
        .widget<NavigationBar>(find.byKey(const ValueKey('nav.bar')))
        .selectedIndex;
    await tester.tap(find.byKey(const ValueKey('nav.messages')));
    await tester.pumpAndSettle();
    expect(selectedTab(), 3);

    connectivity.online = true;
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('shell.offlineBanner')), findsNothing);
    // The tab stays.
    expect(selectedTab(), 3);

    connectivity.online = false;
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('shell.offlineBanner')), findsOneWidget);
  });
}
