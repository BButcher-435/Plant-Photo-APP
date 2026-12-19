/// Picks one of the user's own verified observations to share in a chat.
library;

import 'package:circuif/core/api/cursor_page.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/observations/observations_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// Own verified observations (`GET /observations/mine?status=verified`).
final shareableObservationsProvider =
    NotifierProvider.autoDispose<
      CursorPager<ObservationOut>,
      PagedState<ObservationOut>
    >(
      () => CursorPager(
        fetcher: (ref) {
          final repo = ref.watch(observationRepositoryProvider);
          return (cursor) async {
            final page = await repo.mine(
              status: ObservationStatus.verified,
              cursor: cursor,
            );
            return CursorPage(items: page.items, nextCursor: page.nextCursor);
          };
        },
        idOf: (o) => o.id,
      ),
    );

/// Shows the picker; resolves to the chosen observation or `null`.
Future<ObservationOut?> showObservationShareSheet(BuildContext context) =>
    showCircuifBottomSheet<ObservationOut>(
      context,
      builder: (context) => const _ObservationShareSheet(),
    );

class _ObservationShareSheet extends StatelessWidget {
  const _ObservationShareSheet();

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final text = Theme.of(context).textTheme;
    return SizedBox(
      key: const ValueKey('chat.share.sheet'),
      height: MediaQuery.sizeOf(context).height * 0.6,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(vertical: CircuifSpacing.md),
            child: Text(l10n.messagesShareTitle, style: text.titleMedium),
          ),
          Expanded(
            child: PagedListView<ObservationOut>(
              provider: shareableObservationsProvider,
              keyPrefix: 'chat.share',
              separator: const SizedBox(height: CircuifSpacing.xs),
              empty: EmptyView(
                icon: Icons.eco_outlined,
                title: l10n.messagesShareEmpty,
              ),
              itemBuilder: (context, o) {
                final sp = o.species ?? o.suggestedSpecies;
                return ListTile(
                  key: ValueKey('chat.share.item.${o.id}'),
                  contentPadding: EdgeInsets.zero,
                  leading: RemoteImage(
                    url: o.media.thumbUrl,
                    width: 56,
                    height: 56,
                    categoryCode: o.categoryCode,
                    borderRadius: BorderRadius.circular(CircuifRadii.xs),
                  ),
                  title: Text(
                    sp == null
                        ? l10n.messagesUnknownSpecies
                        : (sp.commonNameTr ?? sp.scientificName),
                  ),
                  subtitle: Text(formatAbsoluteDate(o.observedAt)),
                  onTap: () => Navigator.of(context).pop(o),
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}
