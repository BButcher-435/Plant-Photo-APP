/// The seam between the API client (and fake repositories) and the session.
library;

/// Provides valid access tokens. Implemented by `SessionController`.
abstract interface class AccessTokenGate {
  /// Runs [call] with a valid access token.
  ///
  /// Refreshes first when the token expires within 60 s. When [call] throws
  /// a 401 `ProblemException` that a refresh may cure, refreshes once
  /// (single flight) and runs [call] again; a second 401 signs the user out
  /// and throws `SessionExpiredException`.
  Future<T> authorized<T>(Future<T> Function(String accessToken) call);
}
