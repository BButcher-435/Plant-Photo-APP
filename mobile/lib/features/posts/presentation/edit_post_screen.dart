import 'dart:async';

import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/posts_providers.dart';
import 'package:circuif/features/posts/presentation/compose_post_screen.dart';
import 'package:circuif/features/posts/presentation/post_state.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Edit the text and visibility of an own note or photo post
/// (`PATCH /posts/{post_id}` with the changed fields only).
class EditPostScreen extends ConsumerWidget {
  /// Creates the screen; [initial] is the route `extra`.
  const EditPostScreen({super.key, required this.postId, this.initial});

  /// The post.
  final String postId;

  /// The post as the opening screen knew it.
  final PostCardOut? initial;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final start = initial;
    if (start != null) {
      return _EditPostForm(card: start);
    }
    final detail = ref.watch(postDetailProvider(postId));
    return detail.when(
      data: (card) => _EditPostForm(card: card),
      loading: () => Scaffold(
        appBar: AppBar(title: Text(l10n.feedEditTitle)),
        body: const LoadingView(key: ValueKey('editPost.loading')),
      ),
      error: (error, _) => Scaffold(
        appBar: AppBar(title: Text(l10n.feedEditTitle)),
        body: ErrorView(
          key: const ValueKey('editPost.error'),
          retryKey: const ValueKey('editPost.error.retry'),
          message: problemMessage(l10n, error),
          onRetry: () => ref.invalidate(postDetailProvider(postId)),
        ),
      ),
    );
  }
}

class _EditPostForm extends ConsumerStatefulWidget {
  const _EditPostForm({required this.card});

  final PostCardOut card;

  @override
  ConsumerState<_EditPostForm> createState() => _EditPostFormState();
}

class _EditPostFormState extends ConsumerState<_EditPostForm> {
  late final TextEditingController _body = TextEditingController(
    text: widget.card.post.body ?? '',
  );
  late PostVisibility _visibility =
      widget.card.post.visibility == ContentVisibility.followers
      ? PostVisibility.followers
      : PostVisibility.public;
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _body.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final l10n = AppLocalizations.of(context);
    final post = widget.card.post;
    final text = _body.text.trim();
    final newBody = text.isEmpty ? null : text;
    if (post.kind == PostKind.note && newBody == null) {
      setState(() => _error = l10n.feedComposeNeedText);
      return;
    }
    final oldVisibility = post.visibility == ContentVisibility.followers
        ? PostVisibility.followers
        : PostVisibility.public;
    final update = PostUpdate(
      setBody:
          newBody != (post.body?.trim().isEmpty ?? true ? null : post.body),
      body: newBody,
      visibility: _visibility == oldVisibility ? null : _visibility,
    );
    if (update.isEmpty) {
      showAppSnackBar(context, l10n.feedEditNoChanges);
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final updated = await ref
          .read(postRepositoryProvider)
          .update(post.id, update);
      ref.read(postActionsProvider).updated(updated);
      if (!mounted) {
        return;
      }
      showAppSnackBar(
        context,
        updated.post.isHeld ? l10n.feedHeldInfo : l10n.feedEditSaved,
      );
      context.pop(updated);
    } on Object catch (error) {
      if (mounted) {
        setState(() => _error = problemMessage(l10n, error));
      }
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final isNote = widget.card.post.kind == PostKind.note;
    return Scaffold(
      key: const ValueKey('editPost.screen'),
      appBar: AppBar(title: Text(l10n.feedEditTitle)),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(CircuifSpacing.lg),
          children: [
            TextField(
              key: const ValueKey('editPost.body'),
              controller: _body,
              enabled: !_busy,
              minLines: 3,
              maxLines: 10,
              maxLength: maxPostBody,
              decoration: InputDecoration(
                labelText: isNote
                    ? l10n.feedComposeBodyLabel
                    : l10n.feedComposeCaptionLabel,
                alignLabelWithHint: true,
              ),
            ),
            const SizedBox(height: CircuifSpacing.md),
            PostVisibilityPicker(
              value: _visibility,
              onChanged: _busy ? null : (v) => setState(() => _visibility = v),
            ),
            const SizedBox(height: CircuifSpacing.lg),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(bottom: CircuifSpacing.md),
                child: Text(
                  _error!,
                  key: const ValueKey('editPost.error'),
                  style: TextStyle(color: Theme.of(context).colorScheme.error),
                ),
              ),
            PrimaryButton(
              key: const ValueKey('editPost.save'),
              label: l10n.commonSave,
              isLoading: _busy,
              expand: true,
              onPressed: _busy ? null : () => unawaited(_save()),
            ),
          ],
        ),
      ),
    );
  }
}
