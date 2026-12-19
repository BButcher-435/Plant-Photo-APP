/// Reusable post card for feeds, profiles, saved items and the detail.
library;

import 'dart:async';

import 'package:circuif/app/photo_viewer_screen.dart';
import 'package:circuif/app/routes.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/presentation/post_state.dart';
import 'package:circuif/features/posts/presentation/widgets/author_line.dart';
import 'package:circuif/features/posts/presentation/widgets/observation_card.dart';
import 'package:circuif/features/social_graph/presentation/report_sheet.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// A post: author, time, moderation labels for the author ("İncelemede",
/// "Kaldırıldı"), text, the shared observation or the photos, and like,
/// comment and bookmark actions with optimistic updates.
///
/// The newest known state from [postCacheProvider] wins over [card]; a
/// deleted post renders nothing. Keys use `'<keyPrefix>.<element>.<postId>'`
/// (`item`, `like`, `likeCount`, `comments`, `bookmark`, `menu`, `held`,
/// `removed`, `body`).
class PostCard extends ConsumerWidget {
  /// Creates the card.
  const PostCard({
    super.key,
    required this.card,
    this.keyPrefix = 'post',
    this.openOnTap = true,
    this.fullBody = false,
    this.onDeleted,
  });

  /// The post as a list returned it.
  final PostCardOut card;

  /// Screen prefix of the widget keys.
  final String keyPrefix;

  /// Tapping the card opens the post detail.
  final bool openOnTap;

  /// Shows the whole text (detail screen).
  final bool fullBody;

  /// Called after the author deleted the post from the card's menu.
  final VoidCallback? onDeleted;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final id = card.id;
    final deleted = ref.watch(
      postCacheProvider.select((s) => s.deleted.contains(id)),
    );
    if (deleted) {
      return const SizedBox.shrink();
    }
    final post =
        ref.watch(postCacheProvider.select((s) => s.posts[id])) ?? card.post;
    // A card fetched again after an image error carries fresh image URLs.
    final source =
        ref.watch(postCacheProvider.select((s) => s.cards[id])) ?? card;
    void imageFailed() =>
        unawaited(ref.read(postActionsProvider).refetchAfterImageError(id));
    final me = ref.watch(currentUserProvider);
    final isOwn = me != null && card.author?.id == me.id;
    final now = ref.watch(clockProvider).now();
    final subtitle = [
      formatRelativeTime(l10n, post.createdAt, now),
      if (post.editedAt != null && post.kind != PostKind.observation)
        l10n.feedEdited,
      if (post.visibility == ContentVisibility.followers)
        l10n.coreVisibilityFollowers,
    ].join(' · ');
    final current = source.withPost(post);

    void openDetail() => context.push(AppRoutes.postDetail(id), extra: current);

    final body = post.body;
    final children = <Widget>[
      Padding(
        padding: const EdgeInsets.fromLTRB(
          CircuifSpacing.md,
          CircuifSpacing.md,
          CircuifSpacing.xs,
          CircuifSpacing.sm,
        ),
        child: AuthorLine(
          user: card.author,
          keyPrefix: '$keyPrefix.$id',
          subtitle: subtitle,
          trailing: isOwn
              ? _OwnPostMenu(
                  card: current,
                  keyPrefix: keyPrefix,
                  onDeleted: onDeleted,
                )
              : me == null
              ? null
              : _OtherPostMenu(postId: id, keyPrefix: keyPrefix),
        ),
      ),
      if (isOwn && (post.isHeld || post.isRemoved))
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.md),
          child: _ModerationNotice(post: post, keyPrefix: keyPrefix),
        ),
      if (body != null && body.trim().isNotEmpty)
        Padding(
          padding: const EdgeInsets.fromLTRB(
            CircuifSpacing.md,
            CircuifSpacing.xs,
            CircuifSpacing.md,
            CircuifSpacing.sm,
          ),
          child: ExpandableText(
            key: ValueKey('$keyPrefix.body.$id'),
            text: body,
            expanded: fullBody,
          ),
        ),
      if (source.observation != null)
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.md),
          child: ObservationCard(
            data: ObservationCardData.fromPost(source.observation!),
            keyPrefix: keyPrefix,
            embedded: true,
            onImageError: imageFailed,
          ),
        ),
      if (source.media.isNotEmpty)
        PostPhotos(
          media: source.media,
          keyPrefix: '$keyPrefix.$id',
          onImageError: imageFailed,
        ),
      _ActionsRow(post: post, keyPrefix: keyPrefix, onComments: openDetail),
    ];

    return KeyedSubtree(
      key: ValueKey('$keyPrefix.item.$id'),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.md),
        child: CircuifCard(
          padding: EdgeInsets.zero,
          onTap: openOnTap ? openDetail : null,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: children,
          ),
        ),
      ),
    );
  }
}

