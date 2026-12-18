import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/hub_providers.dart';
import 'package:circuif/features/hub/presentation/hub_labels.dart';
import 'package:circuif/features/hub/presentation/widgets/hub_widgets.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// S17 contest leaderboard (`limit=100`). Refreshes every 30 s while the
/// screen is open and the results are not final.
class ContestLeaderboardScreen extends ConsumerStatefulWidget {
  /// Creates the screen for [slug].
  const ContestLeaderboardScreen({super.key, required this.slug});

  /// Contest slug.
  final String slug;

  /// Refresh interval while not finalized.
  static const Duration refreshInterval = Duration(seconds: 30);

  @override
  ConsumerState<ContestLeaderboardScreen> createState() =>
      _ContestLeaderboardScreenState();
}

class _ContestLeaderboardScreenState
    extends ConsumerState<ContestLeaderboardScreen> {
  LeaderboardOut? _board;
  Object? _error;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    _timer?.cancel();
    try {
      final board = await ref
          .read(hubRepositoryProvider)
          .leaderboard(widget.slug);
      if (!mounted) {
        return;
      }
      setState(() {
        _board = board;
        _error = null;
      });
    } on Object catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _error = error);
    }
    final board = _board;
    if (board != null && !board.finalized && mounted) {
      _timer = Timer(ContestLeaderboardScreen.refreshInterval, () {
        if (mounted) {
          unawaited(_load());
        }
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final board = _board;
    Widget body;
    if (board == null && _error == null) {
      body = const LoadingView(key: ValueKey('leaderboard.loading'));
    } else if (board == null) {
      body = ErrorView(
        key: const ValueKey('leaderboard.error'),
        retryKey: const ValueKey('leaderboard.error.retry'),
        message: hubErrorMessage(l10n, _error ?? const NetworkException()),
        onRetry: () {
          setState(() => _error = null);
          unawaited(_load());
        },
      );
    } else {
      body = _Board(board: board, onRefresh: _load);
    }
    return Scaffold(
      key: const ValueKey('leaderboard.screen'),
      appBar: AppBar(title: Text(l10n.hubLeaderboard)),
      body: body,
    );
  }
}

class _Board extends StatelessWidget {
  const _Board({required this.board, required this.onRefresh});

  final LeaderboardOut board;
  final Future<void> Function() onRefresh;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final me = board.me;
    final myRank = me != null && me.joined ? me.rank : null;
    final seen = <int>{};
    final keys = [
      for (var i = 0; i < board.items.length; i++)
        seen.add(board.items[i].rank)
            ? 'leaderboard.item.${board.items[i].rank}'
            : 'leaderboard.item.${board.items[i].rank}.$i',
    ];
    final inList =
        myRank != null && board.items.any((item) => item.rank == myRank);
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.all(CircuifSpacing.lg),
          child: Row(
            children: [
              InfoChip(
                key: ValueKey(
                  board.finalized ? 'leaderboard.final' : 'leaderboard.live',
                ),
                label: board.finalized
                    ? l10n.hubLeaderboardFinal
                    : l10n.hubLeaderboardLive,
                icon: board.finalized
                    ? Icons.verified_rounded
                    : Icons.sensors_rounded,
              ),
            ],
          ),
        ),
        Expanded(
          child: RefreshIndicator(
            onRefresh: onRefresh,
            child: board.items.isEmpty
                ? ListView(
                    physics: const AlwaysScrollableScrollPhysics(),
                    children: [
                      EmptyView(
                        icon: Icons.leaderboard_outlined,
                        title: l10n.hubLeaderboardEmpty,
                      ),
                    ],
                  )
                : ListView.separated(
                    key: const ValueKey('leaderboard.list'),
                    physics: const AlwaysScrollableScrollPhysics(),
                    padding: const EdgeInsets.symmetric(
                      horizontal: CircuifSpacing.lg,
                    ),
                    itemCount: board.items.length,
                    separatorBuilder: (context, index) =>
                        const SizedBox(height: CircuifSpacing.sm),
                    itemBuilder: (context, index) {
                      final item = board.items[index];
                      return _Row(
                        key: ValueKey(keys[index]),
                        item: item,
                        highlighted: myRank != null && item.rank == myRank,
                      );
                    },
                  ),
          ),
        ),
        if (me != null && myRank != null && !inList)
          Material(
            key: const ValueKey('leaderboard.me'),
            color: theme.colorScheme.primaryContainer,
            child: Padding(
              padding: const EdgeInsets.all(CircuifSpacing.lg),
              child: Row(
                children: [
                  Expanded(child: Text(l10n.hubYourRank(myRank.toString()))),
                  Text(l10n.hubPoints(formatScore(me.score))),
                ],
              ),
            ),
          ),
      ],
    );
  }
}

class _Row extends StatelessWidget {
  const _Row({super.key, required this.item, required this.highlighted});

  final LeaderboardItemOut item;
  final bool highlighted;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final podium = item.rank <= 3;
    return DecoratedBox(
      decoration: BoxDecoration(
        color: highlighted
            ? theme.colorScheme.primaryContainer
            : theme.colorScheme.surfaceContainerLow,
        borderRadius: CircuifRadii.mdAll,
      ),
      child: Padding(
        padding: const EdgeInsets.all(CircuifSpacing.md),
        child: Row(
          children: [
            SizedBox(
              width: 36,
              child: Text(
                '${item.rank}',
                style: podium
                    ? theme.textTheme.titleLarge
                    : theme.textTheme.titleMedium,
              ),
            ),
            Expanded(child: HubUserChip(user: item.user)),
            if (item.isWinner)
              Padding(
                padding: const EdgeInsets.only(right: CircuifSpacing.sm),
                child: Icon(
                  Icons.workspace_premium_rounded,
                  color: theme.colorScheme.tertiary,
                  semanticLabel: l10n.hubWinner,
                ),
              ),
            Column(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Text(
                  l10n.hubPoints(formatScore(item.score)),
                  style: theme.textTheme.titleSmall,
                ),
                Text(
                  l10n.hubEntryCount(item.entryCount),
                  style: theme.textTheme.bodySmall,
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
