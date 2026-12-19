import 'dart:async';
import 'dart:io';

import 'package:circuif/core/api/api_exception.dart';
import 'package:circuif/core/core_providers.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/core/media/temporary_files.dart';
import 'package:circuif/core/models/enums.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/features/posts/domain/post_models.dart';
import 'package:circuif/features/posts/posts_providers.dart';
import 'package:circuif/features/posts/presentation/post_state.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

/// Largest number of photos of a photo post.
const int maxPostPhotos = 4;

/// Longest post text.
const int maxPostBody = 5000;

/// Visibility choice of the compose and edit screens.
class PostVisibilityPicker extends StatelessWidget {
  /// Creates the picker.
  const PostVisibilityPicker({
    super.key,
    required this.value,
    required this.onChanged,
  });

  /// Current choice.
  final PostVisibility value;

  /// Called with a new choice; `null` disables the picker.
  final ValueChanged<PostVisibility>? onChanged;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      spacing: CircuifSpacing.xs,
      children: [
        Text(
          l10n.feedComposeVisibility,
          style: Theme.of(context).textTheme.titleSmall,
        ),
        SegmentedButton<PostVisibility>(
          key: const ValueKey('compose.visibility'),
          segments: [
            ButtonSegment(
              value: PostVisibility.public,
              label: Text(l10n.coreVisibilityPublic),
              icon: const Icon(Icons.public_rounded),
            ),
            ButtonSegment(
              value: PostVisibility.followers,
              label: Text(l10n.coreVisibilityFollowers),
              icon: const Icon(Icons.group_rounded),
            ),
          ],
          selected: {value},
          onSelectionChanged: onChanged == null
              ? null
              : (selection) => onChanged!(selection.first),
        ),
      ],
    );
  }
}

/// Create a note or a photo post (1-4 photos from the gallery, uploads with
/// purpose `post`). Uploaded media ids are kept, so a failed `POST /posts`
/// is retried with the same photo list (the server answers the same post).
class ComposePostScreen extends ConsumerStatefulWidget {
  /// Creates the screen.
  const ComposePostScreen({super.key});

  @override
  ConsumerState<ComposePostScreen> createState() => _ComposePostScreenState();
}

class _ComposePostScreenState extends ConsumerState<ComposePostScreen> {
  final _body = TextEditingController();
  PostKind _kind = PostKind.note;
  PostVisibility _visibility = PostVisibility.public;
  final List<File> _photos = [];
  List<String>? _mediaIds;
  bool _busy = false;
  int? _uploaded;
  String? _error;
  late final TemporaryFiles _temporaryFiles;

  @override
  void initState() {
    super.initState();
    _temporaryFiles = ref.read(temporaryFilesProvider);
  }

  @override
  void dispose() {
    _body.dispose();
    // The picked photos are temporary copies (EXIF included).
    unawaited(_temporaryFiles.delete(_photos));
    super.dispose();
  }

  Future<void> _addPhoto() async {
    if (_photos.length >= maxPostPhotos) {
      return;
    }
    try {
      final file = await ref.read(galleryPickerProvider).pick();
      if (file == null || !mounted) {
        return;
      }
      setState(() {
        _photos.add(file);
        _mediaIds = null;
      });
    } on Object catch (error) {
      if (mounted) {
        setState(
          () => _error = problemMessage(AppLocalizations.of(context), error),
        );
      }
    }
  }

  Future<List<String>> _upload() async {
    final existing = _mediaIds;
    if (existing != null) {
      return existing;
    }
    final reencoder = ref.read(imageReencoderProvider);
    final uploader = ref.read(mediaUploaderProvider);
    final ids = <String>[];
    setState(() => _uploaded = 0);
    for (final photo in _photos) {
      final file = await reencoder.prepare(photo);
      try {
        ids.add(await uploader.upload(file, UploadPurpose.post));
      } finally {
        if (file.file.path != photo.path) {
          unawaited(_temporaryFiles.delete([file.file]));
        }
      }
      if (mounted) {
        setState(() => _uploaded = ids.length);
      }
    }
    _mediaIds = ids;
    return ids;
  }

