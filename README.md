# django-fetchlens

Spot **N+1 queries** and **over-fetched model fields** in your Django views.

`fetchlens` watches a block of code and tells you:

- which SQL queries ran, how many times, and how long they took (repeated queries are a sign of N+1),
- which model fields were loaded from the database but never read, with a ready-made `.defer(...)` / `.only(...)` / `Prefetch(...)` suggestion.

```
=== fetchlens: UserListApi =====================================================
SQL efficiency:
TOTAL QUERIES: 2
TOTAL TIME: 1.84ms
| Query                                                          | Count | Time (ms) |
|----------------------------------------------------------------|-------|-----------|
| SELECT "users_baseuser"."id", "users_baseuser"."password", ... | 1     | 1.21      |
| SELECT COUNT(*) AS "__count" FROM "users_baseuser"             | 1     | 0.63      |

Memory efficiency:
Total count of objects: 100
| Model    | Relation | Objects count | Usage % | Unused fields                              |
|----------|----------|---------------|---------|--------------------------------------------|
| BaseUser | -        | 100           | 14.2    | created_at, jwt_key, last_login, password  |
[BaseUser] Usage is 14.2%. Consider using .defer('created_at', 'jwt_key', 'last_login', 'password') or .only('email', 'id', 'is_admin')
================================================================================
```

## Motivation

When optimizing Django performance, three common bottlenecks show up repeatedly:

- **The N+1 problem:** Usually solved with `select_related()` or `prefetch_related()`. For spotting it, [django-debug-toolbar](https://github.com/django-commons/django-debug-toolbar) is already the gold standard.
- **Large result sets:** Usually obvious when you have thousands or millions of rows, and addressed with `values()`, `values_list()`, or `iterator()`.
- **Over-fetching model fields:** Loading columns you never read wastes memory and bandwidth, and it is usually quick to fix with `.only()` or `.defer()`. The catch is that unused fields are hard to spot by eye - especially in serializers and template loops.

**TL;DR:** `django-fetchlens` focuses on finding unused model fields and wasted memory in real code paths without forcing you to guess which attributes were actually accessed.
## Installation

```bash
pip install django-fetchlens
```

No `INSTALLED_APPS` entry is needed.

## Usage

Wrap the code you want to inspect in `observe()` and pass the objects you want field usage tracked for through `track()`:

```python
import fetchlens


class UserListApi(APIView):
    def get(self, request):
        users = user_list()

        with fetchlens.observe("UserListApi"):
            data = self.OutputSerializer(fetchlens.track(users), many=True).data

        return Response(data)
```

`observe()` also works as a decorator:

```python
@fetchlens.observe("UserListApi")
def get(self, request): ...
```

### What `track()` accepts

- a `QuerySet`: it is evaluated (prefetches included) and returned as the same `QuerySet`,
- a model instance,
- any iterable of model instances: returned as a list.

Objects loaded through `select_related()` and `prefetch_related()` are tracked too and reported under their relation path (for example, `author` or `books__tags`).

Outside of an `observe()` block, `track()` does nothing and returns its argument unchanged. That makes it safe to leave in code.

### Things to keep in mind

- **Serialize inside the block.** Field usage is only recorded while `observe()` is active. If the response is rendered after the block exits, the fields read there are not counted.
- **`track()` evaluates querysets.** If you pass a queryset that is paginated later, the whole queryset is loaded. Track the paginated page instead.
- **Usage % is approximate.** It compares `sys.getsizeof()` of the field values that were read against all loaded values. Treat it as a hint, not an exact measurement.
- **It is a development tool.** It is enabled only when `DEBUG = True` by default. Tracked instances have their class swapped to an unregistered subclass of their model, which adds overhead to every attribute access.
- **One observer per call when used as a decorator in threaded servers.** A decorated function shares a single `Observer`. Use the context manager form if the view can run concurrently in threads.

## Configuration

All settings are optional. Each can also be passed to `observe()` as a keyword argument.

| Setting                       | `observe()` kwarg   | Default            | Description                                                     |
|-------------------------------|---------------------|--------------------|-----------------------------------------------------------------|
| `FETCHLENS_ENABLED`           | `enabled`           | `settings.DEBUG`   | Turn reporting on or off.                                       |
| `FETCHLENS_MEMORY_THRESHOLD`  | `memory_threshold`  | `20`               | Show a suggestion when field usage % is below this value.       |
| `FETCHLENS_OUTPUT`            | `output`            | print to stderr    | Callable that receives the report string, e.g. `logger.warning`. |
| `FETCHLENS_MAX_QUERIES_SHOWN` | `max_queries_shown` | `10`               | Number of distinct queries listed in the report.                |
| `FETCHLENS_MAX_SQL_LENGTH`    | `max_sql_length`    | `100`              | Truncate SQL in the report to this many characters.             |

## Programmatic access

The observer returned by the context manager exposes the raw data, which is useful in tests:

```python
with fetchlens.observe(output=lambda report: None) as observer:
    data = OutputSerializer(fetchlens.track(qs), many=True).data

assert len(observer.queries) <= 2

for report in observer.model_reports():
    assert report.usage > 50, report.suggestion()
```

## Development

```bash
pip install -e ".[test]"
pytest
```

## License

MIT
