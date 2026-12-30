"""Process-wide graceful shutdown coordination for background loops and SSE streams."""

import threading

SHUTDOWN_EVENT = threading.Event()


def is_shutting_down() -> bool:
    """Return True once a graceful shutdown (Ctrl+C / SIGTERM) has been requested."""
    return SHUTDOWN_EVENT.is_set()


def request_shutdown() -> None:
    """Signal all SSE streams, streaming generators, and background loops to stop."""
    SHUTDOWN_EVENT.set()


def reset_shutdown() -> None:
    """Clear the shutdown event (intended for test isolation)."""
    SHUTDOWN_EVENT.clear()
