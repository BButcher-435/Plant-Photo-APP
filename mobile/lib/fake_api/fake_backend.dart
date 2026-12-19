/// The in-memory fake server behind `CIRCUIF_FAKE_API=true`.
library;

import 'dart:math';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/core/models/species.dart';
import 'package:circuif/core/models/user.dart';
import 'package:circuif/core/time/clock.dart';
import 'package:circuif/fake_api/fake_cells.dart';
import 'package:circuif/fake_api/fake_records.dart';
import 'package:circuif/fake_api/fixtures/world_seed.dart';

/// Called when an observation changes status (lifecycle or review).
typedef ObservationStatusListener = void Function(
  FakeObservation observation,
  ObservationStatus previous,
);

/// One stateful fake world (users, sessions, species, observations, media)
/// that enforces the server's client-visible rules.
///
/// Every fake repository starts an operation with `await backend.call(id)`
/// (latency, offline simulation, injected errors) and authenticates with
/// [userForToken] inside `AccessTokenGate.authorized`, so the token logic of
/// `SessionController` runs in fake mode too.
///
/// Feature fakes (`lib/fake_api/<feature>/`) keep their own state, read
/// users, species and observations from here, and register an
/// [addResetListener] callback so [reseed] clears them.
final class FakeBackend {
  /// Creates a seeded world. The app passes a 250 ms base [latency] (plus up
  /// to 150 ms jitter); tests keep zero.
  FakeBackend({
    Clock? clock,
    this.latency = Duration.zero,
    this.accessTokenLifetime = const Duration(minutes: 15),
    int seed = 42,
  }) : clock = clock ?? SystemClock(),
       _seed = seed,
       _random = Random(seed) {
    _seedWorld();
  }

  /// Time source of every fake timestamp and the lifecycle.
  final Clock clock;

  /// Base latency per call (0 disables latency and jitter).
  Duration latency;

  /// Lifetime of fake access tokens.
  Duration accessTokenLifetime;

  /// When true every call throws [NetworkException].
  bool offline = false;

  final int _seed;
  Random _random;
  int _idCounter = 0;
  int _tokenCounter = 0;

  final Map<String, ApiException> _failNext = {};
  final List<void Function()> _resetListeners = [];

  /// Status change listeners (feature fakes create notifications, feed
  /// items or map points from them).
  final List<ObservationStatusListener> statusListeners = [];

  /// Users by id.
  final Map<String, FakeUser> users = {};

  /// Seed user ids by seed key (`demo`, `expert`, `elif`, `can`).
  final Map<String, String> userIdsByKey = {};

  /// Species by id, in seed order.
  final Map<String, FakeSpecies> species = {};

  /// Species ids by seed key (`crocus_ancyrensis`, `pinus_brutia`, ...).
  final Map<String, String> speciesIdsByKey = {};

  /// Observations by id, oldest first.
  final Map<String, FakeObservation> observations = {};

  /// Upload intents by media id.
  final Map<String, FakeMedia> media = {};

  /// Species bookmarks as `'<userId>|<speciesId>'`.
  final Set<String> speciesBookmarks = {};

  final Map<String, _AccessSession> _access = {};
  final Map<String, _RefreshSession> _refresh = {};

  /// The user of the last successful sign-in (fake mode has one device).
  String? lastSignedInUserId;

  /// Categories in API order.
  List<CategoryOut> get categories => seedCategories;

  /// Current fake time (UTC).
  DateTime get now => clock.now();

  /// A fresh UUID-shaped id (deterministic per world).
  String nextId() {
    _idCounter++;
    final hex = _idCounter.toRadixString(16).padLeft(12, '0');
    final r = _random.nextInt(0xffff).toRadixString(16).padLeft(4, '0');
    return '0000${r}0-0000-4000-8000-$hex';
  }

  /// Seeded random source for feature fakes.
  Random get random => _random;

  // ---------------------------------------------------------------- control

  /// Makes the next call of [operationId] throw [error].
  void failNext(String operationId, ApiException error) {
    _failNext[operationId] = error;
  }

