import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/features/hub/hub_providers.dart';
import 'package:circuif/features/hub/presentation/hub_labels.dart';
import 'package:circuif/features/hub/presentation/widgets/hub_widgets.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// S15 events hub: contests (active, upcoming, past), announcements and
/// community events (upcoming, past), read-only.
class HubScreen extends StatelessWidget {
  /// Creates the hub; [initialTab] (`contests`, `announcements`, `events`)
  /// selects the first visible tab.
  const HubScreen({super.key, this.initialTab});

  /// The tab to open first (contests when `null` or unknown).
  final String? initialTab;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return DefaultTabController(
      length: 3,
      initialIndex: switch (initialTab) {
        'announcements' => 1,
        'events' => 2,
        _ => 0,
      },
      child: Scaffold(
        key: const ValueKey('hub.screen'),
        appBar: AppBar(
          title: Text(l10n.hubTitle),
          bottom: TabBar(
            tabs: [
              Tab(
                key: const ValueKey('hub.tab.contests'),
                text: l10n.hubTabContests,
              ),
              Tab(
                key: const ValueKey('hub.tab.announcements'),
                text: l10n.hubTabAnnouncements,
              ),
              Tab(
                key: const ValueKey('hub.tab.events'),
                text: l10n.hubTabEvents,
              ),
            ],
          ),
        ),
        body: const TabBarView(
          children: [_ContestsTab(), _AnnouncementsTab(), _EventsTab()],
        ),
      ),
    );
  }
}

/// A row of segment chips above a list.
class _Segments<T> extends StatelessWidget {
  const _Segments({
    required this.values,
    required this.selected,
    required this.label,
    required this.keyOf,
    required this.onSelected,
  });

  final List<T> values;
  final T selected;
  final String Function(T value) label;
  final String Function(T value) keyOf;
  final ValueChanged<T> onSelected;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(
        CircuifSpacing.lg,
        CircuifSpacing.md,
        CircuifSpacing.lg,
        0,
      ),
      child: Wrap(
        spacing: CircuifSpacing.sm,
        children: [
          for (final value in values)
            SelectChip(
              key: ValueKey(keyOf(value)),
              label: label(value),
              selected: value == selected,
              onSelected: (_) => onSelected(value),
            ),
        ],
      ),
    );
  }
}

class _ContestsTab extends StatefulWidget {
  const _ContestsTab();

  @override
  State<_ContestsTab> createState() => _ContestsTabState();
}

class _ContestsTabState extends State<_ContestsTab>
    with AutomaticKeepAliveClientMixin {
  ContestListTab _tab = ContestListTab.active;

  @override
  bool get wantKeepAlive => true;

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final l10n = AppLocalizations.of(context);
    final empty = switch (_tab) {
      ContestListTab.active => l10n.hubContestsEmptyActive,
      ContestListTab.upcoming => l10n.hubContestsEmptyUpcoming,
      ContestListTab.past => l10n.hubContestsEmptyPast,
    };
    return Column(
      children: [
        _Segments<ContestListTab>(
          values: ContestListTab.values,
          selected: _tab,
          label: (tab) => switch (tab) {
            ContestListTab.active => l10n.hubContestsActive,
            ContestListTab.upcoming => l10n.hubContestsUpcoming,
            ContestListTab.past => l10n.hubContestsPast,
          },
          keyOf: (tab) => 'hub.contests.${tab.wire}',
          onSelected: (tab) => setState(() => _tab = tab),
        ),
        Expanded(
          child: PagedListView<ContestOut>(
            key: ValueKey('hub.contests.list.${_tab.wire}'),
            provider: contestListProvider(_tab),
            keyPrefix: 'hub.contests',
            padding: const EdgeInsets.all(CircuifSpacing.lg),
            errorMessage: (context, error) => hubErrorMessage(l10n, error),
            empty: EmptyView(icon: Icons.emoji_events_outlined, title: empty),
            itemBuilder: (context, contest) => ContestCard(contest: contest),
          ),
        ),
      ],
    );
  }
}

class _AnnouncementsTab extends StatelessWidget {
  const _AnnouncementsTab();

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return PagedListView<AnnouncementOut>(
      provider: announcementListProvider,
      keyPrefix: 'hub.announcements',
      padding: const EdgeInsets.all(CircuifSpacing.lg),
      errorMessage: (context, error) => hubErrorMessage(l10n, error),
      empty: EmptyView(
        icon: Icons.campaign_outlined,
        title: l10n.hubAnnouncementsEmpty,
      ),
      itemBuilder: (context, announcement) =>
          AnnouncementTile(announcement: announcement),
    );
  }
}

class _EventsTab extends StatefulWidget {
  const _EventsTab();

  @override
  State<_EventsTab> createState() => _EventsTabState();
}

class _EventsTabState extends State<_EventsTab>
    with AutomaticKeepAliveClientMixin {
  EventListTab _tab = EventListTab.upcoming;

  @override
  bool get wantKeepAlive => true;

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final l10n = AppLocalizations.of(context);
    return Column(
      children: [
        _Segments<EventListTab>(
          values: EventListTab.values,
          selected: _tab,
          label: (tab) => switch (tab) {
            EventListTab.upcoming => l10n.hubEventsUpcoming,
            EventListTab.past => l10n.hubEventsPast,
          },
          keyOf: (tab) => 'hub.events.${tab.wire}',
          onSelected: (tab) => setState(() => _tab = tab),
        ),
        Expanded(
          child: PagedListView<EventOut>(
            key: ValueKey('hub.events.list.${_tab.wire}'),
            provider: eventListProvider(_tab),
            keyPrefix: 'hub.events',
            padding: const EdgeInsets.all(CircuifSpacing.lg),
            errorMessage: (context, error) => hubErrorMessage(l10n, error),
            empty: EmptyView(
              icon: Icons.event_outlined,
              title: _tab == EventListTab.upcoming
                  ? l10n.hubEventsEmptyUpcoming
                  : l10n.hubEventsEmptyPast,
            ),
            itemBuilder: (context, event) => EventCard(event: event),
          ),
        ),
      ],
    );
  }
}
