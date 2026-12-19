/// Help: the usage guide and the verification rules
/// (`GET /help/guide`, `GET /help/verification-rules`).
library;

import 'package:circuif/app/routes.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/help/domain/help_models.dart';
import 'package:circuif/features/help/help_providers.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:intl/intl.dart';
import 'package:material_ui/material_ui.dart';

/// The guide, cached for the session.
final helpGuideProvider = FutureProvider<HelpGuideOut>((ref) {
  ref.watch(sessionGenerationProvider);
  return ref.watch(helpRepositoryProvider).guide();
}, retry: (retryCount, error) => null);

/// The verification rules, cached for the session.
final verificationRulesProvider = FutureProvider<VerificationRulesOut>((ref) {
  ref.watch(sessionGenerationProvider);
  return ref.watch(helpRepositoryProvider).verificationRules();
}, retry: (retryCount, error) => null);

/// Help home: two tabs and an entry to the support tickets.
class HelpScreen extends StatelessWidget {
  /// Creates the screen.
  const HelpScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return DefaultTabController(
      length: 2,
      child: Scaffold(
        appBar: AppBar(
          title: Text(l10n.panelHelpTitle),
          actions: [
            TextButton.icon(
              key: const ValueKey('help.support'),
              onPressed: () => context.push(AppRoutes.support),
              icon: const Icon(Icons.support_agent_rounded),
              label: Text(l10n.panelHelpSupport),
            ),
          ],
          bottom: TabBar(
            tabs: [
              Tab(
                key: const ValueKey('help.tab.guide'),
                text: l10n.panelHelpGuideTab,
              ),
              Tab(
                key: const ValueKey('help.tab.rules'),
                text: l10n.panelHelpRulesTab,
              ),
            ],
          ),
        ),
        body: const TabBarView(children: [_GuideTab(), _RulesTab()]),
      ),
    );
  }
}

class _AsyncTab<T> extends ConsumerWidget {
  const _AsyncTab({
    required this.provider,
    required this.keyPrefix,
    required this.builder,
  });

  final FutureProvider<T> provider;
  final String keyPrefix;
  final Widget Function(BuildContext context, T value) builder;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final value = ref.watch(provider);
    return switch (value) {
      AsyncData(:final value) => builder(context, value),
      AsyncError(:final error) => ErrorView(
        key: ValueKey('$keyPrefix.error'),
        retryKey: ValueKey('$keyPrefix.error.retry'),
        message: problemMessage(l10n, error),
        onRetry: () => ref.invalidate(provider),
      ),
      _ => LoadingView(key: ValueKey('$keyPrefix.loading')),
    };
  }
}

class _GuideTab extends StatelessWidget {
  const _GuideTab();

  @override
  Widget build(BuildContext context) => _AsyncTab<HelpGuideOut>(
    provider: helpGuideProvider,
    keyPrefix: 'help.guide',
    builder: (context, guide) => ListView(
      key: const ValueKey('help.guide'),
      padding: const EdgeInsets.all(CircuifSpacing.lg),
      children: [
        for (final (i, section) in guide.sections.indexed)
          Card(
            margin: const EdgeInsets.only(bottom: CircuifSpacing.md),
            child: ExpansionTile(
              key: ValueKey('help.section.${section.id}'),
              initiallyExpanded: i == 0,
              title: Text(section.title),
              childrenPadding: const EdgeInsets.fromLTRB(
                CircuifSpacing.lg,
                0,
                CircuifSpacing.lg,
                CircuifSpacing.lg,
              ),
              expandedCrossAxisAlignment: CrossAxisAlignment.start,
              children: [SimpleMarkdown(section.body)],
            ),
          ),
      ],
    ),
  );
}