  /// Applies latency, offline simulation and injected errors. Every fake
  /// repository method awaits this first with its `ApiOperation.id`.
  Future<void> call(String operationId) async {
    if (latency > Duration.zero) {
      await Future<void>.delayed(
        latency + Duration(milliseconds: _random.nextInt(151)),
      );
    }
    if (offline) {
      throw const NetworkException();
    }
    final injected = _failNext.remove(operationId);
    if (injected != null) {
      throw injected;
    }
    tick();
  }

  /// Registers a callback run by [reseed] after the core world is rebuilt.
  void addResetListener(void Function() listener) =>
      _resetListeners.add(listener);

  /// Rebuilds the world from the seed and ends every session.
  void reseed() {
    users.clear();
    userIdsByKey.clear();
    species.clear();
    speciesIdsByKey.clear();
    observations.clear();
    media.clear();
    speciesBookmarks.clear();
    _access.clear();
    _refresh.clear();
    _failNext.clear();
    lastSignedInUserId = null;
    _idCounter = 0;
    _random = Random(_seed);
    _seedWorld();
    for (final listener in List.of(_resetListeners)) {
      listener();
    }
  }

  /// Advances a [FakeClock] (tests) and runs the lifecycle.
  void advance(Duration by) {
    final current = clock;
    if (current is FakeClock) {
      current.advance(by);
    }
    tick();
  }

  // ---------------------------------------------------------------- seed

  void _seedWorld() {
    final start = now;
    for (final s in seedUsers) {
      final id = nextId();
      userIdsByKey[s.key] = id;
      users[id] = FakeUser(
        id: id,
        email: s.email,
        username: s.username,
        displayName: s.displayName,
        createdAt: start.subtract(const Duration(days: 120)),
        role: s.role,
        specialties: s.specialties,
        avatarUrl: s.avatarStem == null ? null : fixtureImageUrl(s.avatarStem!),
        profileVisibility: s.privateProfile
            ? ContentVisibility.private
            : ContentVisibility.public,
        bio: s.bio,
        locationLabel: s.locationLabel,
      );
    }
    for (final s in seedSpecies) {
      final id = nextId();
      speciesIdsByKey[s.key] = id;
      species[id] = FakeSpecies(buildSpeciesDetail(s, id));
    }
    var minute = 0;
    for (final s in seedObservations) {
      final place = seedPlaces[s.place];
      final (lat, lng) = jitterAround(place, _random);
      final speciesId = s.species == null ? null : speciesIdsByKey[s.species];
      final sp = speciesId == null ? null : species[speciesId];
      minute += 37;
      final created = start.subtract(
        Duration(days: s.daysAgo, minutes: minute % 600),
      );
      final verified = s.status == ObservationStatus.verified;
      final id = nextId();
      observations[id] = FakeObservation(
        id: id,
        ownerId: userIdsByKey[s.owner]!,
        createdAt: created,
        observedAt: created.subtract(const Duration(minutes: 20)),
        rawLatitude: lat,
        rawLongitude: lng,
        rawAltitudeM: place.altitude,
        status: s.status,
        visibility: s.visibility,
        requestedLocationVisibility: s.locationVisibility,
        imageUrl: fixtureImageUrl(
          sp == null ? 'post_3' : 'species_${s.species}',
        ),
        categoryCode: sp?.summary.categoryCode ?? 'plant',
        speciesId: (verified && !s.suggestedOnly) ? speciesId : null,
        suggestedSpeciesId: speciesId,
        note: s.note,
        verifiedAt: verified ? created.add(const Duration(seconds: 8)) : null,
        verificationMethod: verified ? VerificationMethod.automatic : null,
        rejectionReason: s.rejection,
        confidenceScore: verified ? 0.92 : null,
      );
    }
  }

  // ---------------------------------------------------------------- users

  /// The user with [id], or throws 404 `user_not_found`.
  FakeUser requireUserById(String id) {
    final user = users[id];
    if (user == null || user.status == UserStatus.deleted) {
      throw const ProblemException(status: 404, code: 'user_not_found');
    }
    return user;
  }

