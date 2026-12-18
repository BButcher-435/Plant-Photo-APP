/// Turkish labels and small formatting helpers of the hub screens.
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/features/hub/domain/hub_models.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';

/// Label of a contest status (SCREENS.md 0.6).
String contestStatusLabel(AppLocalizations l10n, ContestStatus s) =>
    switch (s) {
      ContestStatus.scheduled => l10n.hubContestStatusScheduled,
      ContestStatus.active => l10n.hubContestStatusActive,
      ContestStatus.finished => l10n.hubContestStatusFinished,
      ContestStatus.archived => l10n.hubContestStatusArchived,
      ContestStatus.draft ||
      ContestStatus.unknown => l10n.hubContestStatusOther,
    };

/// Label of a scoring rule.
String scoringLabel(AppLocalizations l10n, ContestScoring s) => switch (s) {
  ContestScoring.uniqueSpecies => l10n.hubScoringUniqueSpecies,
  ContestScoring.verifiedCount => l10n.hubScoringVerifiedCount,
  ContestScoring.rarityWeighted => l10n.hubScoringRarityWeighted,
  ContestScoring.endemicCount => l10n.hubScoringEndemicCount,
  ContestScoring.unknown => l10n.hubScoringOther,
};

/// Label of an entry status.
String entryStatusLabel(AppLocalizations l10n, EntryStatus s) => switch (s) {
  EntryStatus.counted => l10n.hubEntryCounted,
  EntryStatus.pending || EntryStatus.unknown => l10n.hubEntryPending,
  EntryStatus.disqualified => l10n.hubEntryDisqualified,
};

/// Label of an event kind.
String eventKindLabel(AppLocalizations l10n, EventKind k) => switch (k) {
  EventKind.fieldTrip => l10n.hubEventKindFieldTrip,
  EventKind.workshop => l10n.hubEventKindWorkshop,
  EventKind.bioblitz => l10n.hubEventKindBioblitz,
  EventKind.ceremony => l10n.hubEventKindCeremony,
  EventKind.online => l10n.hubEventKindOnline,
  EventKind.other || EventKind.unknown => l10n.hubEventKindOther,
};

/// Label of an event status.
String eventStatusLabel(AppLocalizations l10n, EventStatus s) => switch (s) {
  EventStatus.published => l10n.hubEventStatusPublished,
  EventStatus.cancelled => l10n.hubEventStatusCancelled,
  EventStatus.completed => l10n.hubEventStatusCompleted,
  EventStatus.draft || EventStatus.unknown => l10n.hubEventStatusOther,
};

/// Label of an announcement kind.
String announcementKindLabel(AppLocalizations l10n, AnnouncementKind k) =>
    switch (k) {
      AnnouncementKind.system => l10n.hubAnnouncementKindSystem,
      AnnouncementKind.contest => l10n.hubAnnouncementKindContest,
      AnnouncementKind.event => l10n.hubAnnouncementKindEvent,
      AnnouncementKind.maintenance => l10n.hubAnnouncementKindMaintenance,
      AnnouncementKind.unknown => l10n.hubAnnouncementKindOther,
    };

/// Label of a badge tier.
String badgeTierLabel(AppLocalizations l10n, BadgeTier t) => switch (t) {
  BadgeTier.bronze => l10n.hubBadgeTierBronze,
  BadgeTier.silver => l10n.hubBadgeTierSilver,
  BadgeTier.gold => l10n.hubBadgeTierGold,
  BadgeTier.platinum => l10n.hubBadgeTierPlatinum,
  BadgeTier.special || BadgeTier.unknown => l10n.hubBadgeTierSpecial,
};

/// A score without a trailing `.0` (`3`, `2.4`).
String formatScore(double score) {
  if (score == score.roundToDouble()) {
    return score.toInt().toString();
  }
  return score.toStringAsFixed(1).replaceAll('.', ',');
}

/// The coarse time phrase of a contest card, from the device clock [now]
/// (SCREENS.md S15: days left, days until the start, or the end date).
String contestTimePhrase(
  AppLocalizations l10n,
  ContestOut contest,
  DateTime now,
  String Function(DateTime time) formatDate,
) {
  switch (contest.status) {
    case ContestStatus.active:
      final left = contest.endsAt.difference(now);
      if (left.inDays >= 1) {
        return l10n.hubDaysLeft(left.inDays);
      }
      if (left.inHours >= 1) {
        return l10n.hubHoursLeft(left.inHours);
      }
      return l10n.hubEndsSoon;
    case ContestStatus.scheduled:
      final until = contest.startsAt.difference(now);
      if (until.inDays >= 1) {
        return l10n.hubStartsInDays(until.inDays);
      }
      if (until.inHours >= 1) {
        return l10n.hubStartsInHours(until.inHours);
      }
      return l10n.hubStartsSoon;
    case ContestStatus.finished:
    case ContestStatus.archived:
    case ContestStatus.draft:
    case ContestStatus.unknown:
      return l10n.hubEndedOn(formatDate(contest.endsAt.toLocal()));
  }
}

/// Category names for [codes] from the categories of the species API;
/// unknown codes are shown as they are.
String categoryNames(
  AppLocalizations l10n,
  List<String> codes,
  List<CategoryOut> categories,
) {
  if (codes.isEmpty) {
    return l10n.hubAllCategories;
  }
  final byCode = {for (final c in categories) c.code: c.nameTr};
  return codes.map((code) => byCode[code] ?? code).join(', ');
}

/// Turkish message of a hub error.
String hubErrorMessage(AppLocalizations l10n, Object error) {
  if (error is ProblemException) {
    switch (error.code) {
      case 'contest_not_found':
        return l10n.hubContestNotFound;
      case 'contest_closed':
        return l10n.hubContestClosed;
      case 'event_not_found':
        return l10n.hubEventNotFound;
      case 'announcement_not_found':
        return l10n.hubAnnouncementNotFound;
    }
  }
  return problemMessage(l10n, error);
}
