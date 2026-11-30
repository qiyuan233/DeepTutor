"""Per-connection lease for keeping knowledge-base indexes in memory.

A chat page keeps one WebSocket open while the learner is studying. The router
sets :data:`CURRENT_KB_LEASE` to a random lease id when the socket connects;
every RAG retrieval executed by that socket's turns pins its index under the
lease. The cache in :mod:`...llamaindex.storage` skips pinned entries when it
prunes or evicts, and the router releases the lease when the socket closes so
the index is dropped with the page instead of lingering for the idle timeout.
"""

from __future__ import annotations

from contextvars import ContextVar

CURRENT_KB_LEASE: ContextVar[str | None] = ContextVar(
    "deeptutor_kb_lease", default=None
)


def current_kb_lease() -> str | None:
    """Return the lease id for the current task, if any."""
    return CURRENT_KB_LEASE.get()


__all__ = ["CURRENT_KB_LEASE", "current_kb_lease"]