  /// The user with [email] (case-insensitive), if any.
  FakeUser? userByEmail(String email) {
    final wanted = email.trim().toLowerCase();
    for (final user in users.values) {
      if (user.email.toLowerCase() == wanted) {
        return user;
      }
    }
    return null;
  }

  /// The user with [username] (case-insensitive), if any.
  FakeUser? userByUsername(String username) {
    final wanted = username.trim().toLowerCase();
    for (final user in users.values) {
      if (user.username.toLowerCase() == wanted) {
        return user;
      }
    }
    return null;
  }

  /// The user [viewerId] sees as the author of content by [ownerId]:
  /// `null` for inactive accounts.
  PublicUserOut? publicUser(String ownerId) {
    final user = users[ownerId];
    if (user == null || !user.isActive) {
      return null;
    }
    return user.toPublic();
  }

  // ---------------------------------------------------------------- auth

  /// Passwords the fake rejects as `too_common`.
  static const Set<String> commonPasswords = {
    '1234567890',
    'password123',
    'qwertyuiop',
    '12345678910',
    'password1234',
    'qwerty1234',
    '1111111111',
    '0000000000',
    'abcdefghij',
    'parola1234',
    'sifre12345',
    'iloveyou12',
    'football12',
    'welcome123',
    'admin12345',
    'letmein123',
    'monkey1234',
    'dragon1234',
    'sunshine12',
    'princess12',
  };

  /// `POST /auth/login`: any e-mail with a password of 10+ characters.
  /// Unknown e-mails create an empty account; the local part decides the
  /// role (`uzman...` expert, `moderator...` moderator). Frozen accounts
  /// answer 403 `account_frozen`, banned ones `account_banned`; e-mails
  /// starting with `yasakli` behave as banned.
  Map<String, Object?> login(String email, String password) {
    if (password.length < 10 || !email.contains('@')) {
      throw const ProblemException(status: 401, code: 'invalid_credentials');
    }
    final local = email.trim().toLowerCase().split('@').first;
    if (local.startsWith('yasakli')) {
      throw const ProblemException(status: 403, code: 'account_banned');
    }
    var user = userByEmail(email);
    if (user != null && user.status == UserStatus.deleted) {
      throw const ProblemException(status: 401, code: 'invalid_credentials');
    }
    user ??= _createAccount(email, roleFromEmail: true);
    switch (user.status) {
      case UserStatus.frozen:
        throw const ProblemException(status: 403, code: 'account_frozen');
      case UserStatus.banned:
        throw const ProblemException(status: 403, code: 'account_banned');
      case UserStatus.active || UserStatus.deleted || UserStatus.unknown:
        break;
    }
    return _authResponse(user);
  }

  /// `POST /auth/reactivate`.
  Map<String, Object?> reactivate(String email, String password) {
    final user = userByEmail(email);
    if (user == null || password.length < 10) {
      throw const ProblemException(status: 401, code: 'invalid_credentials');
    }
    if (user.status == UserStatus.banned) {
      throw const ProblemException(status: 403, code: 'account_banned');
    }
    user.status = UserStatus.active;
    return _authResponse(user);
  }

  /// `POST /auth/register`.
  Map<String, Object?> register(RegisterRequest request) {
    final body = request.toJson();
    final email = body['email']! as String;
    final username = body['username']! as String;
    if (!RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$').hasMatch(email)) {
      throw const ProblemException(status: 422, code: 'invalid_email');
    }
    final issues = <String>[
      if (request.password.length < AuthLimits.passwordMin) 'too_short',
      if (request.password.length > AuthLimits.passwordMax) 'too_long',
      if (commonPasswords.contains(request.password.toLowerCase()))
        'too_common',
    ];
    if (issues.isNotEmpty) {
      throw ProblemException(
        status: 422,
        code: 'weak_password',
        weakPasswordIssues: issues,
      );
    }
    if (username.length < AuthLimits.usernameMin ||
        username.length > AuthLimits.usernameMax ||
        !AuthLimits.usernamePattern.hasMatch(username)) {
      throw const ProblemException(
        status: 422,
        code: 'request_validation_failed',
        errors: [
          FieldError(loc: ['body', 'username'], message: 'invalid username'),
        ],
      );
    }
    if (userByEmail(email) != null) {
      throw const ProblemException(status: 409, code: 'email_taken');
    }
    if (userByUsername(username) != null) {
      throw const ProblemException(status: 409, code: 'username_taken');
    }
    final user = _createAccount(
      email,
      username: username,
      displayName: body['display_name'] as String?,
      roleFromEmail: false,
    );
    return _authResponse(user);
  }

