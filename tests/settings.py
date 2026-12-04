SECRET_KEY = "fetchlens-tests"
DEBUG = True
INSTALLED_APPS = ["django.contrib.contenttypes", "tests.testapp"]
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
USE_TZ = True
