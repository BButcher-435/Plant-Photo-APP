import 'dart:async';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/auth/session_controller.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/posts_providers.dart';
import 'package:circuif/features/posts/presentation/post_state.dart';
import 'package:circuif/features/posts/presentation/widgets/author_line.dart';
import 'package:circuif/features/posts/presentation/widgets/post_card.dart';
import 'package:circuif/features/social_graph/presentation/report_sheet.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Whether [error] means the post or comment is gone or not visible.
bool isGone(Object? error) =>
    error is ProblemException && (error.status == 404 || error.status == 410);

/// Post detail: the post, its two-level comments (top-level comments with
/// "Yanıtla", replies on demand) and a composer. Replies are offered only
/// on top-level comments (a reply to a reply is 422 `invalid_parent`).
///
/// Keys: `postDetail.*` (`loading`, `error`, `gone`, `comment.<id>`,
/// `reply.<id>`, `showReplies.<id>`, `deleteComment.<id>`,
/// `reportComment.<id>`, `input`, `send`, `replyTarget`).
class PostDetailScreen extends ConsumerWidget {
  /// Creates the screen; [initial] (route `extra`) is shown until the
  /// fresh post arrives.
  const PostDetailScreen({super.key, required this.postId, this.initial});

  /// The post.
  final String postId;

  /// The post as the opening list knew it.
  final PostCardOut? initial;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final detail = ref.watch(postDetailProvider(postId));
    ref.listen(postDetailProvider(postId), (previous, next) {
      if (isGone(next.error)) {
        ref.read(postActionsProvider).forget(postId);
      }
    });
    final card = detail.value ?? initial;
    Widget body;
    if (detail.hasError && isGone(detail.error)) {
      body = EmptyView(
        key: const ValueKey('postDetail.gone'),
        icon: Icons.hide_source_rounded,
        title: l10n.feedPostGone,
        message: l10n.coreErrorNotFound,
      );
    } else if (card == null && detail.hasError) {
      body = ErrorView(
        key: const ValueKey('postDetail.error'),
        retryKey: const ValueKey('postDetail.error.retry'),
        message: problemMessage(l10n, detail.error!),
        onRetry: () => ref.invalidate(postDetailProvider(postId)),
      );
    } else if (card == null) {
      body = const LoadingView(key: ValueKey('postDetail.loading'));
    } else {
      body = Column(
        children: [
          Expanded(
            child: PagedListView<CommentOut>(
              provider: commentsPagerProvider(postId),
              keyPrefix: 'postDetail.comments',
              errorMessage: (context, error) => problemMessage(l10n, error),
              header: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  PostCard(
                    card: card,
                    keyPrefix: 'postDetail',
                    openOnTap: false,
                    fullBody: true,
                    onDeleted: () {
                      if (context.mounted && context.canPop()) {
                        context.pop();
                      }
                    },
                  ),
                  Padding(
                    padding: const EdgeInsets.fromLTRB(
                      CircuifSpacing.lg,
                      CircuifSpacing.lg,
                      CircuifSpacing.lg,
                      0,
                    ),
                    child: Text(
                      l10n.feedCommentsTitle,
                      style: Theme.of(context).textTheme.titleMedium,
                    ),
                  ),
                ],
              ),
              empty: Padding(
                padding: const EdgeInsets.all(CircuifSpacing.lg),
                child: Text(
                  l10n.feedCommentsEmpty,
                  key: const ValueKey('postDetail.comments.empty'),
                ),
              ),
              itemBuilder: (context, comment) =>
                  CommentThread(post: card, comment: comment),
            ),
          ),
          CommentComposer(post: card),
        ],
      );
    }
    return Scaffold(
      key: const ValueKey('postDetail.screen'),
      appBar: AppBar(title: Text(l10n.feedPostTitle)),
      body: SafeArea(top: false, child: body),
    );
  }
}

/// A top-level comment with its replies.
class CommentThread extends ConsumerWidget {
  /// Creates the thread.
  const CommentThread({super.key, required this.post, required this.comment});

  /// The post.
  final PostCardOut post;

  /// The top-level comment.
  final CommentOut comment;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final expanded = ref
        .watch(expandedThreadsProvider(post.id))
        .contains(comment.id);
    final replyCount = comment.replyCount ?? 0;
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: CircuifSpacing.lg),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          CommentTile(post: post, comment: comment),
          if (replyCount > 0 || expanded)
            Padding(
              padding: const EdgeInsets.only(left: 44),
              child: Align(
                alignment: Alignment.centerLeft,
                child: TertiaryButton(
                  key: ValueKey('postDetail.showReplies.${comment.id}'),
                  label: expanded
                      ? l10n.feedHideReplies
                      : l10n.feedShowReplies(replyCount),
                  onPressed: () {
                    final holder = ref.read(
                      expandedThreadsProvider(post.id).notifier,
                    );
                    final current = ref.read(expandedThreadsProvider(post.id));
                    holder.set(
                      expanded
                          ? ({...current}..remove(comment.id))
                          : {...current, comment.id},
                    );
                  },
                ),
              ),
            ),
          if (expanded) _Replies(post: post, parent: comment),
        ],
      ),
    );
  }
}

