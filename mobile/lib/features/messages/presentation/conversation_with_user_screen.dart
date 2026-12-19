import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/messages/messages_providers.dart';
import 'package:circuif/features/messages/presentation/chat_screen.dart';
import 'package:circuif/features/messages/presentation/messages_errors.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// Opens (or creates) the conversation with [userId]
/// (`POST /messages/conversations`) and shows its chat. Used by the
/// message button of a profile (`AppRoutes.conversationWithUser`).
class ConversationWithUserScreen extends ConsumerStatefulWidget {
  /// Creates the screen.
  const ConversationWithUserScreen({super.key, required this.userId});

  /// The other user.
  final String userId;

  @override
  ConsumerState<ConversationWithUserScreen> createState() =>
      _ConversationWithUserScreenState();
}

class _ConversationWithUserScreenState
    extends ConsumerState<ConversationWithUserScreen> {
  String? _conversationId;
  Object? _error;

  @override
  void initState() {
    super.initState();
    unawaited(_open());
  }

  Future<void> _open() async {
    setState(() => _error = null);
    try {
      final conversation = await ref
          .read(messagesRepositoryProvider)
          .openConversation(widget.userId);
      if (mounted) {
        setState(() => _conversationId = conversation.id);
      }
    } on ApiException catch (e) {
      if (mounted) {
        setState(() => _error = e);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final id = _conversationId;
    if (id != null) {
      return ChatScreen(conversationId: id);
    }
    final l10n = AppLocalizations.of(context);
    final error = _error;
    return Scaffold(
      key: const ValueKey('chatOpen.screen'),
      appBar: AppBar(),
      body: error == null
          ? Semantics(
              label: l10n.messagesOpening,
              child: const LoadingView(key: ValueKey('chatOpen.loading')),
            )
          : ErrorView(
              key: const ValueKey('chatOpen.error'),
              retryKey: const ValueKey('chatOpen.error.retry'),
              message: messagesErrorMessage(l10n, error),
              onRetry: error is ProblemException && error.status < 500
                  ? null
                  : () => unawaited(_open()),
            ),
    );
  }
}
