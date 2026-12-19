import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/location/device_location.dart';
import 'package:circuif/core/location/raw_gps_fix.dart';
import 'package:circuif/core/media/camera_capture.dart';
import 'package:circuif/core/media/fixture_file.dart';
import 'package:circuif/core/media/gallery_picker.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/features/settings/domain/settings_models.dart';
import 'package:circuif/features/settings/settings_providers.dart';
import 'package:circuif/features/upload/application/capture_controller.dart';
import 'package:circuif/features/upload/upload_providers.dart';
import 'package:flutter_test/flutter_test.dart';

import 'capture_test_helpers.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late CaptureHarness h;

  CaptureController controller() =>
      h.container.read(captureControllerProvider.notifier);
  CaptureState state() => h.container.read(captureControllerProvider);

  Future<void> takeCameraPhoto() async {
    controller().prefetchLocation();
    final file = await FakeCameraCapture().takePicture();
    controller().useCameraPhoto(file, h.backend.now);
    await pumpEventQueue();
  }

  setUp(() async {
    h = await CaptureHarness.create();
  });

  tearDown(() => h.container.dispose());

  group('camera path', () {
    test('S07-1/S07-3: intent, storage and submit in order with the '
        'default body', () async {
      await takeCameraPhoto();
      expect(state().step, CaptureStep.review);
      expect(state().draft!.source, LocationSource.deviceGps);
      expect(h.location.calls, 1);

      final created = await controller().submit();

      expect(created, isNotNull);
      expect(created!.status, ObservationStatus.pending);
      expect(h.log.calls, ['intent', 'storage', 'submit']);
      final body = h.log.submitBodies.single;
      expect(body['observed_at'], endsWith('Z'));
      expect(body['location_source'], 'device_gps');
      expect(body['location_visibility'], 'generalized');
      expect(body['visibility'], 'public');
      expect(body['note'], isNull);
      expect(body['coordinate_uncertainty_m'], 12);
      expect(state().step, CaptureStep.capture);
      expect(state().draft, isNull);
    });

    test('a denied location leaves the draft without location', () async {
      h.location.failure = LocationFailure.denied;
      await takeCameraPhoto();
      final draft = state().draft!;
      expect(draft.hasLocation, isFalse);
      expect(draft.locationFailure, LocationFailure.denied);
      expect(await controller().submit(), isNull);
      expect(h.log.calls, isEmpty);
    });

    test('note, species and visibility go into the body', () async {
      await takeCameraPhoto();
      final species = (await h.species.list(const SpeciesQuery(q: 'çam')))
          .items
          .first;
      controller()
        ..setNote('  Yamaçta  ')
        ..setSpecies(species)
        ..setVisibility(ContentVisibility.private)
        ..setLocationVisibility(LocationVisibility.hidden);
      await controller().submit();
      final body = h.log.submitBodies.single;
      expect(body['note'], 'Yamaçta');
      expect(body['suggested_species_id'], species.id);
      expect(body['category_code'], species.categoryCode);
      expect(body['visibility'], 'private');
      expect(body['location_visibility'], 'hidden');
    });
  });

  group('gallery path', () {
    test('S07-4: EXIF GPS is sent as location_source exif', () async {
      await controller().pickFromGallery();
      final draft = state().draft!;
      expect(draft.source, LocationSource.exif);
      expect(draft.observedAt, DateTime.utc(2026, 4, 11, 7, 15));
      await controller().submit();
      expect(h.log.submitBodies.single['location_source'], 'exif');
    });

    test('S07-4: without GPS submit waits for a manual location', () async {
      final picker =
          h.container.read(galleryPickerProvider) as FakeGalleryPicker;
      picker.asset = FixtureFiles.withoutGps;
      await controller().pickFromGallery();
      expect(state().draft!.hasLocation, isFalse);
      expect(state().draft!.observedAtNeedsCheck, isTrue);
      expect(await controller().submit(), isNull);
      expect(h.log.calls, isEmpty);

      controller().setManualLocation(
        const RawGpsFix(latitude: 38.5, longitude: 27.5),
      );
      await controller().submit();
      final body = h.log.submitBodies.single;
      expect(body['location_source'], 'manual');
      expect(body['coordinate_uncertainty_m'], isNull);
    });

    test('a cancelled pick keeps step A', () async {
      (h.container.read(galleryPickerProvider) as FakeGalleryPicker).cancel =
          true;
      await controller().pickFromGallery();
      expect(state().step, CaptureStep.capture);
      expect(state().picking, isFalse);
    });
  });

  group('retry rules', () {
    test('S07-5: a network error at step 4 is retried with the same body '
        'and one intent', () async {
      await takeCameraPhoto();
      h.backend.failNext('observations.submit', const NetworkException());

      expect(await controller().submit(), isNull);
      expect(state().step, CaptureStep.submitting);
      expect(state().error, isA<NetworkException>());

      expect(await controller().submit(), isNotNull);
      expect(h.log.calls, ['intent', 'storage', 'submit', 'submit']);
      expect(h.log.submitBodies[0], h.log.submitBodies[1]);
    });

    test('S07-6: upload_missing repeats the storage POST before the next '
        'submit', () async {
      await takeCameraPhoto();
      h.backend.failNext(
        'observations.submit',
        const ProblemException(status: 422, code: 'upload_missing'),
      );
      expect(await controller().submit(), isNotNull);
      expect(h.log.calls, ['intent', 'storage', 'submit', 'storage', 'submit']);
    });

    test('media_already_used restarts from a new intent', () async {
      await takeCameraPhoto();
      h.backend.failNext(
        'observations.submit',
        const ProblemException(status: 409, code: 'media_already_used'),
      );
      expect(await controller().submit(), isNotNull);
      expect(h.log.calls, [
        'intent',
        'storage',
        'submit',
        'intent',
        'storage',
        'submit',
      ]);
      expect(
        h.log.submitBodies[0]['media_id'],
        isNot(h.log.submitBodies[1]['media_id']),
      );
    });

    test('S07-7: 429 at step 2 blocks the retry until Retry-After', () async {
      await takeCameraPhoto();
      h.backend.failNext(
        'media.upload',
        const ProblemException(
          status: 429,
          code: 'rate_limited',
          retryAfter: Duration(seconds: 120),
        ),
      );
      expect(await controller().submit(), isNull);
      expect(state().retryAt, h.backend.now.add(const Duration(seconds: 120)));
      expect(await controller().submit(), isNull);
      expect(h.log.calls, ['intent']);

      h.backend.advance(const Duration(seconds: 121));
      expect(await controller().submit(), isNotNull);
      expect(h.log.calls, ['intent', 'intent', 'storage', 'submit']);
    });

    test('unsupported_content_type is final', () async {
      await takeCameraPhoto();
      h.backend.failNext(
        'media.upload',
        const ProblemException(status: 422, code: 'unsupported_content_type'),
      );
      await controller().submit();
      expect(state().fatal, isTrue);
      expect(await controller().submit(), isNull);
      expect(h.log.calls, ['intent']);
    });

    test(
      'invalid_observed_at goes back to step B with the field marked',
      () async {
        await takeCameraPhoto();
        h.backend.failNext(
          'observations.submit',
          const ProblemException(status: 422, code: 'invalid_observed_at'),
        );
        await controller().submit();
        expect(state().step, CaptureStep.review);
        expect(state().reviewIssue, ReviewIssue.observedAtFuture);

        expect(
          controller().setObservedAt(
            h.backend.now.add(const Duration(days: 1)),
          ),
          isFalse,
        );
        expect(
          controller().setObservedAt(
            h.backend.now.subtract(const Duration(hours: 2)),
          ),
          isTrue,
        );
        expect(state().reviewIssue, isNull);
        expect(await controller().submit(), isNotNull);
        expect(h.log.calls, ['intent', 'storage', 'submit', 'submit']);
      },
    );

    test('unknown_species clears category and species', () async {
      await takeCameraPhoto();
      final species = (await h.species.list(const SpeciesQuery())).items.first;
      controller().setSpecies(species);
      h.backend.failNext(
        'observations.submit',
        const ProblemException(status: 422, code: 'unknown_species'),
      );
      await controller().submit();
      expect(state().step, CaptureStep.review);
      expect(state().reviewIssue, ReviewIssue.invalidSpecies);
      expect(state().draft!.species, isNull);
      expect(state().draft!.categoryCode, isNull);
    });
  });

  group('defaults of a new draft', () {
    test('a species preselected on S11 starts the next draft with its '
        'category', () async {
      final species = (await h.species.list(const SpeciesQuery(q: 'çam')))
          .items
          .first;
      controller().preselectSpecies(species);
      expect(state().step, CaptureStep.capture);
      expect(state().preselectedSpecies?.id, species.id);

      await takeCameraPhoto();
      final draft = state().draft!;
      expect(draft.species?.id, species.id);
      expect(draft.categoryCode, species.categoryCode);

      await controller().submit();
      final body = h.log.submitBodies.single;
      expect(body['suggested_species_id'], species.id);
      expect(body['category_code'], species.categoryCode);
      expect(state().preselectedSpecies, isNull);
    });

    test('a cleared preselection leaves the draft without species', () async {
      final species = (await h.species.list(const SpeciesQuery(q: 'çam')))
          .items
          .first;
      controller()
        ..preselectSpecies(species)
        ..clearPreselectedSpecies();
      await takeCameraPhoto();
      expect(state().draft!.species, isNull);
      expect(state().draft!.categoryCode, isNull);
    });

    test('location precision follows the user settings once loaded', () async {
      final sub = h.container.listen(
        newObservationLocationVisibilityProvider,
        (previous, next) {},
      );
      expect(sub.read(), LocationVisibility.generalized);
      await h.container.read(settingsControllerProvider.future);
      await h.container
          .read(settingsControllerProvider.notifier)
          .change(
            const SettingsUpdate(locationPrecision: LocationVisibility.hidden),
          );
      expect(sub.read(), LocationVisibility.hidden);

      await takeCameraPhoto();
      expect(state().draft!.locationVisibility, LocationVisibility.hidden);
      await controller().submit();
      expect(h.log.submitBodies.single['location_visibility'], 'hidden');
      sub.close();
    });

    test('without loaded settings the draft is generalized and no settings '
        'request is made', () async {
      await takeCameraPhoto();
      expect(state().draft!.locationVisibility, LocationVisibility.generalized);
      expect(
        h.container.read(newObservationLocationVisibilityProvider.exists),
        isFalse,
      );
    });
  });

  group('device location prefetch', () {
    test('a fresh prefetched fix is used for the next camera photo', () async {
      controller().prefetchLocation();
      await pumpEventQueue();
      controller().prefetchLocation();
      final file = await FakeCameraCapture().takePicture();
      controller().useCameraPhoto(file, h.backend.now);
      await pumpEventQueue();
      expect(h.location.calls, 1);
      expect(state().draft!.source, LocationSource.deviceGps);
    });

    test('a prefetched fix older than the limit is asked again when step A '
        'opens and when the photo is taken', () async {
      controller().prefetchLocation();
      await pumpEventQueue();
      expect(h.location.calls, 1);

      // The screen opens again much later: a new request starts.
      h.backend.advance(
        CaptureController.prefetchedFixMaxAge + const Duration(minutes: 1),
      );
      controller().prefetchLocation();
      expect(h.location.calls, 2);

      // The photo comes later still: the old answer is not used either.
      h.backend.advance(
        CaptureController.prefetchedFixMaxAge + const Duration(seconds: 1),
      );
      final file = await FakeCameraCapture().takePicture();
      controller().useCameraPhoto(file, h.backend.now);
      await pumpEventQueue();
      expect(h.location.calls, 3);
      expect(state().draft!.hasLocation, isTrue);
    });

    test(
      'a failed prefetch is not reused after the permission is granted',
      () async {
        h.location.failure = LocationFailure.denied;
        controller().prefetchLocation();
        await pumpEventQueue();
        h.location.failure = null;
        final file = await FakeCameraCapture().takePicture();
        controller().useCameraPhoto(file, h.backend.now);
        await pumpEventQueue();
        expect(h.location.calls, 2);
        expect(state().draft!.source, LocationSource.deviceGps);
        expect(state().draft!.locationFailure, isNull);
      },
    );

    test(
      'leaving step A, discard and a gallery pick drop the prefetch',
      () async {
        controller()
          ..prefetchLocation()
          ..dropLocationPrefetch();
        await pumpEventQueue();
        var file = await FakeCameraCapture().takePicture();
        controller().useCameraPhoto(file, h.backend.now);
        await pumpEventQueue();
        expect(h.location.calls, 2);

        controller()
          ..discard()
          ..prefetchLocation();
        await pumpEventQueue();
        controller().discard();
        file = await FakeCameraCapture().takePicture();
        controller().useCameraPhoto(file, h.backend.now);
        await pumpEventQueue();
        expect(h.location.calls, 4);

        controller()
          ..discard()
          ..prefetchLocation();
        await controller().pickFromGallery();
        controller().discard();
        file = await FakeCameraCapture().takePicture();
        controller().useCameraPhoto(file, h.backend.now);
        await pumpEventQueue();
        expect(h.location.calls, 6);
      },
    );

    test('"Şimdi değil" on the explanation never asks the device', () async {
      final file = await FakeCameraCapture().takePicture();
      controller().useCameraPhoto(file, h.backend.now, requestLocation: false);
      await pumpEventQueue();
      expect(h.location.calls, 0);
      final draft = state().draft!;
      expect(draft.locating, isFalse);
      expect(draft.hasLocation, isFalse);
      expect(draft.locationFailure, LocationFailure.denied);
    });
  });

  test('a new session drops the draft', () async {
    await takeCameraPhoto();
    expect(state().draft, isNotNull);
    await h.container.read(sessionControllerProvider.notifier).signOut();
    expect(state().draft, isNull);
    expect(state().step, CaptureStep.capture);
  });

  test('discard drops the draft and deletes the temporary photo', () async {
    await takeCameraPhoto();
    final photo = state().draft!.photo;
    expect(photo.existsSync(), isTrue);
    controller().discard();
    await pumpEventQueue();
    expect(state().draft, isNull);
    // The file is deleted asynchronously; give slow machines a moment.
    for (var i = 0; i < 100 && photo.existsSync(); i++) {
      await Future<void>.delayed(const Duration(milliseconds: 20));
    }
    expect(photo.existsSync(), isFalse);
    expect(h.container.read(clockProvider).now(), h.backend.now);
  });
}
