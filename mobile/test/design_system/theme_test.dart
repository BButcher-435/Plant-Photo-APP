import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import '../helpers/ui_harness.dart';

void main() {
  group('themes', () {
    test('light theme uses the spec tokens', () {
      final theme = CircuifTheme.light();
      expect(theme.brightness, Brightness.light);
      expect(theme.colorScheme.primary, CircuifPalette.emerald);
      expect(theme.scaffoldBackgroundColor, CircuifPalette.backgroundLight);
      expect(theme.extension<CircuifColors>(), same(CircuifColors.light));
      expect(theme.textTheme.bodyMedium?.fontSize, 15);
      expect(theme.textTheme.bodyMedium?.fontFamily, kCircuifFontFamily);
    });

    test('dark theme uses the spec tokens', () {
      final theme = CircuifTheme.dark();
      expect(theme.brightness, Brightness.dark);
      expect(theme.scaffoldBackgroundColor, CircuifPalette.backgroundDark);
      expect(theme.colorScheme.primary, const Color(0xFF6FCF9F));
      expect(theme.extension<CircuifColors>(), same(CircuifColors.dark));
    });

    for (final dark in [false, true]) {
      testWidgets('components render in ${dark ? 'dark' : 'light'} mode', (
        tester,
      ) async {
        await tester.pumpWidget(
          localizedTestApp(
            Scaffold(
              body: ListView(
                children: [
                  PrimaryButton(label: 'A', onPressed: () {}),
                  const SecondaryButton(label: 'B', onPressed: null),
                  const PrimaryButton(
                    label: 'C',
                    onPressed: null,
                    isLoading: true,
                  ),
                  const CircuifTextField(label: 'E', isPassword: true),
                  const CircuifCard(iridescent: true, child: Text('kart')),
                  const Row(children: [EndemicChip(), ProtectedChip()]),
                  const UserAvatar(name: 'ılgaz irmak'),
                  const UserAvatar(name: null),
                  const CountBadge(count: 150, child: Icon(Icons.chat)),
                  const SizedBox(
                    height: 120,
                    child: RemoteImage(url: null, categoryCode: 'flower'),
                  ),
                  const SizedBox(
                    height: 120,
                    child: RemoteImage(
                      url: 'asset://assets/fixtures/images/species_pinus_brutia.jpg',
                    ),
                  ),
                  const ScientificName('Crocus ancyrensis subsp. minor'),
                  const InlineErrorRowHost(),
                ],
              ),
            ),
            dark: dark,
          ),
        );
        await tester.pump();
        expect(tester.takeException(), isNull);
        expect(find.text('Iİ'), findsOneWidget);
        expect(find.text('99+'), findsOneWidget);
        expect(find.text('Endemik'), findsOneWidget);
        expect(find.text('Fotoğraf hazırlanıyor'), findsOneWidget);
      });
    }

    testWidgets('password toggle switches obscuring', (tester) async {
      await tester.pumpWidget(
        localizedTestApp(
          const Scaffold(
            body: CircuifTextField(label: 'Şifre', isPassword: true),
          ),
        ),
      );
      TextField field() => tester.widget<TextField>(find.byType(TextField));
      expect(field().obscureText, isTrue);
      await tester.tap(find.byTooltip('Şifreyi göster'));
      await tester.pump();
      expect(field().obscureText, isFalse);
    });

    testWidgets('confirm dialog resolves true only on confirm', (tester) async {
      late BuildContext ctx;
      await tester.pumpWidget(
        localizedTestApp(
          Scaffold(
            body: Builder(
              builder: (context) {
                ctx = context;
                return const SizedBox();
              },
            ),
          ),
        ),
      );
      final first = showConfirmDialog(ctx, message: 'Silinsin mi?');
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('dialog.cancel')));
      await tester.pumpAndSettle();
      expect(await first, isFalse);
      final second = showConfirmDialog(ctx, message: 'Silinsin mi?');
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('dialog.confirm')));
      await tester.pumpAndSettle();
      expect(await second, isTrue);
    });
  });

  group('helpers', () {
    test('turkishInitials maps dotted and dotless i', () {
      expect(turkishInitials('irmak ışık'), 'İI');
      expect(turkishInitials('Çağla'), 'Ç');
      expect(turkishInitials('@deniz'), 'D');
      expect(turkishInitials('  '), '');
    });

    test('formatBadgeCount caps at 99+', () {
      expect(formatBadgeCount(3), '3');
      expect(formatBadgeCount(99), '99');
      expect(formatBadgeCount(150), '99+');
    });

    test('heatmap fill grows in opacity', () {
      const colors = CircuifColors.light;
      expect(colors.heatmapFill(0).a, closeTo(0.28, 0.01));
      expect(colors.heatmapFill(1).a, closeTo(0.85, 0.01));
    });

    testWidgets('relative time uses Turkish texts', (tester) async {
      late AppLocalizations l10n;
      await tester.pumpWidget(
        localizedTestApp(
          Builder(
            builder: (context) {
              l10n = AppLocalizations.of(context);
              return const SizedBox();
            },
          ),
        ),
      );
      final now = DateTime.utc(2026, 4, 12, 7, 30);
      expect(formatRelativeTime(l10n, now, now), 'az önce');
      expect(
        formatRelativeTime(l10n, now.subtract(const Duration(minutes: 5)), now),
        '5 dk önce',
      );
      expect(
        formatRelativeTime(l10n, now.subtract(const Duration(days: 2)), now),
        '2 gün önce',
      );
      expect(
        formatRelativeTime(l10n, now.subtract(const Duration(days: 20)), now),
        contains('Mart 2026'),
      );
    });
  });
}

/// Renders an [InlineErrorRow] with a no-op retry counter.
class InlineErrorRowHost extends StatefulWidget {
  const InlineErrorRowHost({super.key});

  @override
  State<InlineErrorRowHost> createState() => _InlineErrorRowHostState();
}

class _InlineErrorRowHostState extends State<InlineErrorRowHost> {
  int retries = 0;

  @override
  Widget build(BuildContext context) {
    return InlineErrorRow(
      message: 'hata $retries',
      onRetry: () => setState(() => retries++),
    );
  }
}