class _RulesTab extends StatelessWidget {
  const _RulesTab();

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final percent = NumberFormat.percentPattern('tr');
    final number = NumberFormat.decimalPattern('tr');
    return _AsyncTab<VerificationRulesOut>(
      provider: verificationRulesProvider,
      keyPrefix: 'help.rules',
      builder: (context, rules) {
        final text = Theme.of(context).textTheme;
        Widget heading(String title) => Padding(
          padding: const EdgeInsets.only(
            top: CircuifSpacing.lg,
            bottom: CircuifSpacing.sm,
          ),
          child: Text(title, style: text.titleMedium),
        );
        Widget entry(String title, String description, {String? trailing}) =>
            Card(
              margin: const EdgeInsets.only(bottom: CircuifSpacing.sm),
              child: ListTile(
                title: Text(title),
                subtitle: Text(description),
                trailing: trailing == null ? null : Text(trailing),
              ),
            );
        final t = rules.thresholds;
        return ListView(
          key: const ValueKey('help.rules'),
          padding: const EdgeInsets.all(CircuifSpacing.lg),
          children: [
            heading(l10n.panelHelpRulesSteps),
            for (final rule in rules.rules)
              entry(
                rule.title,
                rule.description,
                trailing: rule.weight == null
                    ? l10n.panelHelpRuleGate
                    : l10n.panelHelpRuleWeight(percent.format(rule.weight)),
              ),
            heading(l10n.panelHelpThresholds),
            entry(
              l10n.panelHelpAutoVerify,
              l10n.panelHelpAutoVerifyText(
                percent.format(t.autoVerifyThreshold),
              ),
            ),
            entry(
              l10n.panelHelpMinConfidence,
              l10n.panelHelpMinConfidenceText(
                percent.format(t.minPredictionConfidence),
              ),
            ),
            entry(
              l10n.panelHelpHabitatDistance,
              l10n.panelHelpHabitatDistanceText(
                number.format(t.habitatMaxDistanceKm),
              ),
            ),
            heading(l10n.panelHelpOutcomes),
            for (final o in rules.outcomes) entry(o.title, o.description),
            heading(l10n.panelHelpRejectionReasons),
            for (final r in rules.rejectionReasons)
              entry(r.title, r.description),
            heading(rules.locationPrivacy.title),
            Text(rules.locationPrivacy.description),
          ],
        );
      },
    );
  }
}

/// Renders the guide's simple Markdown: paragraphs separated by blank
/// lines, `- ` bullets, `1. ` numbered lines and `**bold**` spans.
class SimpleMarkdown extends StatelessWidget {
  /// Creates the view of [source].
  const SimpleMarkdown(this.source, {super.key});

  /// The Markdown text.
  final String source;

  static final RegExp _numbered = RegExp(r'^(\d+)\.\s+(.*)$');

  /// The spans of one line: `**x**` becomes bold.
  static List<TextSpan> spans(String line) {
    final parts = line.split('**');
    return [
      for (final (i, part) in parts.indexed)
        if (part.isNotEmpty)
          TextSpan(
            text: part,
            style: i.isOdd
                ? const TextStyle(fontWeight: FontWeight.w700)
                : null,
          ),
    ];
  }

  @override
  Widget build(BuildContext context) {
    final style = Theme.of(context).textTheme.bodyMedium;
    final children = <Widget>[];
    for (final line in source.split('\n')) {
      final trimmed = line.trim();
      if (trimmed.isEmpty) {
        children.add(const SizedBox(height: CircuifSpacing.sm));
        continue;
      }
      String? marker;
      var content = trimmed;
      if (trimmed.startsWith('- ') || trimmed.startsWith('* ')) {
        marker = '•';
        content = trimmed.substring(2);
      } else {
        final m = _numbered.firstMatch(trimmed);
        if (m != null) {
          marker = '${m.group(1)}.';
          content = m.group(2)!;
        }
      }
      final body = Text.rich(TextSpan(style: style, children: spans(content)));
      children.add(
        marker == null
            ? body
            : Padding(
                padding: const EdgeInsets.only(left: CircuifSpacing.sm),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    SizedBox(width: 22, child: Text(marker, style: style)),
                    Expanded(child: body),
                  ],
                ),
              ),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: children,
    );
  }
}
