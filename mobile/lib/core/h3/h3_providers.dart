/// The app-wide [H3Service].
library;

import 'package:circuif/app/env.dart';
import 'package:circuif/core/h3/h3_service.dart';
import 'package:circuif/fake_api/fake_h3.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:h3_flutter/h3_flutter.dart';

/// Loads the native H3 library of `h3_flutter` (bundled with the Android
/// and Linux builds); [UnavailableH3Service] when it cannot be loaded, so
/// the app still works with circles instead of hexagons and without
/// `near`.
H3Service loadNativeH3Service() {
  try {
    final loaded = const H3Factory().load();
    if (loaded is H3) {
      return NativeH3Service(loaded);
    }
  } on Object {
    return const UnavailableH3Service();
  }
  return const UnavailableH3Service();
}

/// H3 for drawing cells and computing `near`. Loaded once; in fake mode the
/// fake world's grid cells are layered under the native library. Tests
/// override it (`TestH3Service` in `test/helpers/`).
final h3ServiceProvider = Provider<H3Service>((ref) {
  final native = loadNativeH3Service();
  if (Env.useFakeApi) {
    return LayeredH3Service(native, const FakeGridH3Service());
  }
  return native;
});
