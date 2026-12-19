/// Turkish messages for the error codes of the messages endpoints.
library;

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';

/// The message for [error] in the messages feature; codes it does not name
/// fall back to [problemMessage].
String messagesErrorMessage(AppLocalizations l10n, Object error) {
  if (error is ProblemException) {
    switch (error.code) {
      case 'messaging_not_allowed':
        return l10n.messagesNotAllowed;
      case 'cannot_message_self':
        return l10n.messagesCannotMessageSelf;
      case 'not_message_sender':
        return l10n.messagesNotSender;
      case 'client_message_id_conflict':
        return l10n.messagesSendConflict;
      case 'conversation_not_found':
        return l10n.messagesConversationGone;
      case 'user_not_found':
        return l10n.messagesUserNotFound;
    }
  }
  return problemMessage(l10n, error);
}
