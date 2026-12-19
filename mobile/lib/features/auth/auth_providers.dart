/// Providers of the auth feature's data layer.
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/fake_api/repositories/fake_auth_repository.dart';
import 'package:circuif/features/auth/data/http_auth_repository.dart';
import 'package:circuif/features/auth/domain/auth_repository.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The auth transport used by `SessionController`.
final authRepositoryProvider = Provider<AuthRepository>((ref) {
  if (Env.useFakeApi) {
    return FakeAuthRepository(ref.watch(fakeBackendProvider));
  }
  return HttpAuthRepository(ref.watch(apiClientProvider));
});
