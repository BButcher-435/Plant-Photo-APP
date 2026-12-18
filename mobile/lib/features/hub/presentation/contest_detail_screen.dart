import 'dart:async';

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/hub_providers.dart';
import 'package:circuif/features/hub/presentation/hub_labels.dart';
import 'package:circuif/features/hub/presentation/widgets/hub_widgets.dart';
import 'package:circuif/features/species/species_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// `HH:MM:SS` of [remaining] (negative values show `00:00:00`); longer
/// than a day as "{d} gün HH:MM:SS".
String formatCountdown(AppLocalizations l10n, Duration remaining) {
  final total = remaining.isNegative ? 0 : remaining.inSeconds;
  final days = total ~/ 86400;
  String two(int v) => v.toString().padLeft(2, '0');
  final time =
      '${two((total % 86400) ~/ 3600)}:${two((total % 3600) ~/ 60)}:'
      '${two(total % 60)}';
  return days > 0 ? l10n.hubCountdownDays(days, time) : time;
}

/// S16 contest detail: rules, live countdown, joining and the user's
/// standing.
///
/// The countdown runs on the monotonic clock from the response
/// (`seconds_remaining`), never on the device's wall clock. When it
/// reaches 0 the detail is fetched again after 5 s, then every 30 s until
/// the status changes.
class ContestDetailScreen extends ConsumerStatefulWidget {
  /// Creates the screen for [slug].
  const ContestDetailScreen({super.key, required this.slug});

  /// Contest slug.
  final String slug;

  @override
  ConsumerState<ContestDetailScreen> createState() =>
      _ContestDetailScreenState();
}

class _ContestDetailScreenState extends ConsumerState<ContestDetailScreen> {
  ContestDetailOut? _detail;
  Object? _error;
  bool _loading = true;
  bool _joining = false;
  bool _justJoined = false;
  Duration? _target;
  ContestStatus? _waitingStatus;
  Timer? _ticker;
  Timer? _refetch;

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  @override
  void dispose() {
    _ticker?.cancel();
    _refetch?.cancel();
    super.dispose();
  }

  Duration get _now => ref.read(clockProvider).monotonic();

  Future<void> _load() async {
    try {
      final detail = await ref.read(hubRepositoryProvider).contest(widget.slug);
      if (!mounted) {
        return;
      }
      _apply(detail);
    } on Object catch (error) {
      if (!mounted) {
        return;
      }
      setState(() {
        _loading = false;
        if (_detail == null) {
          _error = error;
        }
      });
      if (_waitingStatus != null) {
        _scheduleRefetch(const Duration(seconds: 30));
      }
    }
  }

  void _apply(ContestDetailOut detail) {
    _ticker?.cancel();
    final seconds = detail.secondsRemaining;
    final waiting = _waitingStatus;
    setState(() {
      _detail = detail;
      _error = null;
      _loading = false;
      _target = seconds == null ? null : _now + Duration(seconds: seconds);
    });
    if (waiting != null && detail.contest.status == waiting) {
      _scheduleRefetch(const Duration(seconds: 30));
      return;
    }
    _waitingStatus = null;
    if (_target != null) {
      _ticker = Timer.periodic(const Duration(seconds: 1), (_) => _tick());
    }
  }

  void _tick() {
    if (!mounted) {
      return;
    }
    final target = _target;
    setState(() {});
    if (target != null && _now >= target && _waitingStatus == null) {
      _ticker?.cancel();
      _waitingStatus = _detail?.contest.status;
      _scheduleRefetch(const Duration(seconds: 5));
    }
  }

  void _scheduleRefetch(Duration after) {
    _refetch?.cancel();
    _refetch = Timer(after, () {
      if (mounted) {
        unawaited(_load());
      }
    });
  }

