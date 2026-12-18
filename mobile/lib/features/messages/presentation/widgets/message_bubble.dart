/// Chat bubbles of server messages and pending outgoing messages.
library;

import 'package:circuif/app/photo_viewer_screen.dart';
import 'package:circuif/app/routes.dart';
import 'package:circuif/core/models/observation.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/messages/application/chat_controller.dart';
import 'package:circuif/features/messages/domain/message_models.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// The time shown under a bubble (`HH:mm`, or the relative day).
String _bubbleTime(AppLocalizations l10n, DateTime time) =>
    formatRelativeTime(l10n, time, DateTime.now().toUtc());

/// A server message.
class MessageBubble extends StatelessWidget {
  /// Creates the bubble.
  const MessageBubble({
    super.key,
    required this.message,
    required this.seen,
    this.onLongPress,
    this.onImageError,
  });

  /// The message.
  final MessageOut message;

  /// Whether the counterpart read it (own messages only).
  final bool seen;

  /// Long press (actions of own messages).
  final VoidCallback? onLongPress;

  /// The image failed to load (expired presigned URL).
  final VoidCallback? onImageError;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final text = Theme.of(context).textTheme;
    final footer = message.isMine
        ? (seen ? l10n.messagesSeen : l10n.messagesSent)
        : null;
    return _BubbleFrame(
      key: ValueKey('chat.message.${message.id}'),
      mine: message.isMine,
      onLongPress: message.deleted ? null : onLongPress,
      footer: [_bubbleTime(l10n, message.createdAt), ?footer].join(' · '),
      child: message.deleted
          ? Text(
              l10n.messagesDeletedBody,
              style: text.bodyMedium?.copyWith(fontStyle: FontStyle.italic),
            )
          : _MessageContent(
              kind: message.kind,
              body: message.body,
              attachment: message.attachment,
              onImageError: onImageError,
            ),
    );
  }
}

/// An outgoing message before the server answered.
class PendingBubble extends StatelessWidget {
  /// Creates the bubble.
  const PendingBubble({
    super.key,
    required this.pending,
    required this.onRetry,
    required this.onDiscard,
  });

  /// The message.
  final PendingMessage pending;

  /// Retry with the same `client_message_id`.
  final VoidCallback onRetry;

  /// Drop the failed message.
  final VoidCallback onDiscard;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final failed = pending.status == PendingStatus.failed;
    final observation = pending.observation;
    Widget content;
    if (pending.localImage != null) {
      content = Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          ClipRRect(
            borderRadius: BorderRadius.circular(CircuifRadii.sm),
            child: Image.file(
              pending.localImage!,
              width: 200,
              height: 200,
              fit: BoxFit.cover,
              cacheWidth: 400,
            ),
          ),
          if (pending.body != null) ...[
            const SizedBox(height: CircuifSpacing.xs),
            Text(pending.body!),
          ],
        ],
      );
    } else if (observation != null) {
      content = _ObservationCard(
        id: observation.id,
        species: observation.species ?? observation.suggestedSpecies,
        thumbUrl: observation.media.thumbUrl,
        categoryCode: observation.categoryCode,
        observedAt: observation.observedAt,
        body: pending.body,
        navigable: false,
      );
    } else {
      content = Text(pending.body ?? '');
    }
    return _BubbleFrame(
      key: ValueKey('chat.pending.${pending.clientMessageId}'),
      mine: true,
      failed: failed,
      onTap: failed ? onRetry : null,
      onLongPress: failed ? onDiscard : null,
      footer: failed ? l10n.messagesSendFailed : l10n.messagesSending,
      child: content,
    );
  }
}

class _BubbleFrame extends StatelessWidget {
  const _BubbleFrame({
    super.key,
    required this.mine,
    required this.child,
    required this.footer,
    this.failed = false,
    this.onTap,
    this.onLongPress,
  });

