"""Social API: posts, comments, likes, bookmarks, saved items, follows, blocks, profiles.

Routes (Phase 4 section 7; prefix-less, tags ``social``), in internal
sub-routers included here:

* :mod:`app.modules.social.api_posts` - ``POST /posts``,
  ``GET|PATCH|DELETE /posts/{post_id}``, ``GET /users/{user_id}/posts``,
  ``PUT|DELETE /posts/{post_id}/like``, ``PUT|DELETE /posts/{post_id}/bookmark``,
  ``PUT|DELETE|GET /species/{species_id}/bookmark``, ``GET /me/saved``,
  ``DELETE /me/saved/{bookmark_id}``;
* :mod:`app.modules.social.api_comments` - ``GET|POST /posts/{post_id}/comments``,
  ``GET /comments/{comment_id}/replies``, ``DELETE /comments/{comment_id}``;
* :mod:`app.modules.social.api_graph` - ``GET /users/lookup`` (declared before
  ``/users/{user_id}``), ``GET /users/{user_id}``,
  ``PUT|DELETE /users/{user_id}/follow``, ``GET /me/follow-requests``,
  ``POST /me/follow-requests/{user_id}/accept|decline``,
  ``DELETE /me/followers/{user_id}``, ``GET /users/{user_id}/followers``,
  ``GET /users/{user_id}/following``, ``PUT|DELETE /users/{user_id}/block``,
  ``GET /me/blocks``.

Writes are limited per user (``social-*`` limiters, 429 with
``Retry-After``); public reads share the public read limit. Something the
caller may not see answers 404 with a stable code, never 403. The object is
mounted by ``app.api.router``.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.modules.social import api_comments, api_graph, api_posts

router = APIRouter(tags=["social"])
router.include_router(api_graph.router)
router.include_router(api_posts.router)
router.include_router(api_comments.router)
