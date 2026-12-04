from __future__ import annotations

import sys
import time
from collections.abc import Callable, Iterable
from contextlib import ContextDecorator, ExitStack
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any, TypeVar

from django.conf import settings
from django.db import connections
from django.db.models import Model, QuerySet

from fetchlens.report import ModelReport, build_model_reports, render_report
from fetchlens.tracking import InstanceUsage, iter_related, start_tracking

_active_observer: ContextVar[Observer | None] = ContextVar("fetchlens_active_observer", default=None)

T = TypeVar("T")


@dataclass
class QueryRecord:
    sql: str
    duration: float


@dataclass
class TrackedInstance:
    instance: Model
    usage: InstanceUsage
    path: str
    via: str


def _default_output(report: str) -> None:
    print(report, file=sys.stderr)


def _setting(name: str, default: Any) -> Any:
    return getattr(settings, f"FETCHLENS_{name}", default)


class Observer(ContextDecorator):
    """
    Captures SQL queries and field usage of tracked model instances,
    and prints a report on exit.

    Can be used as a context manager or as a decorator.
    """

    def __init__(
        self,
        label: str = "",
        *,
        enabled: bool | None = None,
        memory_threshold: float | None = None,
        output: Callable[[str], Any] | None = None,
        max_queries_shown: int | None = None,
        max_sql_length: int | None = None,
    ):
        self.label = label
        self._enabled = enabled
        self.memory_threshold = memory_threshold if memory_threshold is not None else _setting("MEMORY_THRESHOLD", 20)
        self.output = output or _setting("OUTPUT", None) or _default_output
        self.max_queries_shown = max_queries_shown or _setting("MAX_QUERIES_SHOWN", 10)
        self.max_sql_length = max_sql_length or _setting("MAX_SQL_LENGTH", 100)

        self._reset()

    @property
    def enabled(self) -> bool:
        if self._enabled is not None:
            return self._enabled

        return bool(_setting("ENABLED", settings.DEBUG))

    def _reset(self) -> None:
        self.queries: list[QueryRecord] = []
        self.tracked: list[TrackedInstance] = []
        self._tracked_ids: set[int] = set()
        self._exit_stack: ExitStack | None = None
        self._token: Token | None = None

    # Context manager

    def __enter__(self) -> Observer:
        self._reset()

        if not self.enabled:
            return self

        self._exit_stack = ExitStack()

        for connection in connections.all():
            self._exit_stack.enter_context(connection.execute_wrapper(self._record_query))

        self._token = _active_observer.set(self)

        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if self._token is None:
            return False

        _active_observer.reset(self._token)
        self._exit_stack.close()
        self._token = None

        for tracked in self.tracked:
            tracked.usage.active = False

        self.output(self.render_report())

        # Never swallow exceptions
        return False

    # SQL

    def _record_query(self, execute, sql, params, many, context):
        start = time.monotonic()

        try:
            return execute(sql, params, many, context)
        finally:
            # `sql` is the parametrized template, so identical queries with
            # different params are grouped together, which makes N+1s visible.
            self.queries.append(QueryRecord(sql=sql, duration=time.monotonic() - start))

    # Field usage

    def track_instance(self, instance: Model, path: str = "", via: str = "") -> None:
        if id(instance) in self._tracked_ids:
            return

        self._tracked_ids.add(id(instance))
        self.tracked.append(TrackedInstance(instance=instance, usage=start_tracking(instance), path=path, via=via))

        prefix = f"{path}__" if path else ""

        for name, related, related_via in iter_related(instance):
            self.track_instance(related, f"{prefix}{name}", related_via)

    # Reporting

    def model_reports(self) -> list[ModelReport]:
        return build_model_reports(self)

    def render_report(self) -> str:
        return render_report(self)


def observe(label: str = "", **kwargs) -> Observer:
    """
    Observe SQL queries and field usage within a block or a function.

        with fetchlens.observe():
            data = Serializer(fetchlens.track(qs), many=True).data

        @fetchlens.observe("UserListApi")
        def get(self, request): ...

    Enabled by default only when `settings.DEBUG` is True.
    Override with `FETCHLENS_ENABLED` or `observe(enabled=...)`.
    """
    return Observer(label, **kwargs)


def track(data: T) -> T:
    """
    Marks model instances for field usage tracking by the active `observe()` block.

    Accepts a QuerySet, a model instance or an iterable of model instances.
    QuerySets are evaluated (including prefetches) and returned as-is.

    Outside of an `observe()` block, this is a no-op that returns `data` unchanged.
    """
    observer = _active_observer.get()

    if observer is None:
        return data

    instances: Iterable[Any]

    if isinstance(data, QuerySet):
        data._fetch_all()
        instances = data._result_cache
    elif isinstance(data, Model):
        instances = [data]
    else:
        data = list(data)  # type: ignore[assignment]
        instances = data  # type: ignore[assignment]

    for instance in instances:
        # `.values()` / `.values_list()` yield dicts / tuples - nothing to track
        if isinstance(instance, Model):
            observer.track_instance(instance)

    return data
