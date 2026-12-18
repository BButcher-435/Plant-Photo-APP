/// Small, strict helpers for reading decoded JSON in hand-written DTOs.
///
/// Every helper throws [FormatException] when a required value is missing or
/// has the wrong type, so a malformed response surfaces as one parse error
/// instead of a null deref somewhere in the UI.
library;

/// Casts a decoded JSON value to an object map.
Map<String, Object?> asJsonMap(Object? value, [String what = 'object']) {
  if (value is Map<String, Object?>) {
    return value;
  }
  if (value is Map) {
    return value.cast<String, Object?>();
  }
  throw FormatException('Expected a JSON object for $what');
}

/// Casts a decoded JSON value to a list.
List<Object?> asJsonList(Object? value, [String what = 'array']) {
  if (value is List) {
    return value.cast<Object?>();
  }
  throw FormatException('Expected a JSON array for $what');
}

/// Typed accessors on a decoded JSON object.
extension JsonRead on Map<String, Object?> {
  /// A required string field.
  String str(String key) {
    final value = this[key];
    if (value is String) {
      return value;
    }
    throw FormatException('Field "$key" must be a string');
  }

  /// An optional (nullable or missing) string field.
  String? strOrNull(String key) {
    final value = this[key];
    if (value == null || value is String) {
      return value as String?;
    }
    throw FormatException('Field "$key" must be a string or null');
  }

  /// A required integer field (JSON numbers like `3.0` are accepted).
  int integer(String key) {
    final value = this[key];
    if (value is num) {
      return value.toInt();
    }
    throw FormatException('Field "$key" must be a number');
  }

  /// An optional integer field.
  int? integerOrNull(String key) {
    final value = this[key];
    if (value == null) {
      return null;
    }
    if (value is num) {
      return value.toInt();
    }
    throw FormatException('Field "$key" must be a number or null');
  }

  /// A required floating point field (JSON integers like `39` are accepted).
  double dbl(String key) {
    final value = this[key];
    if (value is num) {
      return value.toDouble();
    }
    throw FormatException('Field "$key" must be a number');
  }

  /// An optional floating point field.
  double? dblOrNull(String key) {
    final value = this[key];
    if (value == null) {
      return null;
    }
    if (value is num) {
      return value.toDouble();
    }
    throw FormatException('Field "$key" must be a number or null');
  }

  /// A required boolean field.
  bool boolean(String key) {
    final value = this[key];
    if (value is bool) {
      return value;
    }
    throw FormatException('Field "$key" must be a boolean');
  }

  /// An optional boolean field.
  bool? booleanOrNull(String key) {
    final value = this[key];
    if (value == null || value is bool) {
      return value as bool?;
    }
    throw FormatException('Field "$key" must be a boolean or null');
  }

  /// A required ISO 8601 timestamp, returned in UTC.
  DateTime time(String key) => DateTime.parse(str(key)).toUtc();

  /// An optional ISO 8601 timestamp, returned in UTC.
  DateTime? timeOrNull(String key) {
    final value = strOrNull(key);
    return value == null ? null : DateTime.parse(value).toUtc();
  }

  /// A required nested object.
  Map<String, Object?> obj(String key) => asJsonMap(this[key], key);

  /// An optional nested object.
  Map<String, Object?>? objOrNull(String key) {
    final value = this[key];
    return value == null ? null : asJsonMap(value, key);
  }

  /// A required list of nested objects, each parsed with [parse].
  List<T> list<T>(String key, T Function(Map<String, Object?> json) parse) =>
      asJsonList(
        this[key],
        key,
      ).map((item) => parse(asJsonMap(item, key))).toList(growable: false);

  /// A required list of strings.
  List<String> strings(String key) => asJsonList(this[key], key)
      .map((item) {
        if (item is String) {
          return item;
        }
        throw FormatException('Field "$key" must hold strings');
      })
      .toList(growable: false);

  /// An optional list of integers.
  List<int>? integersOrNull(String key) {
    final value = this[key];
    if (value == null) {
      return null;
    }
    return asJsonList(value, key)
        .map((item) {
          if (item is num) {
            return item.toInt();
          }
          throw FormatException('Field "$key" must hold numbers');
        })
        .toList(growable: false);
  }
}

/// Formats a time for a request body: UTC with a `Z` suffix.
String utcIso(DateTime time) => time.toUtc().toIso8601String();

/// Looks up an enum member by its wire value, falling back to [unknown].
T enumByWire<T extends Enum>(
  List<T> values,
  String? wire,
  String Function(T value) wireOf,
  T unknown,
) {
  if (wire == null) {
    return unknown;
  }
  for (final value in values) {
    if (wireOf(value) == wire) {
      return value;
    }
  }
  return unknown;
}
