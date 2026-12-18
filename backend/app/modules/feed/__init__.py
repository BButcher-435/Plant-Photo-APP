"""Feed module: ranked home and explore timelines over Redis (no tables of its own).

Feed items are ``posts`` (social module). Phase 3 shares every verified
public or followers-only observation as an ``observation`` post
(:mod:`app.modules.feed.consumers`, task ``circuif.fanout.feed``), writes
its metadata and timeline entries to Redis (:mod:`app.modules.feed.timeline`)
and ranks candidates with :class:`~app.modules.feed.scorer.FeedScorer` on
read (:mod:`app.modules.feed.service`, routes in
:mod:`app.modules.feed.router`). PostgreSQL stays authoritative: every page
is checked against it before it is returned.
"""
