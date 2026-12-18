import 'dart:io';

import 'package:cached_network_image/cached_network_image.dart';
import 'package:circuif/design_system/tokens.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// URL scheme of bundled fixture images used by fake mode:
/// `asset://assets/fixtures/images/<name>.jpg`.
const String kAssetUrlScheme = 'asset://';

/// URL scheme of photos kept on the device by fake mode on a phone
/// (`file:///.../circuif_fake_storage/<media_id>.jpg`).
const String kFileUrlScheme = 'file://';

/// Whether [url] is a presigned storage URL (cached in memory only).
bool isPresignedUrl(String url) => url.contains('X-Amz-Signature');

/// Image from an API URL (DESIGN_SYSTEM.md 7.14, SCREENS.md 0.4).
///
/// - `null` URL: placeholder "Fotoğraf hazırlanıyor".
/// - `asset://<path>`: loaded from the app bundle (fake mode fixtures).
/// - `file://<path>`: a photo kept on the device by fake mode on a phone.
/// - presigned `http(s)` URL: memory cache only.
/// - other `http(s)` URL: disk cache through `cached_network_image`.
///
/// Never sends an `Authorization` header. [onError] lets the owning screen
/// refetch its resource once to get fresh presigned URLs; it runs after the
/// frame (the error builders run during build, where `setState` or a
/// provider invalidation is not allowed).
class RemoteImage extends StatelessWidget {
  /// Creates a remote image.
  const RemoteImage({
    super.key,
    required this.url,
    this.width,
    this.height,
    this.fit = BoxFit.cover,
    this.borderRadius,
    this.semanticLabel,
    this.categoryCode,
    this.onError,
  });

  final String? url;
  final double? width;
  final double? height;
  final BoxFit fit;
  final BorderRadius? borderRadius;
  final String? semanticLabel;

  /// Category code for the placeholder gradient (DESIGN_SYSTEM.md 2.9).
  final String? categoryCode;

  /// Called after the frame in which loading failed (possibly again after
  /// later rebuilds; callers keep a one-shot guard).
  final VoidCallback? onError;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final source = url;
    Widget image;
    if (source == null || source.isEmpty) {
      image = _Placeholder(
        text: l10n.commonPhotoProcessing,
        categoryCode: categoryCode,
        width: width,
        height: height,
      );
    } else {
      Widget failed(BuildContext context, Object error, StackTrace? stack) {
        final callback = onError;
        if (callback != null) {
          WidgetsBinding.instance.addPostFrameCallback((_) => callback());
        }
        return _Placeholder(
          text: l10n.commonPhotoUnavailable,
          categoryCode: categoryCode,
          width: width,
          height: height,
        );
      }

      if (source.startsWith(kAssetUrlScheme)) {
        image = Image.asset(
          source.substring(kAssetUrlScheme.length),
          width: width,
          height: height,
          fit: fit,
          semanticLabel: semanticLabel,
          errorBuilder: failed,
        );
      } else if (source.startsWith(kFileUrlScheme)) {
        image = Image.file(
          File(Uri.parse(source).toFilePath()),
          width: width,
          height: height,
          fit: fit,
          semanticLabel: semanticLabel,
          errorBuilder: failed,
        );
      } else if (isPresignedUrl(source)) {
        image = Image.network(
          source,
          width: width,
          height: height,
          fit: fit,
          semanticLabel: semanticLabel,
          errorBuilder: failed,
        );
      } else {
        image = CachedNetworkImage(
          imageUrl: source,
          width: width,
          height: height,
          fit: fit,
          placeholder: (context, _) => _Placeholder(
            categoryCode: categoryCode,
            width: width,
            height: height,
          ),
          errorWidget: (context, _, error) => failed(context, error, null),
        );
        if (semanticLabel != null) {
          image = Semantics(label: semanticLabel, image: true, child: image);
        }
      }
    }
    if (borderRadius != null) {
      image = ClipRRect(borderRadius: borderRadius!, child: image);
    }
    return image;
  }
}

class _Placeholder extends StatelessWidget {
  const _Placeholder({
    this.text,
    required this.categoryCode,
    required this.width,
    required this.height,
  });

  final String? text;
  final String? categoryCode;
  final double? width;
  final double? height;

  @override
  Widget build(BuildContext context) {
    final gradient = CircuifColors.categoryPlaceholder(categoryCode);
    final small = (width ?? 200) < 96 || (height ?? 200) < 96;
    return SizedBox(
      width: width,
      height: height,
      child: DecoratedBox(
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: gradient,
          ),
        ),
        child: Center(
          child: small || text == null
              ? Icon(
                  CircuifColors.categoryIcon(categoryCode),
                  color: CircuifPalette.white,
                )
              : Padding(
                  padding: const EdgeInsets.all(CircuifSpacing.sm),
                  child: Text(
                    text!,
                    textAlign: TextAlign.center,
                    style: Theme.of(context).textTheme.labelMedium
                        ?.copyWith(color: CircuifPalette.white),
                  ),
                ),
        ),
      ),
    );
  }
}
