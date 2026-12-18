/// The app-wide session state that drives routing.
library;

import 'package:circuif/core/models/user.dart';

/// Why the user was signed out, used to show a message on the login screen.
enum SignOutReason {
  /// No session yet, or the user signed out themselves.
  none,

  /// The session ended (refresh failed, account gone). ARB `coreSessionEnded`.
  sessionEnded,

  /// The refresh token was reused: every session of that login was ended.
  /// ARB `coreSessionEndedSecurity`.
  sessionEndedSecurity,

  /// The account was frozen or deleted from this device.
  accountClosed,
}

/// The session as the router sees it.
sealed class SessionState {
  const SessionState();
}

/// The stored session is being restored (cold start). The router shows the
/// splash screen.
final class SessionUnknown extends SessionState {
  /// Creates a [SessionUnknown]. [restoreError] is set when restoring failed
  /// for a reason that keeps the stored session (offline, server error); the
  /// splash screen then offers a retry that calls
  /// `SessionController.restore()`.
  const SessionUnknown({this.restoreError});

  /// The error of the last restore attempt, if any.
  final Object? restoreError;
}

/// Nobody is signed in.
final class SessionSignedOut extends SessionState {
  /// Creates a [SessionSignedOut].
  const SessionSignedOut({this.reason = SignOutReason.none});

  /// Why the session ended.
  final SignOutReason reason;
}

/// A user is signed in.
final class SessionSignedIn extends SessionState {
  /// Creates a [SessionSignedIn].
  const SessionSignedIn(this.user);

  /// The signed-in account (memory only).
  final UserMe user;
}
