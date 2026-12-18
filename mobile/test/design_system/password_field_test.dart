import 'package:circuif/design_system/design_system.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import '../helpers/ui_harness.dart';

/// Password fields: obscured, one line, no keyboard suggestions or
/// autocorrection (they would learn the password), copy and cut disabled
/// while obscured.
void main() {
  TextField fieldOf(WidgetTester tester) =>
      tester.widget<TextField>(find.byType(TextField));

  testWidgets('a password field is obscured without suggestions', (
    tester,
  ) async {
    final controller = TextEditingController(text: 'Spil-Dagi-1');
    addTearDown(controller.dispose);
    await tester.pumpWidget(
      localizedTestApp(
        Scaffold(
          body: CircuifTextField(
            controller: controller,
            label: 'Şifre',
            isPassword: true,
          ),
        ),
      ),
    );

    var field = fieldOf(tester);
    expect(field.obscureText, isTrue);
    expect(field.enableSuggestions, isFalse);
    expect(field.autocorrect, isFalse);
    expect(field.maxLines, 1);
    // Flutter disables copy and cut for obscured text.
    final editable = tester.widget<EditableText>(find.byType(EditableText));
    expect(editable.obscureText, isTrue);

    // Showing the password keeps suggestions and autocorrection off.
    await tester.tap(find.byType(IconButton));
    await tester.pump();
    field = fieldOf(tester);
    expect(field.obscureText, isFalse);
    expect(field.enableSuggestions, isFalse);
    expect(field.autocorrect, isFalse);
  });

  testWidgets('an ordinary field keeps suggestions', (tester) async {
    final controller = TextEditingController();
    addTearDown(controller.dispose);
    await tester.pumpWidget(
      localizedTestApp(
        Scaffold(
          body: CircuifTextField(controller: controller, label: 'Ad'),
        ),
      ),
    );
    final field = fieldOf(tester);
    expect(field.obscureText, isFalse);
    expect(field.enableSuggestions, isTrue);
  });
}
