import 'package:circuif/design_system/design_system.dart';
import 'package:material_ui/material_ui.dart';

/// Arguments of [PhotoViewerScreen], passed as route `extra`.
final class PhotoViewerArgs {
  /// Creates the arguments.
  const PhotoViewerArgs({required this.urls, this.initialIndex = 0});

  /// Photo URLs (`display_url` values) in order.
  final List<String?> urls;

  /// Index shown first.
  final int initialIndex;
}

/// S21 full-screen photo viewer with paging and pinch zoom.
class PhotoViewerScreen extends StatelessWidget {
  /// Creates the viewer.
  const PhotoViewerScreen({super.key, required this.args});

  final PhotoViewerArgs args;

  @override
  Widget build(BuildContext context) {
    final count = args.urls.length;
    final start = count == 0 ? 0 : args.initialIndex.clamp(0, count - 1);
    return Scaffold(
      backgroundColor: CircuifPalette.black,
      appBar: AppBar(
        backgroundColor: CircuifPalette.black,
        foregroundColor: CircuifPalette.white,
      ),
      body: PageView.builder(
        key: const ValueKey('photo.pager'),
        controller: PageController(initialPage: start),
        itemCount: count,
        itemBuilder: (context, index) => InteractiveViewer(
          maxScale: 4,
          child: Center(
            child: RemoteImage(url: args.urls[index], fit: BoxFit.contain),
          ),
        ),
      ),
    );
  }
}
