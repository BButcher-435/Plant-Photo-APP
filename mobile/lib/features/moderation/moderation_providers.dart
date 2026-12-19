/// Providers of the moderation feature's data layer.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/fake_api/moderation/fake_moderation_repository.dart';
import 'package:circuif/fake_api/moderation/fake_moderation_world.dart';
import 'package:circuif/features/moderation/data/http_moderation_repository.dart';
import 'package:circuif/features/moderation/domain/moderation_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The moderation repository.
final moderationRepositoryProvider = Provider<ModerationRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeModerationRepository(
      ref.watch(fakeModerationWorldProvider),
      ref.read(accessTokenGateProvider),
    );
  }
  return HttpModerationRepository(ref.watch(apiClientProvider));
});