  Future<void> _join() async {
    if (_joining) {
      return;
    }
    setState(() => _joining = true);
    final l10n = AppLocalizations.of(context);
    try {
      final me = await ref.read(hubRepositoryProvider).join(widget.slug);
      if (!mounted) {
        return;
      }
      setState(() {
        _joining = false;
        _justJoined = true;
        _detail = _detail?.withMe(me);
      });
      ref.invalidate(contestListProvider);
    } on Object catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _joining = false);
      showAppSnackBar(context, hubErrorMessage(l10n, error), isError: true);
      if (error is ProblemException && error.code == 'contest_closed') {
        await _load();
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final detail = _detail;
    Widget body;
    if (detail == null && _loading) {
      body = const LoadingView(key: ValueKey('contest.loading'));
    } else if (detail == null) {
      body = ErrorView(
        key: const ValueKey('contest.error'),
        retryKey: const ValueKey('contest.error.retry'),
        message: hubErrorMessage(l10n, _error ?? const NetworkException()),
        onRetry: () {
          setState(() => _loading = true);
          unawaited(_load());
        },
      );
    } else {
      body = RefreshIndicator(
        onRefresh: _load,
        child: _ContestBody(
          detail: detail,
          countdown: _target == null ? null : _target! - _now,
          joining: _joining,
          justJoined: _justJoined,
          onJoin: _join,
        ),
      );
    }
    return Scaffold(
      key: const ValueKey('contest.screen'),
      appBar: AppBar(
        title: Text(detail?.contest.title ?? l10n.hubContestTitle),
      ),
      body: body,
    );
  }
}

class _ContestBody extends ConsumerWidget {
  const _ContestBody({
    required this.detail,
    required this.countdown,
    required this.joining,
    required this.justJoined,
    required this.onJoin,
  });

  final ContestDetailOut detail;
  final Duration? countdown;
  final bool joining;
  final bool justJoined;
  final VoidCallback onJoin;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final contest = detail.contest;
    final categories = ref.watch(speciesCategoriesProvider).value ?? const [];
    final me = detail.me;
    final prize = contest.prizeBadge;
    final small = theme.textTheme.bodyMedium;
    return ListView(
      key: const ValueKey('contest.list'),
      physics: const AlwaysScrollableScrollPhysics(),
      padding: const EdgeInsets.all(CircuifSpacing.lg),
      children: [
        HubCover(url: contest.coverUrl, height: 180),
        Row(
          children: [
            Expanded(
              child: Text(contest.title, style: theme.textTheme.titleLarge),
            ),
            ContestStatusChip(status: contest.status),
          ],
        ),
        const SizedBox(height: CircuifSpacing.md),
        _StatusBlock(detail: detail, countdown: countdown),
        const SizedBox(height: CircuifSpacing.lg),
        Text(l10n.hubScoringLabel(scoringLabel(l10n, contest.scoringRule))),
        const SizedBox(height: CircuifSpacing.xs),
        Text(
          l10n.hubCategoriesLabel(
            categoryNames(l10n, contest.categories, categories),
          ),
          style: small,
        ),
        if (contest.regionName != null) ...[
          const SizedBox(height: CircuifSpacing.xs),
          Text(l10n.hubRegionLabel(contest.regionName!), style: small),
        ],
        if (contest.endemicOnly) ...[
          const SizedBox(height: CircuifSpacing.xs),
          Text(l10n.hubEndemicOnly, style: small),
        ],
        if (detail.maxEntriesPerUser != null) ...[
          const SizedBox(height: CircuifSpacing.xs),
          Text(l10n.hubMaxEntries(detail.maxEntriesPerUser!), style: small),
        ],
        Text(l10n.hubParticipants(contest.participantCount), style: small),
        const SizedBox(height: CircuifSpacing.lg),
        if (me != null && me.joined)
          _MeBlock(slug: contest.slug, me: me)
        else if (contest.status.canJoin)
          PrimaryButton(
            key: const ValueKey('contest.join'),
            label: l10n.hubJoin,
            icon: Icons.how_to_reg_rounded,
            isLoading: joining,
            onPressed: joining ? null : onJoin,
          ),
        if (justJoined) ...[
          const SizedBox(height: CircuifSpacing.sm),
          Text(
            l10n.hubJoined,
            key: const ValueKey('contest.joined'),
            style: small,
          ),
        ],
        const SizedBox(height: CircuifSpacing.sm),
        if (me == null || !me.joined)
          SecondaryButton(
            key: const ValueKey('contest.leaderboard'),
            label: l10n.hubLeaderboard,
            icon: Icons.leaderboard_outlined,
            onPressed: () =>
                context.push(AppRoutes.contestLeaderboard(contest.slug)),
          ),
        if (prize != null) ...[
          const SizedBox(height: CircuifSpacing.lg),
          CircuifCard(
            key: const ValueKey('contest.prize'),
            child: Row(
              children: [
                Icon(
                  Icons.emoji_events_rounded,
                  size: 40,
                  color: theme.colorScheme.tertiary,
                ),
                const SizedBox(width: CircuifSpacing.md),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        l10n.hubPrizeTitle,
                        style: theme.textTheme.labelMedium,
                      ),
                      Text(prize.nameTr, style: theme.textTheme.titleMedium),
                      Text(badgeTierLabel(l10n, prize.tier), style: small),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ],
        if (detail.description != null) ...[
          const SizedBox(height: CircuifSpacing.lg),
          Text(detail.description!),
        ],
        if (detail.rulesText != null)
          ExpansionTile(
            key: const ValueKey('contest.rules'),
            tilePadding: EdgeInsets.zero,
            title: Text(l10n.hubRulesTitle),
            children: [
              Align(
                alignment: Alignment.centerLeft,
                child: Text(detail.rulesText!),
              ),
            ],
          ),
      ],
    );
  }
}

class _StatusBlock extends StatelessWidget {
  const _StatusBlock({required this.detail, required this.countdown});