  FakeUser _createAccount(
    String email, {
    required bool roleFromEmail,
    String? username,
    String? displayName,
  }) {
    final local = email.trim().toLowerCase().split('@').first;
    final role = !roleFromEmail
        ? UserRole.user
        : local.startsWith('uzman')
        ? UserRole.expert
        : local.startsWith('moderator')
        ? UserRole.moderator
        : UserRole.user;
    var base = username ?? local.replaceAll(RegExp('[^a-z0-9_.]'), '.');
    if (base.length < 3) {
      base = '${base}doga';
    }
    if (base.length > 26) {
      base = base.substring(0, 26);
    }
    var candidate = base;
    var n = 1;
    while (userByUsername(candidate) != null) {
      candidate = '$base${n++}';
    }
    final id = nextId();
    final user = FakeUser(
      id: id,
      email: email.trim(),
      username: candidate,
      displayName: displayName,
      createdAt: now,
      role: role,
      // A demo expert opened at sign-in reviews every category, so any
      // observation (an animal photo too) reaches an expert queue; the seeded
      // uzman@example.com stays a botanist.
      specialties: role == UserRole.expert
          ? [for (final category in categories) category.code]
          : const [],
    );
    users[id] = user;
    return user;
  }

  Map<String, Object?> _authResponse(FakeUser user) {
    lastSignedInUserId = user.id;
    return {'user': user.toMe().toJson(), 'tokens': _issue(user.id, null)};
  }

  Map<String, Object?> _issue(String userId, String? family) {
    _tokenCounter++;
    final access = 'fake-access-$_tokenCounter-${_random.nextInt(1 << 30)}';
    final refresh = 'fake-refresh-$_tokenCounter-${_random.nextInt(1 << 30)}';
    final fam = family ?? 'family-$_tokenCounter';
    _access[access] = _AccessSession(
      userId,
      fam,
      clock.monotonic() + accessTokenLifetime,
    );
    _refresh[refresh] = _RefreshSession(userId, fam);
    return TokenPair(
      accessToken: access,
      expiresIn: accessTokenLifetime.inSeconds,
      refreshToken: refresh,
      refreshExpiresIn: const Duration(days: 30).inSeconds,
    ).toJson();
  }

  /// `POST /auth/refresh`: strict rotation with reuse detection.
  Map<String, Object?> refresh(String refreshToken) {
    final session = _refresh[refreshToken];
    if (session == null || session.revoked) {
      throw const ProblemException(status: 401, code: 'invalid_refresh_token');
    }
    if (session.used) {
      _revokeFamily(session.family);
      throw const ProblemException(status: 401, code: 'refresh_token_reused');
    }
    final user = users[session.userId];
    if (user == null || !user.isActive) {
      _revokeFamily(session.family);
      throw const ProblemException(status: 401, code: 'invalid_refresh_token');
    }
    session.used = true;
    return {'tokens': _issue(session.userId, session.family)};
  }

  /// The active user behind [accessToken]; 401 `invalid_token` for unknown
  /// or expired tokens and `token_revoked` for revoked sessions or inactive
  /// accounts.
  FakeUser userForToken(String accessToken) {
    final session = _access[accessToken];
    if (session == null) {
      throw const ProblemException(status: 401, code: 'invalid_token');
    }
    if (session.revoked) {
      throw const ProblemException(status: 401, code: 'token_revoked');
    }
    if (clock.monotonic() >= session.expiresAt) {
      throw const ProblemException(status: 401, code: 'invalid_token');
    }
    final user = users[session.userId];
    if (user == null || !user.isActive) {
      throw const ProblemException(status: 401, code: 'token_revoked');
    }
    return user;
  }

