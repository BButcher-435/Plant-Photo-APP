import 'package:material_ui/material_ui.dart';

const Set<String> _uprightMarkers = {'subsp.', 'ssp.', 'var.', 'f.', '×'};

/// Scientific name in italics except rank and hybrid markers
/// (DESIGN_SYSTEM.md 3.2).
class ScientificName extends StatelessWidget {
  /// Creates the name text with an optional base [style].
  const ScientificName(this.name, {super.key, this.style, this.maxLines = 1});

  final String name;
  final TextStyle? style;
  final int maxLines;

  @override
  Widget build(BuildContext context) {
    final base = style ?? DefaultTextStyle.of(context).style;
    final words = name.split(' ');
    final spans = <InlineSpan>[];
    for (var i = 0; i < words.length; i++) {
      final word = words[i];
      final upright = _uprightMarkers.contains(word);
      spans.add(
        TextSpan(
          text: i == words.length - 1 ? word : '$word ',
          style: base.copyWith(
            fontStyle: upright ? FontStyle.normal : FontStyle.italic,
          ),
        ),
      );
    }
    return Text.rich(
      TextSpan(children: spans),
      maxLines: maxLines,
      overflow: TextOverflow.ellipsis,
    );
  }
}
