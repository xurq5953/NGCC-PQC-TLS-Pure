"""Share repeated read-only checks within one catalog inspection, never across requests."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps
from typing import Callable, Iterator, ParamSpec, TypeVar

P = ParamSpec("P")
T = TypeVar("T")
_snapshot: ContextVar[dict | None] = ContextVar("tls_inspection", default=None)


def invalidate() -> None:
    """Discard read snapshots after preparing new certificate materials."""
    snapshot = _snapshot.get()
    if snapshot is not None:
        snapshot.clear()


@contextmanager
def inspection() -> Iterator[None]:
    if _snapshot.get() is not None:
        yield
        return
    token = _snapshot.set({})
    try:
        yield
    finally:
        _snapshot.reset(token)


def once_per_inspection(function: Callable[P, T]) -> Callable[P, T]:
    @wraps(function)
    def checked(*args: P.args, **kwargs: P.kwargs) -> T:
        snapshot = _snapshot.get()
        if snapshot is None:
            return function(*args, **kwargs)
        key = (function, args, tuple(sorted(kwargs.items())))
        if key not in snapshot:
            snapshot[key] = function(*args, **kwargs)
        return deepcopy(snapshot[key])

    return checked
