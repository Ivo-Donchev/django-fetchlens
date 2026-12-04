from __future__ import annotations

import sys
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db.models import Model

if TYPE_CHECKING:
    from fetchlens.observer import Observer, QueryRecord


@dataclass
class QueryStats:
    sql: str
    count: int
    duration: float


@dataclass
class ModelReport:
    model: type[Model]
    path: str
    via: str
    count: int
    used_bytes: int
    total_bytes: int
    unused_fields: list[str]
    used_fields: list[str]

    @property
    def usage(self) -> float:
        if self.total_bytes == 0:
            return 100.0

        return self.used_bytes / self.total_bytes * 100

    def suggestion(self) -> str | None:
        if not self.unused_fields:
            return None

        name = self.model.__name__
        defer_args = ", ".join(repr(f) for f in self.unused_fields)

        if not self.path:
            target = name
            hint = f".defer({defer_args})"

            if self.used_fields:
                hint += f" or .only({', '.join(repr(f) for f in self.used_fields)})"
        elif self.via == "prefetch_related":
            target = f"{name} (prefetched as '{self.path}')"
            hint = f"Prefetch('{self.path}', queryset={name}.objects.defer({defer_args}))"
        else:
            target = f"{name} (via '{self.path}')"
            hint = f".defer({', '.join(repr(f'{self.path}__{f}') for f in self.unused_fields)})"

        return f"[{target}] Usage is {self.usage:.1f}%. Consider using {hint}"


def build_query_stats(queries: list[QueryRecord]) -> list[QueryStats]:
    grouped: dict[str, list[QueryRecord]] = defaultdict(list)

    for query in queries:
        grouped[query.sql].append(query)

    stats = [
        QueryStats(sql=sql, count=len(records), duration=sum(r.duration for r in records))
        for sql, records in grouped.items()
    ]

    return sorted(stats, key=lambda s: s.count, reverse=True)


def build_model_reports(observer: Observer) -> list[ModelReport]:
    grouped: dict[tuple[type[Model], str, str], list] = defaultdict(list)

    for tracked in observer.tracked:
        key = (tracked.instance._meta.concrete_model, tracked.path, tracked.via)
        grouped[key].append(tracked)

    reports = []

    for (model, path, via), items in grouped.items():
        meta = model._meta
        attname_to_name = {f.attname: f.name for f in meta.concrete_fields}

        used_bytes = 0
        total_bytes = 0
        loaded: set[str] = set()
        accessed: set[str] = set()

        for tracked in items:
            values = tracked.instance.__dict__
            record = tracked.usage

            loaded |= record.loaded
            accessed |= record.accessed

            for attname in record.loaded:
                size = sys.getsizeof(values.get(attname))
                total_bytes += size

                if attname in record.accessed:
                    used_bytes += size

        # The primary key cannot be deferred
        unused = loaded - accessed - {meta.pk.attname}

        reports.append(
            ModelReport(
                model=model,
                path=path,
                via=via,
                count=len(items),
                used_bytes=used_bytes,
                total_bytes=total_bytes,
                unused_fields=sorted(attname_to_name[a] for a in unused),
                used_fields=sorted(attname_to_name[a] for a in accessed),
            )
        )

    return reports


def render_report(observer: Observer) -> str:
    query_stats = build_query_stats(observer.queries)
    model_reports = build_model_reports(observer)

    title = f"fetchlens: {observer.label}" if observer.label else "fetchlens"
    lines = ["", f"=== {title} ".ljust(80, "="), "SQL efficiency:", f"TOTAL QUERIES: {len(observer.queries)}"]

    if query_stats:
        total_ms = sum(s.duration for s in query_stats) * 1000
        lines.append(f"TOTAL TIME: {total_ms:.2f}ms")
        lines.append(
            _table(
                ["Query", "Count", "Time (ms)"],
                [
                    [_truncate(s.sql, observer.max_sql_length), str(s.count), f"{s.duration * 1000:.2f}"]
                    for s in query_stats[: observer.max_queries_shown]
                ],
            )
        )

        duplicated = [s for s in query_stats if s.count > 1]

        if duplicated:
            lines.append(
                f"{len(duplicated)} query(s) executed more than once - "
                "possible N+1, consider select_related / prefetch_related."
            )

    lines += ["", "Memory efficiency:", f"Total count of objects: {sum(r.count for r in model_reports)}"]

    if model_reports:
        lines.append(
            _table(
                ["Model", "Relation", "Objects count", "Usage %", "Unused fields"],
                [
                    [r.model.__name__, r.path or "-", str(r.count), f"{r.usage:.1f}", ", ".join(r.unused_fields) or "-"]
                    for r in model_reports
                ],
            )
        )

        for r in model_reports:
            if r.usage < observer.memory_threshold and (suggestion := r.suggestion()):
                lines.append(suggestion)

    lines.append("=" * 80)

    return "\n".join(lines)


def _truncate(value: str, length: int) -> str:
    value = " ".join(value.split())

    return value if len(value) <= length else value[: length - 3] + "..."


def _table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [max(len(cell) for cell in column) for column in zip(headers, *rows, strict=True)]

    def render_row(cells):
        return "| " + " | ".join(cell.ljust(width) for cell, width in zip(cells, widths, strict=True)) + " |"

    separator = "|" + "|".join("-" * (width + 2) for width in widths) + "|"

    return "\n".join([render_row(headers), separator, *[render_row(row) for row in rows]])
