"""Test data factories, one module per owning module (``tests/factories/<module>.py``).

Factories build valid rows through the modules' public service functions or
plain inserts, on a session supplied by the test (usually the committed-mode
``session`` fixture of ``tests/integration/conftest.py``), and return the
created objects. Each module engineer owns their factory module; tests of one
module may use another module's factories but never its internals.
"""
