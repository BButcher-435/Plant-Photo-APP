import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/hub_providers.dart';
import 'package:circuif/features/hub/presentation/hub_labels.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

/// Splits plain [text] into text and `https://` link parts (other schemes
/// stay plain text).
List<({String text, bool isLink})> splitHttpsLinks(String text) {
  final parts = <({String text, bool isLink})>[];
  final pattern = RegExp(r'https://[^\s]+');
  var start = 0;
  for (final match in pattern.allMatches(text)) {
    if (match.start > start) {
      parts.add((text: text.substring(start, match.start), isLink: false));
    }
    parts.add((text: match.group(0)!, isLink: true));
    start = match.end;
  }
  if (start < text.length) {
    parts.add((text: text.substring(start), isLink: false));
  }
  return parts;
}

/// S19 announcement detail. Uses the object passed as route `extra` and
/// otherwise loads it with `GET /announcements/{announcement_id}`.
class AnnouncementDetailScreen extends ConsumerWidget {
  /// Creates the screen.
  const AnnouncementDetailScreen({
    super.key,
    required this.announcementId,
    this.initial,
  });

  /// Announcement id.
  final String announcementId;

  /// The announcement from the list, when available.
  final AnnouncementOut? initial;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final known = initial;
    Widget body;
    if (known != null) {
      body = _AnnouncementBody(announcement: known);
    } else {
      final async = ref.watch(announcementProvider(announcementId));
      body = async.when(
        data: (a) => _AnnouncementBody(announcement: a),
        loading: () => const LoadingView(key: ValueKey('announcement.loading')),
        error: (error, _) => ErrorView(
          key: const ValueKey('announcement.error'),
          retryKey: const ValueKey('announcement.error.retry'),
          message: hubErrorMessage(l10n, error),
          onRetry: () => ref.invalidate(announcementProvider(announcementId)),
        ),
      );
    }
    return Scaffold(
      key: const ValueKey('announcement.screen'),
      appBar: AppBar(title: Text(l10n.hubAnnouncementTitle)),
      body: body,
    );
  }
}

class _AnnouncementBody extends StatelessWidget {
  const _AnnouncementBody({required this.announcement});

  final AnnouncementOut announcement;

  Future<void> _open(BuildContext context, String link) async {
    final l10n = AppLocalizations.of(context);
    final uri = Uri.tryParse(link);
    var opened = false;
    if (uri != null) {
      try {
        opened = await launchUrl(uri, mode: LaunchMode.externalApplication);
      } on Object {
        opened = false;
      }
    }
    if (!opened && context.mounted) {
      showAppSnackBar(context, l10n.hubLinkFailed, isError: true);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final a = announcement;
    final linkStyle = theme.textTheme.bodyLarge?.copyWith(
      color: theme.colorScheme.primary,
      decoration: TextDecoration.underline,
    );
    return ListView(
      padding: const EdgeInsets.all(CircuifSpacing.lg),
      children: [
        Row(
          children: [
            if (a.isPinned)
              Padding(
                padding: const EdgeInsets.only(right: CircuifSpacing.sm),
                child: Icon(
                  Icons.push_pin_rounded,
                  size: 18,
                  color: theme.colorScheme.primary,
                  semanticLabel: l10n.hubPinned,
                ),
              ),
            InfoChip(label: announcementKindLabel(l10n, a.kind)),
            const Spacer(),
            Text(
              formatAbsoluteDate(a.publishedAt.toLocal()),
              style: theme.textTheme.bodySmall,
            ),
          ],
        ),
        const SizedBox(height: CircuifSpacing.md),
        Text(a.title, style: theme.textTheme.titleLarge),
        if (a.expiresAt != null) ...[
          const SizedBox(height: CircuifSpacing.xs),
          Text(
            l10n.hubValidUntil(formatAbsoluteDate(a.expiresAt!.toLocal())),
            style: theme.textTheme.bodySmall,
          ),
        ],
        const SizedBox(height: CircuifSpacing.lg),
        Text.rich(
          key: const ValueKey('announcement.body'),
          TextSpan(
            style: theme.textTheme.bodyLarge,
            children: [
              for (final part in splitHttpsLinks(a.body))
                if (part.isLink)
                  WidgetSpan(
                    alignment: PlaceholderAlignment.baseline,
                    baseline: TextBaseline.alphabetic,
                    child: GestureDetector(
                      onTap: () => unawaited(_open(context, part.text)),
                      child: Text(part.text, style: linkStyle),
                    ),
                  )
                else
                  TextSpan(text: part.text),
            ],
          ),
        ),
        const SizedBox(height: CircuifSpacing.xl),
        if (a.contest != null)
          Padding(
            padding: const EdgeInsets.only(bottom: CircuifSpacing.sm),
            child: SecondaryButton(
              key: const ValueKey('announcement.contest'),
              label: '${l10n.hubOpenContest}: ${a.contest!.title}',
              icon: Icons.emoji_events_outlined,
              expand: true,
              onPressed: () =>
                  context.push(AppRoutes.contestDetail(a.contest!.slug)),
            ),
          ),
        if (a.event != null)
          SecondaryButton(
            key: const ValueKey('announcement.event'),
            label: '${l10n.hubOpenEvent}: ${a.event!.title}',
            icon: Icons.event_outlined,
            expand: true,
            onPressed: () => context.push(AppRoutes.eventDetail(a.event!.slug)),
          ),
      ],
    );
  }
}
