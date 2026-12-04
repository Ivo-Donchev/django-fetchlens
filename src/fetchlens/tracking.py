"""
Per-instance field access tracking.

Tracked instances get their `__class__` swapped to a dynamically created
subclass of their model, which records access to loaded concrete fields.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.db.models import Model
from django.db.models.base import ModelBase

# Key under which the per-instance usage record is stored in `instance.__dict__`
USAGE_ATTR = "_fetchlens_usage"


@dataclass
class InstanceUsage:
    # Attnames of concrete fields loaded from the DB (i.e. not deferred)
    loaded: frozenset[str]
    accessed: set[str] = field(default_factory=set)
    active: bool = True


class FieldUsageTrackingMixin:
    def __getattribute__(self, name):
        record = object.__getattribute__(self, "__dict__").get(USAGE_ATTR)

        if record is not None and record.active and name in record.loaded:
            record.accessed.add(name)

        return super().__getattribute__(name)


_tracking_classes: dict[type[Model], type[Model]] = {}


def get_tracking_class(model: type[Model]) -> type[Model]:
    """
    Builds (and caches) a subclass of `model` that tracks field access.

    `type.__new__` is called directly instead of going through `ModelBase.__new__`,
    so Django does NOT treat this as a new model: no app registry entry,
    no multi-table inheritance, no migrations. `_meta` and managers are inherited
    from `model` and `isinstance(obj, model)` still holds.
    """
    if model not in _tracking_classes:
        _tracking_classes[model] = type.__new__(
            ModelBase,
            model.__name__,
            (FieldUsageTrackingMixin, model),
            {"__module__": model.__module__, "__qualname__": model.__qualname__},
        )

    return _tracking_classes[model]


def start_tracking(instance: Model) -> InstanceUsage:
    loaded = frozenset(f.attname for f in instance._meta.concrete_fields if f.attname in instance.__dict__)
    record = InstanceUsage(loaded=loaded)

    instance.__dict__[USAGE_ATTR] = record

    if not isinstance(instance, FieldUsageTrackingMixin):
        instance.__class__ = get_tracking_class(type(instance))

    return record


def iter_related(instance: Model):
    """
    Yields `(name, related_instance, via)` for objects loaded alongside `instance`
    via `select_related` or `prefetch_related`.
    """
    for name, related in instance._state.fields_cache.items():
        if isinstance(related, Model):
            yield name, related, "select_related"

    prefetched = instance.__dict__.get("_prefetched_objects_cache") or {}

    for name, related_qs in prefetched.items():
        for related in getattr(related_qs, "_result_cache", None) or []:
            if isinstance(related, Model):
                yield name, related, "prefetch_related"