class _ModerationNotice extends StatelessWidget {
  const _ModerationNotice({required this.post, required this.keyPrefix});

  final PostOut post;
  final String keyPrefix;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final colors = CircuifColors.of(context);
    if (post.isHeld) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        spacing: CircuifSpacing.xs,
        children: [
          InfoChip(
            key: ValueKey('$keyPrefix.held.${post.id}'),
            label: l10n.feedHeldLabel,
            icon: Icons.hourglass_top_rounded,
            foreground: colors.amberText,
          ),
          Text(l10n.feedHeldInfo, style: Theme.of(context).textTheme.bodySmall),
        ],
      );
    }
    final reason = post.moderationReason;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      spacing: CircuifSpacing.xs,
      children: [
        InfoChip(
          key: ValueKey('$keyPrefix.removed.${post.id}'),
          label: l10n.feedRemovedLabel,
          icon: Icons.block_rounded,
          foreground: Theme.of(context).colorScheme.error,
        ),
        Text(
          reason == null || reason.trim().isEmpty
              ? l10n.feedRemovedNoReason
              : l10n.feedRemovedReason(reason),
          style: Theme.of(context).textTheme.bodySmall,
        ),
      ],
    );
  }
}

enum _PostMenuAction { edit, delete }

class _OwnPostMenu extends ConsumerWidget {
  const _OwnPostMenu({
    required this.card,
    required this.keyPrefix,
    required this.onDeleted,
  });

  final PostCardOut card;
  final String keyPrefix;
  final VoidCallback? onDeleted;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    Future<void> delete() async {
      final confirmed = await showConfirmDialog(
        context,
        title: l10n.feedDeletePostTitle,
        message: l10n.feedDeletePostMessage,
        confirmLabel: l10n.commonDelete,
        destructive: true,
      );
      if (!confirmed || !context.mounted) {
        return;
      }
      try {
        await ref.read(postActionsProvider).delete(card.id);
        if (context.mounted) {
          showAppSnackBar(context, l10n.feedPostDeleted);
        }
        onDeleted?.call();
      } on Object catch (error) {
        if (context.mounted) {
          showAppSnackBar(context, problemMessage(l10n, error), isError: true);
        }
      }
    }

    return PopupMenuButton<_PostMenuAction>(
      key: ValueKey('$keyPrefix.menu.${card.id}'),
      tooltip: l10n.feedPostMenu,
      onSelected: (action) {
        switch (action) {
          case _PostMenuAction.edit:
            unawaited(context.push(AppRoutes.postEdit(card.id), extra: card));
          case _PostMenuAction.delete:
            unawaited(delete());
        }
      },
      itemBuilder: (context) => [
        if (card.post.kind != PostKind.observation)
          PopupMenuItem(
            key: ValueKey('$keyPrefix.menu.edit.${card.id}'),
            value: _PostMenuAction.edit,
            child: Text(l10n.commonEdit),
          ),
        PopupMenuItem(
          key: ValueKey('$keyPrefix.menu.delete.${card.id}'),
          value: _PostMenuAction.delete,
          child: Text(l10n.commonDelete),
        ),
      ],
    );
  }
}

/// Menu of another user's post: "Şikayet et" (`POST /reports`).
class _OtherPostMenu extends StatelessWidget {
  const _OtherPostMenu({required this.postId, required this.keyPrefix});

  final String postId;
  final String keyPrefix;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return PopupMenuButton<ReportTarget>(
      key: ValueKey('$keyPrefix.menu.$postId'),
      tooltip: l10n.feedPostMenu,
      onSelected: (target) => unawaited(showReportSheet(context, target)),
      itemBuilder: (context) => [
        PopupMenuItem(
          key: ValueKey('$keyPrefix.menu.report.$postId'),
          value: ReportTarget.post(postId),
          child: Text(l10n.feedReportPost),
        ),
      ],
    );
  }
}

class _ActionsRow extends ConsumerWidget {
  const _ActionsRow({
    required this.post,
    required this.keyPrefix,
    required this.onComments,
  });

  final PostOut post;
  final String keyPrefix;
  final VoidCallback onComments;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final actions = ref.read(postActionsProvider);
    final interactive =
        post.status == null || post.status == ContentStatus.published;

