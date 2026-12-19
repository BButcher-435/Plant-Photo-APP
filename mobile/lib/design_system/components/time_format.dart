import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:intl/intl.dart';

/// Relative time for less than 7 days ("az önce", "5 dk önce", "3 sa önce",
/// "2 gün önce"), else the absolute date (SCREENS.md 0.1).
String formatRelativeTime(AppLocalizations l10n, DateTime time, DateTime now) {
  final diff = now.difference(time);
  if (diff.inMinutes < 1) {
    return l10n.commonTimeJustNow;
  }
  if (diff.inHours < 1) {
    return l10n.commonTimeMinutesAgo(diff.inMinutes);
  }
  if (diff.inDays < 1) {
    return l10n.commonTimeHoursAgo(diff.inHours);
  }
  if (diff.inDays < 7) {
    return l10n.commonTimeDaysAgo(diff.inDays);
  }
  return formatAbsoluteDate(time);
}

/// `d MMMM y, HH:mm` in the device's local time with the `tr` locale
/// ("12 Nisan 2026, 09:30").
String formatAbsoluteDateTime(DateTime time) =>
    DateFormat('d MMMM y, HH:mm', 'tr').format(time.toLocal());

/// `d MMMM y` in local time with the `tr` locale ("12 Nisan 2026").
String formatAbsoluteDate(DateTime time) =>
    DateFormat('d MMMM y', 'tr').format(time.toLocal());
