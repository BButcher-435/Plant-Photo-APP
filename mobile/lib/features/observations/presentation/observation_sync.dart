/// Status polling cadence and change events of own observations.
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Seconds after the submission at which S09 polls a `pending` or
/// `processing` observation (API_NOTES.md 9.3): 1, 3, 5, 8, 12, 17, 25,
/// then every 10 s until 2 minutes, then every 30 s until 10 minutes.
final List<int> observationPollOffsets = () {
  final offsets = <int>[1, 3, 5, 8, 12, 17, 25];
  var t = 25;
  while (t + 10 <= 120) {
    t += 10;
    offsets.add(t);
  }
  while (t + 30 <= 600) {
    t += 30;
    offsets.add(t);
  }
  return List<int>.unmodifiable(offsets);
}();

/// Delay before poll number [index] (0-based), or `null` after the last
/// one (10 minutes).
Duration? observationPollDelay(int index) {
  if (index < 0 || index >= observationPollOffsets.length) {
    return null;
  }
  final previous = index == 0 ? 0 : observationPollOffsets[index - 1];
  return Duration(seconds: observationPollOffsets[index] - previous);
}

/// Whether [status] is still changing on its own (polling continues).
bool isTransientStatus(ObservationStatus status) =>
    status == ObservationStatus.pending ||
    status == ObservationStatus.processing;

/// A change of an own observation made on one screen that other screens
/// apply to their lists (S09 delete or visibility change -> S08).
sealed class ObservationChange {
  const ObservationChange();
}

/// The observation was deleted.
final class ObservationDeleted extends ObservationChange {
  /// Creates the event.
  const ObservationDeleted(this.id);

  /// Its id.
  final String id;
}

/// The observation has new data.
final class ObservationUpdated extends ObservationChange {
  /// Creates the event.
  const ObservationUpdated(this.observation);

  /// The new data.
  final ObservationOut observation;
}

/// The last change event; listen with `ref.listen`.
class ObservationChanges extends Notifier<ObservationChange?> {
  @override
  ObservationChange? build() => null;

  /// Publishes [change].
  void emit(ObservationChange change) => state = change;
}

/// Change events of own observations.
final observationChangesProvider =
    NotifierProvider<ObservationChanges, ObservationChange?>(
      ObservationChanges.new,
    );