  /// `POST /auth/logout`.
  void logout(String accessToken, String refreshToken) {
    final user = userForToken(accessToken);
    final session = _refresh[refreshToken];
    if (session != null && session.userId == user.id) {
      _revokeFamily(session.family);
    }
    _access[accessToken]?.revoked = true;
  }

  /// `POST /auth/logout-all`, also used after freeze, delete and password
  /// change: ends every session of [userId].
  void endAllSessions(String userId) {
    for (final s in _access.values) {
      if (s.userId == userId) {
        s.revoked = true;
      }
    }
    for (final s in _refresh.values) {
      if (s.userId == userId) {
        s.revoked = true;
      }
    }
  }

  /// Issues a new token pair for [userId] (password change).
  Map<String, Object?> issueTokens(String userId) => _issue(userId, null);

  void _revokeFamily(String family) {
    for (final s in _access.values) {
      if (s.family == family) {
        s.revoked = true;
      }
    }
    for (final s in _refresh.values) {
      if (s.family == family) {
        s.revoked = true;
      }
    }
  }

  // ---------------------------------------------------------------- species

  /// The species with [id] or 404 `species_not_found`.
  FakeSpecies requireSpecies(String id) {
    final found = species[id];
    if (found == null) {
      throw const ProblemException(status: 404, code: 'species_not_found');
    }
    return found;
  }

  /// Folds case and Turkish letters like the server's search.
  static String fold(String text) {
    const map = {
      'ç': 'c',
      'Ç': 'c',
      'ğ': 'g',
      'Ğ': 'g',
      'ı': 'i',
      'I': 'i',
      'İ': 'i',
      'ö': 'o',
      'Ö': 'o',
      'ş': 's',
      'Ş': 's',
      'ü': 'u',
      'Ü': 'u',
      'â': 'a',
      'î': 'i',
      'û': 'u',
    };
    final buffer = StringBuffer();
    for (final rune in text.runes) {
      final ch = String.fromCharCode(rune);
      buffer.write(map[ch] ?? ch.toLowerCase());
    }
    return buffer.toString();
  }

  /// Filters and orders species like `GET /species`.
  List<FakeSpecies> searchSpecies(SpeciesQuery query) {
    bool keep(FakeSpecies s) {
      final m = s.summary;
      return (query.category == null || m.categoryCode == query.category) &&
          (query.endemic == null || m.isEndemic == query.endemic) &&
          (query.protected == null || m.isProtected == query.protected) &&
          (query.sensitive == null || m.isLocationSensitive == query.sensitive);
    }

    final all = species.values.where(keep).toList();
    final q = query.q?.trim();
    if (q == null || q.isEmpty) {
      all.sort(
        (a, b) => a.summary.scientificName.compareTo(b.summary.scientificName),
      );
      return all;
    }
    final folded = fold(q);
    if (folded.replaceAll(RegExp('[^a-z0-9]'), '').length < 2) {
      throw const ProblemException(status: 422, code: 'invalid_search_query');
    }
    int rank(FakeSpecies s) {
      final names = [
        s.summary.scientificName,
        s.summary.commonNameTr ?? '',
        s.summary.commonNameEn ?? '',
      ].map(fold).toList();
      if (names.any((n) => n == folded)) {
        return 0;
      }
      if (names.any((n) => n.split(' ').any((w) => w.startsWith(folded)))) {
        return 1;
      }
      if (names.any((n) => n.contains(folded))) {
        return 2;
      }
      return 9;
    }

    final ranked = all.where((s) => rank(s) < 9).toList()
      ..sort((a, b) {
        final r = rank(a).compareTo(rank(b));
        return r != 0
            ? r
            : a.summary.scientificName.compareTo(b.summary.scientificName);
      });
    return ranked;
  }

  // ---------------------------------------------------------------- observations

