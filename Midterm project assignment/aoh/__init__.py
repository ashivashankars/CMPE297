"""aoh: a minimal always-on agent harness.

The five pieces, one module each:

    inbox        store.py      (events table)  everything that wakes the agent
    timers       timers.py     (timers table)  the agent waking itself up later
    memory       memory.py     (markdown files) what survives between sessions
    permissions  permissions.py (policy + approvals table) what the agent may do
    outbox       store.py      (outbox table)  everything the agent says to you

The brain is pluggable (backends/): Claude Agent SDK, any coding CLI, or an
offline scripted brain for tests and demos. worker.py glues it all together.
"""
__version__ = "1.0.0"