class _Replies extends ConsumerWidget {
  const _Replies({required this.post, required this.parent});

  final PostCardOut post;
  final CommentOut parent;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final replies = ref.watch(repliesProvider(parent.id));
    return Padding(
      padding: const EdgeInsets.only(left: 44),
      child: replies.when(
        data: (items) => Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            for (final reply in items)
              CommentTile(post: post, comment: reply, parent: parent),
          ],
        ),
        loading: () => const Padding(
          padding: EdgeInsets.all(CircuifSpacing.sm),
          child: Center(child: CircularProgressIndicator()),
        ),
        error: (error, _) => InlineErrorRow(
          retryKey: ValueKey('postDetail.replies.retry.${parent.id}'),
          message: problemMessage(l10n, error),
          onRetry: () => ref.invalidate(repliesProvider(parent.id)),
        ),
      ),
    );
  }
}

/// One comment or reply: author, time, text, "Yanıtla" (top-level only),
/// "Sil" when `can_delete` and "Şikayet et" on other users' comments.
class CommentTile extends ConsumerWidget {
  /// Creates the tile; [parent] is set for replies.
  const CommentTile({
    super.key,
    required this.post,
    required this.comment,
    this.parent,
  });

  /// The post.
  final PostCardOut post;

  /// The comment.
  final CommentOut comment;

  /// The top-level comment of a reply.
  final CommentOut? parent;

