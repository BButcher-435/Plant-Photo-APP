/// Runs the moderator panel's HTTP repository against a running backend,
/// read-only: no report is resolved and no content or account is changed;
/// every session the test opens is signed out again.
///
/// Skipped unless `CIRCUIF_REAL_BACKEND_URL` and
/// `CIRCUIF_REAL_BACKEND_MODERATOR_EMAIL` are set; the password comes from
/// `CIRCUIF_REAL_BACKEND_PASSWORD`, a plain user for the 403 check from
/// `CIRCUIF_REAL_BACKEND_EMAIL` (optional). Never from this file.
///
/// ```sh
/// CIRCUIF_REAL_BACKEND_URL=http://127.0.0.1:8000 \
/// CIRCUIF_REAL_BACKEND_MODERATOR_EMAIL=... CIRCUIF_REAL_BACKEND_PASSWORD=... \
/// flutter test test/real_backend/moderation_test.dart
/// ```
@Timeout(Duration(minutes: 2))
library;

import 'dart:io';

import 'package:circuif/core/api/api_client.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/auth/token_store.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/features/moderation/domain/moderation_models.dart';
import 'package:circuif/features/moderation/moderation_providers.dart';
import 'package:circuif/features/social_graph/domain/social_models.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

final Map<String, String> _env = Platform.environment;
final String? _baseUrl = _env['CIRCUIF_REAL_BACKEND_URL'];
final String? _skip = _baseUrl == null || _baseUrl!.isEmpty
    ? 'CIRCUIF_REAL_BACKEND_URL is not set'
    : (_env['CIRCUIF_REAL_BACKEND_MODERATOR_EMAIL'] == null
          ? 'CIRCUIF_REAL_BACKEND_MODERATOR_EMAIL is not set'
          : null);

Future<ProviderContainer> _signedIn(String email) async {
  late final ProviderContainer container;
  container = ProviderContainer(
    overrides: [
      tokenStoreProvider.overrideWithValue(InMemoryTokenStore()),
      apiClientProvider.overrideWith(
        (ref) => ApiClient(
          baseUrl: _baseUrl!,
          gate: () => ref.read(accessTokenGateProvider),
          logRequests: false,
        ),
      ),
    ],
  );
  final session = container.read(sessionControllerProvider.notifier);
  await session.restore();
  await session.signIn(email, _env['CIRCUIF_REAL_BACKEND_PASSWORD'] ?? '');
  return container;
}

/// Signs out (`POST /auth/logout` revokes the session this test opened on
/// the server), then disposes [container].
Future<void> _signOutAndDispose(ProviderContainer container) async {
  try {
    await container.read(sessionControllerProvider.notifier).signOut();
  } finally {
    container.dispose();
  }
}

void main() {
  group('moderation (read-only)', skip: _skip, () {
    late ProviderContainer c;

    setUpAll(() async {
      c = await _signedIn(_env['CIRCUIF_REAL_BACKEND_MODERATOR_EMAIL']!);
    });

    tearDownAll(() => _signOutAndDispose(c));

    test('the account is a moderator', () {
      expect(c.read(currentUserProvider)!.role, UserRole.moderator);
    });

    test('queue and history parse; every detail parses', () async {
      final repo = c.read(moderationRepositoryProvider);
      final seen = <AdminReportOut>[];
      for (final status in [
        null,
        ReportStatus.actioned,
        ReportStatus.dismissed,
      ]) {
        String? cursor;
        do {
          final page = await repo.reports(
            filter: ReportQueueFilter(status: status),
            cursor: cursor,
          );
          for (final r in page.items) {
            expect(r.source, isNot(ReportSource.unknown));
            expect(r.targetType, isNot(ReportTargetType.unknown));
            expect(r.reason, isNot(ReportReason.unknown));
            expect(r.isOpen, status == null);
            if (!r.isOpen) {
              expect(r.action, isNotNull);
              expect(r.handledAt, isNotNull);
            }
          }
          seen.addAll(page.items);
          cursor = page.nextCursor;
        } while (cursor != null);
      }
      for (final r in seen) {
        final detail = await repo.report(r.id);
        expect(detail.report.id, r.id);
        final o = detail.target.observation;
        if (o != null && (o.species?.isLocationSensitive ?? false)) {
          expect(o.location.visibility, isNot(LocationVisibility.exact));
          expect(o.location.cell?.resolution ?? 0, lessThanOrEqualTo(6));
        }
      }
    });

    test('filters are accepted', () async {
      final repo = c.read(moderationRepositoryProvider);
      for (final type in ReportTargetType.values) {
        if (type == ReportTargetType.unknown) {
          continue;
        }
        final page = await repo.reports(
          filter: ReportQueueFilter(targetType: type),
        );
        expect(page.items.every((r) => r.targetType == type), isTrue);
      }
      final system = await repo.reports(
        filter: const ReportQueueFilter(source: ReportSource.system),
      );
      expect(
        system.items.every((r) => r.source == ReportSource.system),
        isTrue,
      );
    });

    test(
      'a plain user gets 403 permission_denied',
      skip: _env['CIRCUIF_REAL_BACKEND_EMAIL'] == null
          ? 'CIRCUIF_REAL_BACKEND_EMAIL is not set'
          : null,
      () async {
        final user = await _signedIn(_env['CIRCUIF_REAL_BACKEND_EMAIL']!);
        addTearDown(() => _signOutAndDispose(user));
        await expectLater(
          user.read(moderationRepositoryProvider).reports(),
          throwsA(
            isA<ProblemException>().having(
              (e) => e.code,
              'code',
              'permission_denied',
            ),
          ),
        );
      },
    );
  });
}