  Future<void> _submit() async {
    final l10n = AppLocalizations.of(context);
    final text = _body.text.trim();
    if (_kind == PostKind.note && text.isEmpty) {
      setState(() => _error = l10n.feedComposeNeedText);
      return;
    }
    if (_kind == PostKind.photo && _photos.isEmpty) {
      setState(() => _error = l10n.feedComposeNeedPhoto);
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      PostCardOut created;
      final repo = ref.read(postRepositoryProvider);
      if (_kind == PostKind.note) {
        created = await repo.create(
          PostCreate.note(body: text, visibility: _visibility),
        );
      } else {
        Future<PostCardOut> send() async => repo.create(
          PostCreate.photo(
            mediaIds: await _upload(),
            body: text.isEmpty ? null : text,
            visibility: _visibility,
          ),
        );
        try {
          created = await send();
        } on ProblemException catch (e) {
          if (e.code != 'media_already_used') {
            rethrow;
          }
          _mediaIds = null;
          created = await send();
        }
      }
      ref.read(postActionsProvider).created(created);
      if (!mounted) {
        return;
      }
      showAppSnackBar(
        context,
        created.post.isHeld ? l10n.feedHeldInfo : l10n.feedComposePublished,
      );
      context.pop(created);
    } on Object catch (error) {
      if (!mounted) {
        return;
      }
      setState(() {
        _error = error is ProblemException && error.code == 'invalid_post'
            ? l10n.feedComposeInvalidPost
            : problemMessage(l10n, error);
      });
    } finally {
      if (mounted) {
        setState(() {
          _busy = false;
          _uploaded = null;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final uploaded = _uploaded;
    return Scaffold(
      key: const ValueKey('compose.screen'),
      appBar: AppBar(title: Text(l10n.feedComposeTitle)),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(CircuifSpacing.lg),
          children: [
            SegmentedButton<PostKind>(
              key: const ValueKey('compose.kind'),
              segments: [
                ButtonSegment(
                  value: PostKind.note,
                  label: Text(l10n.feedComposeNote),
                  icon: const Icon(Icons.notes_rounded),
                ),
                ButtonSegment(
                  value: PostKind.photo,
                  label: Text(l10n.feedComposePhoto),
                  icon: const Icon(Icons.photo_library_outlined),
                ),
              ],
              selected: {_kind},
              onSelectionChanged: _busy
                  ? null
                  : (s) => setState(() {
                      _kind = s.first;
                      _error = null;
                    }),
            ),
            const SizedBox(height: CircuifSpacing.lg),
            if (_kind == PostKind.photo) ...[
              Wrap(
                spacing: CircuifSpacing.sm,
                runSpacing: CircuifSpacing.sm,
                children: [
                  for (final (i, photo) in _photos.indexed)
                    Stack(
                      key: ValueKey('compose.photo.$i'),
                      children: [
                        ClipRRect(
                          borderRadius: CircuifRadii.smAll,
                          child: Image.file(
                            photo,
                            width: 88,
                            height: 110,
                            fit: BoxFit.cover,
                          ),
                        ),
                        Positioned(
                          right: 0,
                          top: 0,
                          child: IconButton.filledTonal(
                            key: ValueKey('compose.removePhoto.$i'),
                            tooltip: l10n.feedComposeRemovePhoto,
                            onPressed: _busy
                                ? null
                                : () {
                                    final removed = _photos[i];
                                    setState(() {
                                      _photos.removeAt(i);
                                      _mediaIds = null;
                                    });
                                    unawaited(
                                      _temporaryFiles.delete([removed]),
                                    );
                                  },
                            icon: const Icon(Icons.close_rounded, size: 16),
                          ),
                        ),
                      ],
                    ),
                  if (_photos.length < maxPostPhotos)
                    SizedBox(
                      width: 88,
                      height: 110,
                      child: OutlinedButton(
                        key: const ValueKey('compose.addPhoto'),
                        onPressed: _busy ? null : () => unawaited(_addPhoto()),
                        child: Semantics(
                          label: l10n.feedComposeAddPhoto,
                          child: const Icon(Icons.add_photo_alternate_outlined),
                        ),
                      ),
                    ),
                ],
              ),
              const SizedBox(height: CircuifSpacing.xs),
              Text(
                l10n.feedComposePhotoLimit,
                style: Theme.of(context).textTheme.bodySmall,
              ),
              const SizedBox(height: CircuifSpacing.lg),
            ],
            TextField(
              key: const ValueKey('compose.body'),
              controller: _body,
              enabled: !_busy,
              minLines: 3,
              maxLines: 10,
              maxLength: maxPostBody,
              decoration: InputDecoration(
                labelText: _kind == PostKind.note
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
                  key: const ValueKey('compose.error'),
                  style: TextStyle(color: Theme.of(context).colorScheme.error),
                ),
              ),
            if (uploaded != null && _kind == PostKind.photo)
              Padding(
                padding: const EdgeInsets.only(bottom: CircuifSpacing.md),
                child: Text(
                  l10n.feedComposeUploading(uploaded, _photos.length),
                  key: const ValueKey('compose.progress'),
                ),
              ),
            PrimaryButton(
              key: const ValueKey('compose.submit'),
              label: l10n.feedComposeSubmit,
              isLoading: _busy,
              expand: true,
              onPressed: _busy ? null : () => unawaited(_submit()),
            ),
          ],
        ),
      ),
    );
  }
}
