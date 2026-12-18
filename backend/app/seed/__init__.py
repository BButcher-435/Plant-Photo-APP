"""Idempotent demo data for development (``python -m app.cli seed``, ``make seed``).

:mod:`app.seed.data` holds the literal Turkish nature world, :mod:`app.seed.images`
draws its photos procedurally, :mod:`app.seed.runner` builds it through the
real HTTP API in process and :mod:`app.seed.lookup` finds what already exists
by natural keys (read-only SQL), so a second run writes nothing.
"""