  /// Runs the clock-driven lifecycle of submitted observations: `pending`,
  /// at +3 s `processing`, at +8 s `verified` (suggested species given, not
  /// sensitive, public) or `expert_review`.
  void tick() {
    final t = now;
    for (final o in observations.values) {
      if (!o.followsLifecycle || o.deleted) {
        continue;
      }
      final age = t.difference(o.createdAt);
      if (o.status == ObservationStatus.pending &&
          age >= const Duration(seconds: 3)) {
        _setStatus(o, ObservationStatus.processing);
      }
      if (o.status == ObservationStatus.processing &&
          age >= const Duration(seconds: 8)) {
        final sp = o.suggestedSpeciesId == null
            ? null
            : species[o.suggestedSpeciesId];
        if (sp != null &&
            !sp.isSensitive &&
            o.visibility == ContentVisibility.public) {
          o
            ..speciesId = sp.id
            ..verifiedAt = o.createdAt.add(const Duration(seconds: 8))
            ..verificationMethod = VerificationMethod.automatic
            ..confidenceScore = 0.9;
          _setStatus(o, ObservationStatus.verified);
        } else {
          _setStatus(o, ObservationStatus.expertReview);
        }
      }
    }
  }

  /// Changes the status of [o] and informs [statusListeners].
  void setObservationStatus(FakeObservation o, ObservationStatus status) =>
      _setStatus(o, status);

  void _setStatus(FakeObservation o, ObservationStatus status) {
    final previous = o.status;
    if (previous == status) {
      return;
    }
    o.status = status;
    for (final listener in List.of(statusListeners)) {
      listener(o, previous);
    }
  }

  /// Whether [viewerId] may see [o] (owner: always; others: verified and
  /// public).
  bool canView(FakeObservation o, String? viewerId) =>
      !o.deleted &&
      (o.ownerId == viewerId ||
          (o.status == ObservationStatus.verified &&
              o.visibility == ContentVisibility.public &&
              (users[o.ownerId]?.isActive ?? false)));

  /// The observation [id] as [viewerId] may see it, else 404
  /// `observation_not_found`.
  FakeObservation requireVisibleObservation(String id, String? viewerId) {
    final o = observations[id];
    if (o == null || !canView(o, viewerId)) {
      throw const ProblemException(status: 404, code: 'observation_not_found');
    }
    return o;
  }

  /// The applied public location of [o] (server rule of API_NOTES.md 9.4):
  /// sensitive or unknown species at least generalized at resolution 6,
  /// other generalized locations at resolution 7.
  ObservationLocationOut locationOf(FakeObservation o) {
    final sp = o.speciesId != null
        ? species[o.speciesId]
        : (o.suggestedSpeciesId != null ? species[o.suggestedSpeciesId] : null);
    final sensitive = o.speciesId == null || (sp?.isSensitive ?? true);
    var applied = o.requestedLocationVisibility;
    if (sensitive && applied == LocationVisibility.exact) {
      applied = LocationVisibility.generalized;
    }
    switch (applied) {
      case LocationVisibility.hidden:
        return const ObservationLocationOut.hidden();
      case LocationVisibility.exact:
        final cell = fakeCellFor(o.rawLatitude, o.rawLongitude, 9);
        return ObservationLocationOut(
          visibility: LocationVisibility.exact,
          latitude: o.rawLatitude,
          longitude: o.rawLongitude,
          publicAltitudeM: o.rawAltitudeM,
          cell: cell.cell,
        );
      case LocationVisibility.generalized || LocationVisibility.unknown:
        final cell = fakeCellFor(
          o.rawLatitude,
          o.rawLongitude,
          sensitive ? 6 : 7,
        );
        return ObservationLocationOut(
          visibility: LocationVisibility.generalized,
          latitude: cell.centerLatitude,
          longitude: cell.centerLongitude,
          publicAltitudeM: null,
          cell: cell.cell,
        );
    }
  }

