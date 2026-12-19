import 'package:circuif/design_system/design_system.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import '../helpers/ui_harness.dart';

const String _missing = 'asset://assets/fixtures/images/missing_photo.jpg';

/// Lets the bundle report the missing asset, then builds the error frame.
Future<void> _settleFailure(WidgetTester tester) async {
  for (var i = 0; i < 5; i++) {
    await tester.runAsync(
      () => Future<void>.delayed(const Duration(milliseconds: 20)),
    );
    await tester.pump();
  }
}

class _SetStateHost extends StatefulWidget {
  const _SetStateHost();

  @override
  State<_SetStateHost> createState() => _SetStateHostState();
}

class _SetStateHostState extends State<_SetStateHost> {
  int refetches = 0;
  bool _refetched = false;

  @override
  Widget build(BuildContext context) => Column(
    children: [
      Text('refetches $refetches'),
      SizedBox(
        height: 120,
        child: RemoteImage(
          url: _missing,
          onError: () {
            if (!_refetched) {
              _refetched = true;
              setState(() => refetches++);
            }
          },
        ),
      ),
    ],
  );
}

int _detailBuilds = 0;

final _detailProvider = FutureProvider.autoDispose<String>((ref) async {
  _detailBuilds++;
  return _missing;
});

class _InvalidateHost extends ConsumerStatefulWidget {
  const _InvalidateHost();

  @override
  ConsumerState<_InvalidateHost> createState() => _InvalidateHostState();
}

class _InvalidateHostState extends ConsumerState<_InvalidateHost> {
  bool _refetched = false;

  @override
  Widget build(BuildContext context) {
    final url = ref.watch(_detailProvider).value;
    return SizedBox(
      height: 120,
      child: RemoteImage(
        url: url,
        onError: () {
          if (!_refetched) {
            _refetched = true;
            ref.invalidate(_detailProvider);
          }
        },
      ),
    );
  }
}

void main() {
  testWidgets('onError may call setState: it runs after the frame', (
    tester,
  ) async {
    await tester.pumpWidget(
      localizedTestApp(const Scaffold(body: _SetStateHost())),
    );
    await _settleFailure(tester);

    expect(tester.takeException(), isNull);
    expect(find.text('refetches 1'), findsOneWidget);
    expect(find.text('Fotoğraf yüklenemedi'), findsOneWidget);
  });

  testWidgets('onError may invalidate a provider: the resource is fetched '
      'again', (tester) async {
    _detailBuilds = 0;
    await tester.pumpWidget(
      localizedTestApp(const Scaffold(body: _InvalidateHost())),
    );
    await _settleFailure(tester);

    expect(tester.takeException(), isNull);
    expect(_detailBuilds, 2);
    expect(find.byType(ErrorWidget), findsNothing);
  });
}
