import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/posts_providers.dart';
import 'package:circuif/features/posts/presentation/post_state.dart';
import 'package:circuif/features/posts/presentation/widgets/post_card.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Saved items of the signed-in user (`GET /me/saved`) per kind filter.
final savedPagerProvider = NotifierProvider.autoDispose
    .family<CursorPager<SavedItemOut>, PagedState<SavedItemOut>, SavedKind>(
      (kind) => CursorPager<SavedItemOut>(
        fetcher: (ref) {
          ref.watch(sessionGenerationProvider);
          final repo = ref.watch(postRepositoryProvider);
          return refreshingPostCache(
            ref,
            (cursor) => repo.saved(kind: kind, cursor: cursor),
            (item) => item.post?.post,
          );
        },
        idOf: (item) => item.id,
      ),
    );

/// "Kaydedilenler" screen: filter chips and [SavedItemsList].
class SavedScreen extends StatefulWidget {
  /// Creates the screen.
  const SavedScreen({super.key});

  @override
  State<SavedScreen> createState() => _SavedScreenState();
}

class _SavedScreenState extends State<SavedScreen> {
  SavedKind _kind = SavedKind.all;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final filters = {
      SavedKind.all: l10n.feedSavedAll,
      SavedKind.post: l10n.feedSavedPosts,
      SavedKind.species: l10n.feedSavedSpecies,
    };
    return Scaffold(
      key: const ValueKey('saved.screen'),
      appBar: AppBar(title: Text(l10n.feedSavedTitle)),
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(
              horizontal: CircuifSpacing.lg,
              vertical: CircuifSpacing.sm,
            ),
            child: Wrap(
              spacing: CircuifSpacing.sm,
              runSpacing: CircuifSpacing.xs,
              children: [
                for (final entry in filters.entries)
                  SelectChip(
                    key: ValueKey('saved.filter.${entry.key.wire}'),
                    label: entry.value,
                    selected: _kind == entry.key,
                    onSelected: (_) => setState(() => _kind = entry.key),
                  ),
              ],
            ),
          ),
          Expanded(child: SavedItemsList(kind: _kind)),
        ],
      ),
    );
  }
}

/// The saved items list (reusable on the own profile): posts as
/// [PostCard]s, species as tiles opening the species page; items that are
/// no longer visible are greyed out with a remove action.
///
/// Keys: `saved.item.<bookmarkId>`, `saved.remove.<bookmarkId>`,
/// `saved.loading`, `saved.error`.
class SavedItemsList extends ConsumerWidget {
  /// Creates the list for [kind].
  const SavedItemsList({super.key, this.kind = SavedKind.all});

  /// The filter.
  final SavedKind kind;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final provider = savedPagerProvider(kind);

    Future<void> remove(SavedItemOut item) async {
      try {
        await ref.read(postRepositoryProvider).deleteSaved(item.id);
        ref.read(provider.notifier).removeWhere((it) => it.id == item.id);
        if (context.mounted) {
          showAppSnackBar(context, l10n.feedSavedRemoved);
        }
      } on Object catch (error) {
        if (context.mounted) {
          showAppSnackBar(context, problemMessage(l10n, error), isError: true);
        }
      }
    }

    return PagedListView<SavedItemOut>(
      provider: provider,
      keyPrefix: 'saved',
      errorMessage: (context, error) => problemMessage(l10n, error),
      empty: EmptyView(
        key: const ValueKey('saved.empty'),
        icon: Icons.bookmarks_outlined,
        title: l10n.feedSavedEmptyTitle,
        message: l10n.feedSavedEmpty,
      ),
      itemBuilder: (context, item) {
        final removeButton = TertiaryButton(
          key: ValueKey('saved.remove.${item.id}'),
          label: l10n.feedSavedRemove,
          icon: Icons.bookmark_remove_outlined,
          onPressed: () => unawaited(remove(item)),
        );
        final Widget child;
        if (!item.available) {
          child = Padding(
            padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.md),
            child: Opacity(
              opacity: 0.6,
              child: CircuifCard(
                child: Row(
                  children: [
                    const Icon(Icons.hide_source_rounded),
                    const SizedBox(width: CircuifSpacing.sm),
                    Expanded(child: Text(l10n.feedSavedUnavailable)),
                    removeButton,
                  ],
                ),
              ),
            ),
          );
        } else if (item.post != null) {
          child = PostCard(card: item.post!, keyPrefix: 'saved');
        } else if (item.species != null) {
          child = Padding(
            padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.md),
            child: _SavedSpeciesTile(
              species: item.species!,
              trailing: removeButton,
            ),
          );
        } else {
          child = const SizedBox.shrink();
        }
        return KeyedSubtree(
          key: ValueKey('saved.item.${item.id}'),
          child: child,
        );
      },
    );
  }
}

class _SavedSpeciesTile extends StatelessWidget {
  const _SavedSpeciesTile({required this.species, required this.trailing});

  final SavedSpeciesOut species;
  final Widget trailing;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final primary = species.commonNameTr ?? species.scientificName;
    final tile = CircuifCard(
      padding: const EdgeInsets.all(CircuifSpacing.sm),
      onTap: () => context.push(AppRoutes.speciesDetail(species.id)),
      child: Row(
        children: [
          RemoteImage(
            url: species.coverUrl,
            width: 64,
            height: 64,
            categoryCode: species.categoryCode,
            borderRadius: CircuifRadii.smAll,
          ),
          const SizedBox(width: CircuifSpacing.md),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              spacing: CircuifSpacing.xs,
              children: [
                Text(primary, style: theme.textTheme.titleSmall),
                if (species.commonNameTr != null)
                  ScientificName(
                    species.scientificName,
                    style: theme.textTheme.bodySmall,
                  ),
                Wrap(
                  spacing: CircuifSpacing.xs,
                  children: [
                    if (species.isEndemic) const EndemicChip(),
                    if (species.isProtected) const ProtectedChip(),
                  ],
                ),
              ],
            ),
          ),
          trailing,
        ],
      ),
    );
    if (species.isEndemic || species.isProtected) {
      return IridescentBorder(
        key: ValueKey('saved.iridescent.${species.id}'),
        child: tile,
      );
    }
    return tile;
  }
}