  /// The `ObservationOut` document of [o] for [viewerId].
  Map<String, Object?> observationJson(FakeObservation o, String? viewerId) {
    final owner = users[o.ownerId];
    final isOwner = viewerId == o.ownerId;
    final showUser =
        owner != null &&
        owner.isActive &&
        (isOwner || owner.profileVisibility == ContentVisibility.public);
    final sp = o.speciesId == null ? null : species[o.speciesId];
    final suggested = o.suggestedSpeciesId == null
        ? null
        : species[o.suggestedSpeciesId];
    final processed = o.status != ObservationStatus.pending;
    return ObservationOut(
      id: o.id,
      user: showUser ? owner.toPublic() : null,
      status: o.status,
      categoryCode: o.categoryCode,
      species: sp?.toBrief(),
      suggestedSpecies: suggested?.toBrief(),
      confidenceScore: o.confidenceScore,
      rejectionReason: o.rejectionReason,
      verificationMethod: o.verificationMethod,
      verifiedAt: o.verifiedAt,
      observedAt: o.observedAt,
      createdAt: o.createdAt,
      visibility: o.visibility,
      note: o.note,
      media: ObservationMediaOut(
        thumbUrl: processed ? o.imageUrl : null,
        displayUrl: processed ? o.imageUrl : null,
      ),
      location: locationOf(o),
      requestedLocationVisibility: isOwner
          ? o.requestedLocationVisibility
          : null,
    ).toJson();
  }

  /// The `ObservationCardOut` document of a public verified observation.
  Map<String, Object?> observationCardJson(FakeObservation o) {
    final owner = users[o.ownerId];
    final showUser =
        owner != null &&
        owner.isActive &&
        owner.profileVisibility == ContentVisibility.public;
    return ObservationCardOut(
      id: o.id,
      species: species[o.speciesId ?? o.suggestedSpeciesId]!.toBrief(),
      observedAt: o.observedAt,
      verifiedAt: o.verifiedAt,
      media: ObservationMediaOut(thumbUrl: o.imageUrl, displayUrl: o.imageUrl),
      observer: showUser ? owner.toPublic() : null,
      location: locationOf(o),
    ).toJson();
  }

  /// `POST /observations` for [user] (idempotent per `media_id`).
  FakeObservation submitObservation(FakeUser user, ObservationCreate body) {
    final existingId = _observationByMedia[body.mediaId];
    final existing = existingId == null ? null : observations[existingId];
    if (existing != null && existing.ownerId == user.id) {
      if (existing.deleted) {
        throw const ProblemException(status: 409, code: 'media_already_used');
      }
      return existing;
    }
    final m = media[body.mediaId];
    if (m == null ||
        m.ownerId != user.id ||
        m.purpose != UploadPurpose.observation) {
      throw const ProblemException(status: 404, code: 'media_not_found');
    }
    if (m.used) {
      throw const ProblemException(status: 409, code: 'media_already_used');
    }
    if (!m.uploaded) {
      throw const ProblemException(status: 422, code: 'upload_missing');
    }
    if (body.observedAt.isAfter(now.add(const Duration(minutes: 5))) ||
        body.observedAt.isBefore(DateTime.utc(1900))) {
      throw const ProblemException(status: 422, code: 'invalid_observed_at');
    }
    final categoryCodes = categories.map((c) => c.code).toSet();
    if (body.categoryCode != null &&
        !categoryCodes.contains(body.categoryCode)) {
      throw const ProblemException(status: 422, code: 'unknown_category');
    }
    FakeSpecies? sp;
    if (body.suggestedSpeciesId != null) {
      sp = species[body.suggestedSpeciesId];
      if (sp == null) {
        throw const ProblemException(status: 422, code: 'unknown_species');
      }
      if (body.categoryCode != null &&
          sp.summary.categoryCode != body.categoryCode) {
        throw const ProblemException(
          status: 422,
          code: 'species_category_mismatch',
        );
      }
    }
    m.used = true;
    final id = nextId();
    final created = FakeObservation(
      id: id,
      ownerId: user.id,
      createdAt: now,
      observedAt: body.observedAt.toUtc(),
      rawLatitude: body.latitude,
      rawLongitude: body.longitude,
      rawAltitudeM: body.altitudeM,
      status: ObservationStatus.pending,
      visibility: body.visibility,
      requestedLocationVisibility: body.locationVisibility,
      imageUrl:
          m.displayUrl ??
          fixtureImageUrl(
            sp == null || _speciesKey(sp.id) == null
                ? 'post_3'
                : 'species_${_speciesKey(sp.id)}',
          ),
      categoryCode: body.categoryCode ?? sp?.summary.categoryCode,
      suggestedSpeciesId: sp?.id,
      note: body.toJson()['note'] as String?,
      followsLifecycle: true,
    );
    observations[id] = created;
    _observationByMedia[body.mediaId] = id;
    return created;
  }