  Future<void> _delete(BuildContext context, WidgetRef ref) async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await showConfirmDialog(
      context,
      title: l10n.feedDeleteCommentTitle,
      message: l10n.feedDeleteCommentMessage,
      confirmLabel: l10n.commonDelete,
      destructive: true,
    );
    if (!confirmed || !context.mounted) {
      return;
    }
    try {
      await ref.read(postRepositoryProvider).deleteComment(comment.id);
    } on Object catch (error) {
      if (!isGone(error)) {
        if (context.mounted) {
          showAppSnackBar(context, problemMessage(l10n, error), isError: true);
        }
        return;
      }
    }
    final actions = ref.read(postActionsProvider);
    final top = parent;
    if (top == null) {
      ref
          .read(commentsPagerProvider(post.id).notifier)
          .removeWhere((c) => c.id == comment.id);
      actions.adjustComments(post.post, -1 - (comment.replyCount ?? 0));
    } else {
      ref.read(repliesProvider(top.id).notifier).remove(comment.id);
      final pager = ref.read(commentsPagerProvider(post.id).notifier);
      final current = ref
          .read(commentsPagerProvider(post.id))
          .items
          .where((c) => c.id == top.id);
      if (current.isNotEmpty) {
        final count = current.first.replyCount ?? 1;
        pager.updateItem(
          current.first.withReplyCount(count > 0 ? count - 1 : 0),
        );
      }
      actions.adjustComments(post.post, -1);
    }
    if (context.mounted) {
      showAppSnackBar(context, l10n.feedCommentDeleted);
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final theme = Theme.of(context);
    final now = ref.watch(clockProvider).now();
    final me = ref.watch(currentUserProvider);
    final author = comment.author;
    final canReport = me != null && (author == null || author.id != me.id);
    return Padding(
      key: ValueKey('postDetail.comment.${comment.id}'),
      padding: const EdgeInsets.symmetric(vertical: CircuifSpacing.xs),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          AuthorLine(
            user: comment.author,
            keyPrefix: 'postDetail.comment.${comment.id}',
            subtitle: [
              formatRelativeTime(l10n, comment.createdAt, now),
              if (comment.status == ContentStatus.held) l10n.feedHeldLabel,
            ].join(' · '),
            avatarSize: 32,
          ),
          Padding(
            padding: const EdgeInsets.only(left: 40, top: CircuifSpacing.xs),
            child: Text(comment.body, style: theme.textTheme.bodyMedium),
          ),
          Padding(
            padding: const EdgeInsets.only(left: 32),
            child: Wrap(
              children: [
                if (comment.isTopLevel)
                  TertiaryButton(
                    key: ValueKey('postDetail.reply.${comment.id}'),
                    label: l10n.feedReply,
                    onPressed: () => ref
                        .read(replyTargetProvider(post.id).notifier)
                        .set(comment),
                  ),
                if (comment.canDelete)
                  TertiaryButton(
                    key: ValueKey('postDetail.deleteComment.${comment.id}'),
                    label: l10n.commonDelete,
                    onPressed: () => unawaited(_delete(context, ref)),
                  ),
                if (canReport)
                  TertiaryButton(
                    key: ValueKey('postDetail.reportComment.${comment.id}'),
                    label: l10n.feedReportComment,
                    onPressed: () => unawaited(
                      showReportSheet(
                        context,
                        ReportTarget.comment(comment.id),
                      ),
                    ),
                  ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// Text field for a new comment or a reply to the selected top-level
/// comment. A moderation rejection keeps the text for editing.
class CommentComposer extends ConsumerStatefulWidget {
  /// Creates the composer.
  const CommentComposer({super.key, required this.post});

  /// The post.
  final PostCardOut post;

  @override
  ConsumerState<CommentComposer> createState() => _CommentComposerState();
}

class _CommentComposerState extends ConsumerState<CommentComposer> {
  final _controller = TextEditingController();
  bool _sending = false;
  String? _error;

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  Future<void> _send() async {
    final l10n = AppLocalizations.of(context);
    final text = _controller.text.trim();
    if (text.isEmpty || _sending) {
      return;
    }
    final postId = widget.post.id;
    final target = ref.read(replyTargetProvider(postId));
    setState(() {
      _sending = true;
      _error = null;
    });
    try {
      final created = await ref
          .read(postRepositoryProvider)
          .createComment(
            postId,
            CommentCreate(body: text, parentId: target?.id),
          );
      if (!mounted) {
        return;
      }
      _controller.clear();
      final pagerProvider = commentsPagerProvider(postId);
      if (target == null) {
        ref.read(pagerProvider.notifier).append(created);
      } else {
        final expanded = ref.read(expandedThreadsProvider(postId));
        final wasExpanded = expanded.contains(target.id);
        if (wasExpanded) {
          ref.read(repliesProvider(target.id).notifier).add(created);
        } else {
          ref.read(expandedThreadsProvider(postId).notifier).set({
            ...expanded,
            target.id,
          });
        }
        final parent = ref
            .read(pagerProvider)
            .items
            .where((c) => c.id == target.id);
        if (parent.isNotEmpty) {
          ref
              .read(pagerProvider.notifier)
              .updateItem(
                parent.first.withReplyCount((parent.first.replyCount ?? 0) + 1),
              );
        }
        ref.read(replyTargetProvider(postId).notifier).set(null);
      }
      ref.read(postActionsProvider).adjustComments(widget.post.post, 1);
      if (created.status == ContentStatus.held) {
        showAppSnackBar(context, l10n.feedCommentHeld);
      }
    } on Object catch (error) {
      if (!mounted) {
        return;
      }
      setState(() {
        _error = error is ProblemException && error.code == 'invalid_parent'
            ? l10n.feedInvalidParent
            : isGone(error)
            ? l10n.feedPostGone
            : problemMessage(l10n, error);
      });
    } finally {
      if (mounted) {
        setState(() => _sending = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final target = ref.watch(replyTargetProvider(widget.post.id));
    return Material(
      elevation: 3,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(
          CircuifSpacing.lg,
          CircuifSpacing.sm,
          CircuifSpacing.sm,
          CircuifSpacing.sm,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (target != null)
              Row(
                key: const ValueKey('postDetail.replyTarget'),
                children: [
                  Expanded(
                    child: Text(
                      l10n.feedReplyingTo(
                        target.author?.visibleName ?? l10n.coreDeletedUser,
                      ),
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                  ),
                  IconButton(
                    key: const ValueKey('postDetail.cancelReply'),
                    tooltip: l10n.feedCancelReply,
                    onPressed: () => ref
                        .read(replyTargetProvider(widget.post.id).notifier)
                        .set(null),
                    icon: const Icon(Icons.close_rounded),
                  ),
                ],
              ),
            if (_error != null)
              Text(
                _error!,
                key: const ValueKey('postDetail.inputError'),
                style: TextStyle(color: Theme.of(context).colorScheme.error),
              ),
            Row(
              children: [
                Expanded(
                  child: TextField(
                    key: const ValueKey('postDetail.input'),
                    controller: _controller,
                    minLines: 1,
                    maxLines: 4,
                    maxLength: 2000,
                    textInputAction: TextInputAction.newline,
                    decoration: InputDecoration(
                      hintText: target == null
                          ? l10n.feedCommentHint
                          : l10n.feedReplyHint,
                      counterText: '',
                    ),
                  ),
                ),
                IconButton(
                  key: const ValueKey('postDetail.send'),
                  tooltip: l10n.commonSend,
                  onPressed: _sending ? null : () => unawaited(_send()),
                  icon: _sending
                      ? const SizedBox.square(
                          dimension: 20,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Icon(Icons.send_rounded),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