  final bool mine;
  final bool failed;
  final Widget child;
  final String footer;
  final VoidCallback? onTap;
  final VoidCallback? onLongPress;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final text = Theme.of(context).textTheme;
    final background = failed
        ? scheme.errorContainer
        : (mine ? scheme.primaryContainer : scheme.surfaceContainerHighest);
    final foreground = failed
        ? scheme.onErrorContainer
        : (mine ? scheme.onPrimaryContainer : scheme.onSurface);
    const radius = Radius.circular(CircuifRadii.lg);
    return Align(
      alignment: mine ? Alignment.centerRight : Alignment.centerLeft,
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxWidth: MediaQuery.sizeOf(context).width * 0.78,
        ),
        child: Column(
          crossAxisAlignment: mine
              ? CrossAxisAlignment.end
              : CrossAxisAlignment.start,
          children: [
            Material(
              color: background,
              borderRadius: BorderRadius.only(
                topLeft: radius,
                topRight: radius,
                bottomLeft: mine ? radius : const Radius.circular(4),
                bottomRight: mine ? const Radius.circular(4) : radius,
              ),
              clipBehavior: Clip.antiAlias,
              child: InkWell(
                onTap: onTap,
                onLongPress: onLongPress,
                child: Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: CircuifSpacing.md,
                    vertical: CircuifSpacing.sm,
                  ),
                  child: DefaultTextStyle.merge(
                    style: text.bodyMedium?.copyWith(color: foreground),
                    child: child,
                  ),
                ),
              ),
            ),
            Padding(
              padding: const EdgeInsets.only(
                top: CircuifSpacing.xxs,
                left: CircuifSpacing.xs,
                right: CircuifSpacing.xs,
              ),
              child: Text(
                footer,
                style: text.labelSmall?.copyWith(
                  color: failed ? scheme.error : scheme.onSurfaceVariant,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _MessageContent extends StatelessWidget {
  const _MessageContent({
    required this.kind,
    required this.body,
    required this.attachment,
    this.onImageError,
  });

  final MessageKind kind;
  final String? body;
  final MessageAttachmentOut? attachment;
  final VoidCallback? onImageError;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final caption = body;
    switch (kind) {
      case MessageKind.image || MessageKind.observationCard:
        final current = attachment;
        Widget media;
        if (current == null || !current.isReady) {
          media = _UnavailableBox(text: l10n.messagesAttachmentUnavailable);
        } else if (kind == MessageKind.image && current.image != null) {
          final image = current.image!;
          media = GestureDetector(
            onTap: () => context.push(
              AppRoutes.photo,
              extra: PhotoViewerArgs(urls: [image.displayUrl]),
            ),
            child: RemoteImage(
              url: image.thumbUrl ?? image.displayUrl,
              width: 200,
              height: 200,
              borderRadius: BorderRadius.circular(CircuifRadii.sm),
              semanticLabel: l10n.messagesPhotoSemantics,
              onError: onImageError,
            ),
          );
        } else if (current.observation != null) {
          final o = current.observation!;
          return _ObservationCard(
            id: o.id,
            species: o.species,
            thumbUrl: o.media.thumbUrl,
            categoryCode: o.categoryCode,
            observedAt: o.observedAt,
            body: caption,
            navigable: true,
          );
        } else {
          media = _UnavailableBox(text: l10n.messagesAttachmentUnavailable);
        }
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: [
            media,
            if (caption != null && caption.isNotEmpty) ...[
              const SizedBox(height: CircuifSpacing.xs),
              Text(caption),
            ],
          ],
        );
      case MessageKind.text || MessageKind.unknown:
        return Text(caption ?? '');
    }
  }
}

class _UnavailableBox extends StatelessWidget {
  const _UnavailableBox({required this.text});

  final String text;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      key: const ValueKey('chat.attachment.unavailable'),
      width: 200,
      padding: const EdgeInsets.all(CircuifSpacing.md),
      decoration: BoxDecoration(
        color: scheme.surface,
        borderRadius: BorderRadius.circular(CircuifRadii.sm),
        border: Border.all(color: scheme.outlineVariant),
      ),
      child: Row(
        children: [
          Icon(Icons.hide_image_outlined, color: scheme.onSurfaceVariant),
          const SizedBox(width: CircuifSpacing.sm),
          Expanded(child: Text(text)),
        ],
      ),
    );
  }
}

/// A small card of a shared observation (species, photo, date; never the
/// location).
class _ObservationCard extends StatelessWidget {
  const _ObservationCard({
    required this.id,
    required this.species,
    required this.thumbUrl,
    required this.categoryCode,
    required this.observedAt,
    required this.body,
    required this.navigable,
  });

  final String id;
  final ObservationSpeciesOut? species;
  final String? thumbUrl;
  final String? categoryCode;
  final DateTime observedAt;
  final String? body;
  final bool navigable;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final text = Theme.of(context).textTheme;
    final scheme = Theme.of(context).colorScheme;
    final sp = species;
    final primary = sp == null
        ? l10n.messagesUnknownSpecies
        : (sp.commonNameTr ?? sp.scientificName);
    final card = Container(
      key: ValueKey('chat.observation.$id'),
      width: 220,
      decoration: BoxDecoration(
        color: scheme.surface,
        borderRadius: BorderRadius.circular(CircuifRadii.sm),
      ),
      clipBehavior: Clip.antiAlias,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          RemoteImage(
            url: thumbUrl,
            width: 220,
            height: 130,
            categoryCode: categoryCode,
          ),
          Padding(
            padding: const EdgeInsets.all(CircuifSpacing.sm),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  l10n.messagesObservationCard,
                  style: text.labelSmall?.copyWith(
                    color: scheme.onSurfaceVariant,
                  ),
                ),
                Text(
                  primary,
                  style: text.titleSmall?.copyWith(color: scheme.onSurface),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
                if (sp != null && sp.commonNameTr != null)
                  ScientificName(
                    sp.scientificName,
                    style: text.bodySmall?.copyWith(
                      color: scheme.onSurfaceVariant,
                    ),
                  ),
                Text(
                  l10n.messagesObservedOn(formatAbsoluteDate(observedAt)),
                  style: text.bodySmall?.copyWith(
                    color: scheme.onSurfaceVariant,
                  ),
                ),
                if (sp != null && (sp.isEndemic || sp.isProtected)) ...[
                  const SizedBox(height: CircuifSpacing.xs),
                  if (sp.isEndemic)
                    const EndemicChip()
                  else
                    const ProtectedChip(),
                ],
              ],
            ),
          ),
        ],
      ),
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        if (navigable)
          GestureDetector(
            onTap: () => context.push(AppRoutes.observationDetail(id)),
            child: card,
          )
        else
          card,
        if (body != null && body!.isNotEmpty) ...[
          const SizedBox(height: CircuifSpacing.xs),
          Text(body!),
        ],
      ],
    );
  }
}
