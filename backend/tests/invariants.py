"""Counter invariants of the social tables, checked at the end of tests that write them.

* :func:`assert_profile_counters_consistent`: every ``user_profiles`` row's
  ``follower_count`` / ``following_count`` equal its accepted follow edges and
  ``post_count`` its posts that are not deleted and ``published`` (all kinds).
* :func:`assert_post_counters_consistent`: every post's ``like_count`` and
  ``bookmark_count`` equal its ``likes`` and ``bookmarks`` rows, and
  ``comment_count`` the comments that count (published and live, whose
  parent, if any, is published and live).

Both compare in SQL and report the differing rows (ids and numbers only).
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

_PROFILE_MISMATCHES = sa.text(
    """
    SELECT profile.user_id, profile.follower_count, profile.following_count, profile.post_count,
           (SELECT count(*) FROM follows
             WHERE follows.followee_id = profile.user_id AND follows.status = 'accepted'),
           (SELECT count(*) FROM follows
             WHERE follows.follower_id = profile.user_id AND follows.status = 'accepted'),
           (SELECT count(*) FROM posts
             WHERE posts.author_id = profile.user_id
               AND posts.deleted_at IS NULL AND posts.status = 'published')
    FROM user_profiles AS profile
    """
)

_POST_MISMATCHES = sa.text(
    """
    SELECT post.id, post.like_count, post.bookmark_count, post.comment_count,
           (SELECT count(*) FROM likes WHERE likes.post_id = post.id),
           (SELECT count(*) FROM bookmarks WHERE bookmarks.post_id = post.id),
           (SELECT count(*) FROM comments AS comment
              LEFT JOIN comments AS parent ON parent.id = comment.parent_id
             WHERE comment.post_id = post.id
               AND comment.deleted_at IS NULL AND comment.status = 'published'
               AND (comment.parent_id IS NULL
                    OR (parent.deleted_at IS NULL AND parent.status = 'published')))
    FROM posts AS post
    """
)


async def assert_profile_counters_consistent(session: AsyncSession) -> None:
    """Fail if a profile's follower, following or post counter differs from the source rows."""
    problems = [
        f"user {row[0]}: followers {row[1]} != {row[4]}, following {row[2]} != {row[5]}, "
        f"posts {row[3]} != {row[6]}"
        for row in await session.execute(_PROFILE_MISMATCHES)
        if (row[1], row[2], row[3]) != (row[4], row[5], row[6])
    ]
    if problems:
        raise AssertionError("inconsistent profile counters:\n" + "\n".join(problems))


async def assert_post_counters_consistent(session: AsyncSession) -> None:
    """Fail if a post's like, bookmark or comment counter differs from the source rows."""
    problems = [
        f"post {row[0]}: likes {row[1]} != {row[4]}, bookmarks {row[2]} != {row[5]}, "
        f"comments {row[3]} != {row[6]}"
        for row in await session.execute(_POST_MISMATCHES)
        if (row[1], row[2], row[3]) != (row[4], row[5], row[6])
    ]
    if problems:
        raise AssertionError("inconsistent post counters:\n" + "\n".join(problems))
