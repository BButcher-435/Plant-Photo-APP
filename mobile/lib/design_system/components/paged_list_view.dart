import 'dart:async';

import 'package:circuif/core/connectivity/connectivity_providers.dart';
import 'package:circuif/core/connectivity/offline_banner_scope.dart';
import 'package:circuif/core/l10n/problem_messages.dart';
import 'package:circuif/design_system/components/cursor_pager.dart';
import 'package:circuif/design_system/components/states.dart';
import 'package:circuif/design_system/tokens.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

/// Turns a load error into a Turkish message for the list's error states.
typedef ErrorMessageBuilder = String Function(
  BuildContext context,
  Object error,
);

/// Infinite list bound to a [CursorPager] provider (TASK.md 6.3,
/// DESIGN_SYSTEM.md 7.12).
///
/// - first load: [LoadingView] keyed `'<keyPrefix>.loading'`,
/// - first-load error: [ErrorView] keyed `'<keyPrefix>.error'` with retry
///   `'<keyPrefix>.error.retry'`,
/// - empty: [empty] (pull to refresh still works),
/// - next page when an item within 3 of the end is built; footer spinner
///   `'<keyPrefix>.loadingMore'` or [InlineErrorRow] with retry
///   `'<keyPrefix>.loadMore.retry'`,
/// - pull to refresh; a failed refresh keeps the items and shows
///   [OfflineBanner] (unless the home shell already shows it),
/// - when the device comes back online, a visible list reloads page 1.
///
/// [header] is shown above the items (also in the empty state).
/// [unavailable] may replace the first-load [ErrorView] for an error that
/// means the list is not viewable (a neutral state without a retry button,
/// pull to refresh asks again); with [CursorPager.isUnavailable] it also
/// replaces items loaded before.
/// [retryLocked] disables the retry buttons while a 429 wait runs;
/// [refreshErrorBanner] may replace [OfflineBanner] for a failed refresh.
class PagedListView<T> extends ConsumerWidget {
  /// Creates the list.
  const PagedListView({
    super.key,
    required this.provider,
    required this.itemBuilder,
    required this.keyPrefix,
    this.empty,
    this.header,
    this.separator = const SizedBox(height: CircuifSpacing.md),
    this.padding = const EdgeInsets.symmetric(vertical: CircuifSpacing.md),
    this.errorMessage,
    this.reverse = false,
    this.retryLocked = false,
    this.refreshErrorBanner,
    this.unavailable,
  });

  /// The pager provider of this list.
  final NotifierProvider<CursorPager<T>, PagedState<T>> provider;

  /// Builds one item.
  final Widget Function(BuildContext context, T item) itemBuilder;

  /// Screen prefix for widget keys (SCREENS.md 0.3), e.g. `'feed'`.
  final String keyPrefix;

  /// Shown when the loaded list is empty; defaults to [EmptyView].
  final Widget? empty;

  /// Optional widget above the items.
  final Widget? header;

  /// Space between items.
  final Widget separator;

  /// List padding.
  final EdgeInsetsGeometry padding;

  /// Error text; defaults to `problemMessage` of the core layer for the
  /// first load and to "Devamı yüklenemedi." for the next-page row.
  final ErrorMessageBuilder? errorMessage;

  /// Builds from the bottom (chat history, newest first).
  final bool reverse;

  /// Disables the retry buttons (a rate-limit wait is running).
  final bool retryLocked;

  /// The banner above the kept items after a failed refresh; `null` from
  /// the builder (or no builder) shows [OfflineBanner].
  final Widget? Function(BuildContext context, Object error)?
  refreshErrorBanner;

  /// The neutral state shown instead of the first-load [ErrorView] when it
  /// returns a widget for the error; `null` keeps the [ErrorView].
  final Widget? Function(BuildContext context, Object error)? unavailable;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(provider);
    final pager = ref.read(provider.notifier);
    final l10n = AppLocalizations.of(context);
    // Back online: a list on screen reloads page 1 (hidden tabs and covered
    // routes do not; their tickers are off).
    final visible = TickerMode.valuesOf(context).enabled;
    ref.listen<bool>(onlineProvider, (previous, online) {
      final current = ref.read(provider);
      if (previous == false &&
          online &&
          visible &&
          (current.hasLoaded || current.firstError != null)) {
        unawaited(pager.refresh());
      }
    });
    String messageFor(Object error) =>
        errorMessage?.call(context, error) ?? problemMessage(l10n, error);

    if (!state.hasLoaded && state.firstError == null) {
      return LoadingView(key: ValueKey('$keyPrefix.loading'));
    }
    if (!state.hasLoaded) {
      final neutral = unavailable?.call(context, state.firstError!);
      if (neutral != null) {
        return RefreshIndicator(
          onRefresh: pager.retry,
          child: ListView(
            key: ValueKey('$keyPrefix.unavailable.list'),
            physics: const AlwaysScrollableScrollPhysics(),
            padding: padding,
            children: [neutral],
          ),
        );
      }
      return ErrorView(
        key: ValueKey('$keyPrefix.error'),
        retryKey: ValueKey('$keyPrefix.error.retry'),
        message: messageFor(state.firstError!),
        onRetry: pager.retry,
        retryEnabled: !retryLocked,
      );
    }

    final items = state.items;
    final hasHeader = header != null;
    final footerCount = state.isLoadingMore || state.moreError != null ? 1 : 0;
    final emptyCount = items.isEmpty ? 1 : 0;
    final count = (hasHeader ? 1 : 0) + items.length + emptyCount + footerCount;

    final list = ListView.separated(
      key: ValueKey('$keyPrefix.list'),
      reverse: reverse,
      physics: const AlwaysScrollableScrollPhysics(),
      padding: padding,
      itemCount: count,
      separatorBuilder: (context, index) => separator,
      itemBuilder: (context, index) {
        var i = index;
        if (hasHeader) {
          if (i == 0) {
            return header!;
          }
          i -= 1;
        }
        if (items.isEmpty && i == 0) {
          return empty ?? const EmptyView();
        }
        if (i < items.length) {
          if (i >= items.length - 3 && state.hasMore && !state.isLoadingMore) {
            SchedulerBinding.instance.addPostFrameCallback((_) {
              if (context.mounted) {
                unawaited(pager.loadMore());
              }
            });
          }
          return itemBuilder(context, items[i]);
        }
        if (state.moreError != null) {
          return InlineErrorRow(
            retryKey: ValueKey('$keyPrefix.loadMore.retry'),
            message:
                errorMessage?.call(context, state.moreError!) ??
                l10n.commonErrorLoadMore,
            onRetry: pager.retry,
            retryEnabled: !retryLocked,
          );
        }
        return Padding(
          key: ValueKey('$keyPrefix.loadingMore'),
          padding: const EdgeInsets.all(CircuifSpacing.lg),
          child: Center(
            child: Semantics(
              label: l10n.commonLoadingMore,
              child: const CircularProgressIndicator(),
            ),
          ),
        );
      },
    );

    final refreshable = RefreshIndicator(onRefresh: pager.refresh, child: list);
    final refreshError = state.refreshError;
    if (refreshError == null) {
      return refreshable;
    }
    final banner = refreshErrorBanner?.call(context, refreshError);
    if (banner == null && OfflineBannerScope.showingOf(context)) {
      return refreshable;
    }
    return Column(
      children: [
        banner ?? const OfflineBanner(),
        Expanded(child: refreshable),
      ],
    );
  }
}