    Future<void> run(Future<void> Function() action) async {
      try {
        await action();
      } on Object catch (error) {
        if (context.mounted) {
          showAppSnackBar(context, problemMessage(l10n, error), isError: true);
        }
      }
    }

    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.xs),
      child: Row(
        children: [
          IconButton(
            key: ValueKey('$keyPrefix.like.${post.id}'),
            tooltip: post.likedByMe ? l10n.feedUnlike : l10n.feedLike,
            isSelected: post.likedByMe,
            onPressed: interactive
                ? () => run(() => actions.toggleLike(post))
                : null,
            icon: Icon(
              post.likedByMe
                  ? Icons.favorite_rounded
                  : Icons.favorite_border_rounded,
              color: post.likedByMe ? scheme.error : null,
            ),
          ),
          Text(
            '${post.likeCount}',
            key: ValueKey('$keyPrefix.likeCount.${post.id}'),
          ),
          const SizedBox(width: CircuifSpacing.sm),
          IconButton(
            key: ValueKey('$keyPrefix.comments.${post.id}'),
            tooltip: l10n.feedCommentsButton,
            onPressed: onComments,
            icon: const Icon(Icons.mode_comment_outlined),
          ),
          Text(
            '${post.commentCount}',
            key: ValueKey('$keyPrefix.commentCount.${post.id}'),
          ),
          const Spacer(),
          IconButton(
            key: ValueKey('$keyPrefix.bookmark.${post.id}'),
            tooltip: post.bookmarkedByMe
                ? l10n.feedUnbookmark
                : l10n.feedBookmark,
            isSelected: post.bookmarkedByMe,
            onPressed: interactive
                ? () => run(() => actions.toggleBookmark(post))
                : null,
            icon: Icon(
              post.bookmarkedByMe
                  ? Icons.bookmark_rounded
                  : Icons.bookmark_border_rounded,
            ),
          ),
        ],
      ),
    );
  }
}

/// The photos of a photo post: a swipeable 4:5 pager with a position
/// label; a tap opens the full-screen viewer.
class PostPhotos extends StatefulWidget {
  /// Creates the pager.
  const PostPhotos({
    super.key,
    required this.media,
    required this.keyPrefix,
    this.onImageError,
  });

  /// Photos in display order.
  final List<PostMediaOut> media;

  /// Key prefix (`'<screen>.<postId>'`).
  final String keyPrefix;

  /// Called after a photo failed to load (see `RemoteImage.onError`).
  final VoidCallback? onImageError;

  @override
  State<PostPhotos> createState() => _PostPhotosState();
}

class _PostPhotosState extends State<PostPhotos> {
  int _index = 0;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final media = [...widget.media]
      ..sort((a, b) => a.position.compareTo(b.position));
    final urls = [for (final m in media) m.displayUrl ?? m.thumbUrl];
    return AspectRatio(
      aspectRatio: 4 / 5,
      child: Stack(
        children: [
          PageView.builder(
            key: ValueKey('${widget.keyPrefix}.photos'),
            itemCount: media.length,
            onPageChanged: (i) => setState(() => _index = i),
            itemBuilder: (context, i) => GestureDetector(
              key: ValueKey('${widget.keyPrefix}.photo.$i'),
              onTap: () => context.push(
                AppRoutes.photo,
                extra: PhotoViewerArgs(urls: urls, initialIndex: i),
              ),
              child: RemoteImage(url: urls[i], onError: widget.onImageError),
            ),
          ),
          if (media.length > 1)
            Positioned(
              right: CircuifSpacing.sm,
              top: CircuifSpacing.sm,
              child: DecoratedBox(
                decoration: const BoxDecoration(
                  color: Colors.black54,
                  borderRadius: CircuifRadii.pillAll,
                ),
                child: Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: CircuifSpacing.sm,
                    vertical: CircuifSpacing.xs,
                  ),
                  child: Text(
                    l10n.feedPhotoPosition(_index + 1, media.length),
                    style: const TextStyle(color: Colors.white),
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }
}

/// Text limited to four lines with a "Devamı" toggle.
class ExpandableText extends StatefulWidget {
  /// Creates the text; [expanded] shows everything from the start.
  const ExpandableText({super.key, required this.text, this.expanded = false});

  /// The text.
  final String text;

  /// Initially expanded.
  final bool expanded;

  @override
  State<ExpandableText> createState() => _ExpandableTextState();
}

class _ExpandableTextState extends State<ExpandableText> {
  late bool _expanded = widget.expanded;

  @override
  Widget build(BuildContext context) {
    final style = Theme.of(context).textTheme.bodyMedium;
    if (_expanded) {
      return Text(widget.text, style: style);
    }
    return LayoutBuilder(
      builder: (context, constraints) {
        final painter = TextPainter(
          text: TextSpan(text: widget.text, style: style),
          maxLines: 4,
          textDirection: Directionality.of(context),
          textScaler: MediaQuery.textScalerOf(context),
        )..layout(maxWidth: constraints.maxWidth);
        final overflows = painter.didExceedMaxLines;
        painter.dispose();
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              widget.text,
              style: style,
              maxLines: 4,
              overflow: TextOverflow.ellipsis,
            ),
            if (overflows)
              TertiaryButton(
                label: AppLocalizations.of(context).feedReadMore,
                onPressed: () => setState(() => _expanded = true),
              ),
          ],
        );
      },
    );
  }
}