  final ContestDetailOut detail;
  final Duration? countdown;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final status = detail.contest.status;
    final remaining = countdown;
    if (remaining != null &&
        (status == ContestStatus.scheduled || status == ContestStatus.active)) {
      return Column(
        key: const ValueKey('contest.countdown'),
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            status == ContestStatus.scheduled
                ? l10n.hubCountdownStarts
                : l10n.hubCountdownEnds,
            style: theme.textTheme.labelLarge,
          ),
          Text(
            formatCountdown(l10n, remaining),
            key: const ValueKey('contest.countdown.text'),
            style: theme.textTheme.headlineSmall,
          ),
        ],
      );
    }
    if (status == ContestStatus.finished || status == ContestStatus.archived) {
      final finalized = detail.finalizedAt != null;
      return Text(
        finalized ? l10n.hubFinalized : l10n.hubFinalizing,
        key: ValueKey(finalized ? 'contest.finalized' : 'contest.finalizing'),
        style: theme.textTheme.titleMedium,
      );
    }
    return const SizedBox.shrink();
  }
}

class _MeBlock extends StatelessWidget {
  const _MeBlock({required this.slug, required this.me});

  final String slug;
  final ContestMeOut me;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    return CircuifCard(
      key: const ValueKey('contest.me'),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              if (me.isWinner) ...[
                Icon(
                  Icons.workspace_premium_rounded,
                  key: const ValueKey('contest.me.winner'),
                  color: theme.colorScheme.tertiary,
                  semanticLabel: l10n.hubWinner,
                ),
                const SizedBox(width: CircuifSpacing.sm),
              ],
              Expanded(
                child: Text(
                  l10n.hubMeSummary(
                    formatScore(me.score),
                    me.rank?.toString() ?? '-',
                    me.entryCount,
                  ),
                  style: theme.textTheme.titleSmall,
                ),
              ),
            ],
          ),
          const SizedBox(height: CircuifSpacing.sm),
          Wrap(
            spacing: CircuifSpacing.sm,
            runSpacing: CircuifSpacing.sm,
            children: [
              SecondaryButton(
                key: const ValueKey('contest.myEntries'),
                label: l10n.hubMyEntries,
                icon: Icons.photo_library_outlined,
                onPressed: () => context.push(AppRoutes.contestEntries(slug)),
              ),
              SecondaryButton(
                key: const ValueKey('contest.leaderboard'),
                label: l10n.hubLeaderboard,
                icon: Icons.leaderboard_outlined,
                onPressed: () =>
                    context.push(AppRoutes.contestLeaderboard(slug)),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
