import 'package:circuif/design_system/components/remote_image.dart';
import 'package:circuif/design_system/tokens.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Upper-cases one Turkish character correctly (`i` -> `İ`, `ı` -> `I`).
String turkishUpperChar(String char) {
  if (char == 'i') {
    return 'İ';
  }
  if (char == 'ı') {
    return 'I';
  }
  return char.toUpperCase();
}

/// Up to two initials of [name] with Turkish casing (DESIGN_SYSTEM.md 3.2).
///
/// Words are split on whitespace; a leading `@` is ignored. Returns an empty
/// string when [name] has no letters.
String turkishInitials(String name) {
  final words = name
      .trim()
      .split(RegExp(r'\s+'))
      .map((w) => w.startsWith('@') ? w.substring(1) : w)
      .where((w) => w.isNotEmpty)
      .toList();
  if (words.isEmpty) {
    return '';
  }
  final first = String.fromCharCode(words.first.runes.first);
  if (words.length == 1) {
    return turkishUpperChar(first);
  }
  final last = String.fromCharCode(words.last.runes.first);
  return '${turkishUpperChar(first)}${turkishUpperChar(last)}';
}

/// Round avatar: the photo at [imageUrl], else initials of [name] on a moss
/// circle, else a person icon (`name == null`: anonymous user).
class UserAvatar extends StatelessWidget {
  /// Creates an avatar of [size] logical pixels.
  const UserAvatar({
    super.key,
    required this.name,
    this.imageUrl,
    this.size = 40,
  });

  /// Display name or `@username`; `null` for an unavailable user.
  final String? name;

  /// Avatar URL (`asset://`, `http(s)://`) or `null`.
  final String? imageUrl;

  /// Diameter.
  final double size;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final colors = CircuifColors.of(context);
    final scheme = Theme.of(context).colorScheme;
    final label = l10n.commonAvatarSemantics(name ?? l10n.commonAnonymousUser);
    final initials = name == null ? '' : turkishInitials(name!);
    Widget content;
    if (imageUrl != null) {
      content = RemoteImage(url: imageUrl, width: size, height: size);
    } else if (initials.isNotEmpty) {
      content = Center(
        child: Text(
          initials,
          style: TextStyle(
            color: CircuifPalette.white,
            fontWeight: FontWeight.w600,
            fontSize: size * 0.38,
          ),
        ),
      );
    } else {
      content = Icon(
        Icons.person_rounded,
        size: size * 0.6,
        color: scheme.onSurfaceVariant,
      );
    }
    return Semantics(
      label: label,
      image: true,
      child: ExcludeSemantics(
        child: SizedBox.square(
          dimension: size,
          child: ClipOval(
            child: ColoredBox(
              color: name == null
                  ? scheme.surfaceContainerHighest
                  : colors.moss,
              child: content,
            ),
          ),
        ),
      ),
    );
  }
}
