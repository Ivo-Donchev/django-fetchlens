import pytest
from django.apps import apps
from django.db.models import Prefetch
from django.test import override_settings

import fetchlens
from tests.testapp.models import Author, Book, Tag

pytestmark = pytest.mark.django_db


@pytest.fixture
def books():
    author = Author.objects.create(name="Author", bio="x" * 1000)
    tag = Tag.objects.create(name="tag", description="y" * 1000)

    result = []

    for i in range(3):
        book = Book.objects.create(title=f"Book {i}", summary="z" * 1000, author=author)
        book.tags.add(tag)
        result.append(book)

    return result


@pytest.fixture(autouse=True)
def enable_fetchlens(settings):
    # The Django test runner forces DEBUG = False, which disables fetchlens by default
    settings.FETCHLENS_ENABLED = True


@pytest.fixture
def output():
    return []


def _reports(observer):
    return {(r.model, r.path): r for r in observer.model_reports()}


def test_track_is_noop_outside_observe(books):
    qs = Book.objects.all()

    assert fetchlens.track(qs) is qs
    assert qs._result_cache is None


def test_reports_unused_fields_and_suggests_defer(books, output):
    with fetchlens.observe(output=output.append, memory_threshold=100) as observer:
        for book in fetchlens.track(Book.objects.all()):
            book.title

    report = _reports(observer)[(Book, "")]

    assert report.count == 3
    assert report.used_fields == ["title"]
    assert report.unused_fields == ["author", "published", "summary"]
    assert report.usage < 20

    assert "TOTAL QUERIES: 1" in output[0]
    assert ".defer('author', 'published', 'summary')" in output[0]
    assert ".only('title')" in output[0]


def test_tracks_select_related_and_prefetch_related(books, output):
    qs = Book.objects.select_related("author").prefetch_related("tags")

    with fetchlens.observe(output=output.append, memory_threshold=100) as observer:
        for book in fetchlens.track(qs):
            book.author.name
            [tag.name for tag in book.tags.all()]

    reports = _reports(observer)

    assert reports[(Author, "author")].unused_fields == ["bio"]
    assert reports[(Tag, "tags")].unused_fields == ["description"]
    assert len(observer.queries) == 2

    assert ".defer('author__bio')" in output[0]
    assert "Prefetch('tags', queryset=Tag.objects.defer('description'))" in output[0]


def test_nested_prefetch_path(books, output):
    qs = Author.objects.prefetch_related(Prefetch("books", queryset=Book.objects.select_related("author")))

    with fetchlens.observe(output=output.append) as observer:
        fetchlens.track(qs)

    assert (Book, "books") in _reports(observer)


def test_detects_n_plus_one(books, output):
    with fetchlens.observe(output=output.append) as observer:
        for book in fetchlens.track(Book.objects.all()):
            book.author.name

    assert len(observer.queries) == 4
    assert "possible N+1" in output[0]


def test_access_after_observe_is_not_tracked(books, output):
    with fetchlens.observe(output=output.append) as observer:
        book = fetchlens.track(Book.objects.all())[0]

    book.summary

    assert observer.model_reports()[0].used_fields == []


def test_tracked_instances_behave_like_the_model(books, output):
    with fetchlens.observe(output=output.append):
        book = fetchlens.track(Book.objects.get(pk=books[0].pk))

        assert isinstance(book, Book)
        assert book == books[0]

        book.title = "Changed"
        book.save()

    assert Book.objects.get(pk=book.pk).title == "Changed"
    # The tracking subclass must not be registered as a model
    assert apps.get_model("testapp", "Book") is Book


def test_works_with_values_querysets(books, output):
    with fetchlens.observe(output=output.append) as observer:
        rows = fetchlens.track(Book.objects.values("title"))

    assert len(rows) == 3
    assert observer.tracked == []


@pytest.mark.parametrize("debug, reports", [(True, 1), (False, 0)])
def test_enabled_defaults_to_debug(books, output, settings, debug, reports):
    del settings.FETCHLENS_ENABLED
    settings.DEBUG = debug

    with fetchlens.observe(output=output.append):
        fetchlens.track(Book.objects.all())

    assert len(output) == reports


@override_settings(FETCHLENS_ENABLED=True, DEBUG=False)
def test_enabled_setting_overrides_debug(books, output):
    with fetchlens.observe(output=output.append):
        fetchlens.track(Book.objects.all())

    assert len(output) == 1


def test_works_as_decorator(books, output):
    @fetchlens.observe("my_view", output=output.append)
    def view():
        return [b.title for b in fetchlens.track(Book.objects.all())]

    view()
    view()

    assert len(output) == 2
    assert "fetchlens: my_view" in output[1]
    assert "TOTAL QUERIES: 1" in output[1]


def test_does_not_swallow_exceptions(books, output):
    with pytest.raises(ValueError), fetchlens.observe(output=output.append):
        raise ValueError

    assert len(output) == 1
