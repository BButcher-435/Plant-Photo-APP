import 'package:circuif/app/env.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  EnvProblem? check(String url, {bool fake = false, bool release = false}) =>
      Env.validateValues(useFakeApi: fake, baseUrl: url, releaseBuild: release);

  test('defaults are valid in debug', () {
    expect(Env.useFakeApi, isFalse);
    expect(Env.apiBaseUrl, 'http://10.0.2.2:8000');
    expect(Env.apiRoot, 'http://10.0.2.2:8000/api/v1');
    expect(check(Env.apiBaseUrl), isNull);
  });

  test('fake mode needs no base URL', () {
    expect(check('', fake: true), isNull);
  });

  test('base URL rules', () {
    expect(check(''), EnvProblem.missingBaseUrl);
    expect(check('10.0.2.2:8000'), EnvProblem.malformedBaseUrl);
    expect(check('http://host:8000/'), EnvProblem.malformedBaseUrl);
    expect(check('http://host:8000/api/v1'), EnvProblem.malformedBaseUrl);
    expect(check('ftp://host'), EnvProblem.malformedBaseUrl);
    expect(check(' http://host'), EnvProblem.malformedBaseUrl);
    expect(check('https://api.example.org'), isNull);
    expect(
      check('http://localhost:8000', release: true),
      EnvProblem.insecureBaseUrl,
    );
    expect(check('https://api.example.org', release: true), isNull);
  });

  test('device camera and gallery: real outside fake mode and on phones', () {
    expect(
      Env.deviceMediaFor(useFakeApi: false, mobilePlatform: false),
      isTrue,
    );
    expect(Env.deviceMediaFor(useFakeApi: false, mobilePlatform: true), isTrue);
    expect(Env.deviceMediaFor(useFakeApi: true, mobilePlatform: true), isTrue);
    expect(
      Env.deviceMediaFor(useFakeApi: true, mobilePlatform: false),
      isFalse,
    );
  });
}