  final Map<String, String> _observationByMedia = {};

  String? _speciesKey(String speciesId) {
    for (final entry in speciesIdsByKey.entries) {
      if (entry.value == speciesId) {
        return entry.key;
      }
    }
    return null;
  }

  /// Verified public observations of [speciesId], newest first.
  List<FakeObservation> publicObservationsOfSpecies(String speciesId) =>
      observations.values
          .where(
            (o) =>
                o.speciesId == speciesId &&
                canView(o, null) &&
                o.status == ObservationStatus.verified,
          )
          .toList()
        ..sort((a, b) => b.createdAt.compareTo(a.createdAt));

  /// Observations of [userId], newest first (owner view).
  List<FakeObservation> observationsOf(String userId) =>
      observations.values
          .where((o) => o.ownerId == userId && !o.deleted)
          .toList()
        ..sort((a, b) => b.createdAt.compareTo(a.createdAt));

  // ---------------------------------------------------------------- media

  /// Allowed upload content types.
  static const Set<String> uploadContentTypes = {
    'image/jpeg',
    'image/png',
    'image/webp',
    'image/heic',
  };

  /// Largest accepted upload.
  static const int maxUploadBytes = 15728640;

  /// `POST /media/uploads`.
  FakeMedia createUpload(
    FakeUser user,
    UploadPurpose purpose,
    String contentType,
    int byteSize,
  ) {
    if (!uploadContentTypes.contains(contentType)) {
      throw const ProblemException(
        status: 422,
        code: 'unsupported_content_type',
      );
    }
    if (byteSize > maxUploadBytes || byteSize < 1) {
      throw const ProblemException(
        status: 422,
        code: 'upload_too_large',
        maxBytes: maxUploadBytes,
      );
    }
    final id = nextId();
    final record = FakeMedia(
      id: id,
      ownerId: user.id,
      purpose: purpose,
      contentType: contentType,
      byteSize: byteSize,
      expiresAt: now.add(const Duration(minutes: 5)),
    );
    media[id] = record;
    return record;
  }

  /// Marks the file of [mediaId] as stored (the fake presigned POST).
  /// [displayUrl] is the published image (a fixture image in fake mode).
  void completeUpload(String mediaId, {String? displayUrl}) {
    final record = media[mediaId];
    if (record == null) {
      throw const StorageUploadException(403);
    }
    if (now.isAfter(record.expiresAt)) {
      throw const StorageUploadException(403);
    }
    record
      ..uploaded = true
      ..displayUrl = displayUrl ?? record.displayUrl;
  }

  /// Consumes an uploaded media of [user] for [purpose] (posts, messages,
  /// avatar) and returns its published URL. Errors: 404 `media_not_found`,
  /// 409 `media_already_used`, 422 `upload_missing`.
  String consumeMedia(FakeUser user, String mediaId, UploadPurpose purpose) {
    final record = media[mediaId];
    if (record == null ||
        record.ownerId != user.id ||
        record.purpose != purpose) {
      throw const ProblemException(status: 404, code: 'media_not_found');
    }
    if (record.used) {
      throw const ProblemException(status: 409, code: 'media_already_used');
    }
    if (!record.uploaded) {
      throw const ProblemException(status: 422, code: 'upload_missing');
    }
    record.used = true;
    return record.displayUrl ?? fixtureImageUrl('post_1');
  }
}

final class _AccessSession {
  _AccessSession(this.userId, this.family, this.expiresAt);

  final String userId;
  final String family;
  final Duration expiresAt;
  bool revoked = false;
}

final class _RefreshSession {
  _RefreshSession(this.userId, this.family);

  final String userId;
  final String family;
  bool used = false;
  bool revoked = false;
}
