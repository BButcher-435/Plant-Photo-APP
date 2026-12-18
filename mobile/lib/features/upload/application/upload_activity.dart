/// The capture upload as seen from outside the "Ekle" tab (shell
/// indicator).
library;

import 'package:circuif/features/upload/application/capture_controller.dart';
import 'package:circuif/features/upload/upload_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// A running or failed submission of the capture flow (step C).
final class UploadActivity {
  /// Creates the value.
  const UploadActivity({this.progress, this.failed = false});

  /// Upload progress 0..1 while the photo is sent; `null` in the other
  /// sub-steps (indeterminate).
  final double? progress;

  /// Whether step C stopped at an error and waits for the user.
  final bool failed;

  @override
  bool operator ==(Object other) =>
      other is UploadActivity &&
      other.progress == progress &&
      other.failed == failed;

  @override
  int get hashCode => Object.hash(progress, failed);
}

/// The current submission, or `null` when step C is not shown. Progress
/// is rounded to whole percents so the shell rebuilds at most 100 times.
final uploadActivityProvider = Provider<UploadActivity?>((ref) {
  final state = ref.watch(captureControllerProvider);
  if (state.step != CaptureStep.submitting) {
    return null;
  }
  if (state.hasError) {
    return const UploadActivity(failed: true);
  }
  final progress = state.progress;
  return UploadActivity(
    progress: state.stage == SubmitStage.uploading && progress != null
        ? (progress.clamp(0, 1) * 100).round() / 100
        : null,
  );
});
