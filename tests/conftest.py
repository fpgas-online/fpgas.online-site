import pytest
from django.core.cache import caches


@pytest.fixture(autouse=True)
def _in_memory_channel_layer(settings):
    settings.CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
    settings.ALLOWED_HOSTS = ["*"]
    settings.SECRET_KEY = "test-not-secret"
    # a site's local_settings.py always has these two
    settings.DOMAIN_NAME = "welland.fpgas.online"
    settings.PI_PW = "cGFzc3dvcmQ="
    # welland's has this one too; a site without the Tiny Tapeout pages keeps the default, ""
    settings.TTSITE_HOST = "tinytapeout.fpgas.online"
    # the words are welland's, the addresses nobody's
    settings.SITE_PLACE, settings.SITE_PLACE_SHORT = "Welland, South Australia", "Welland"
    settings.SITE_CONTACT_EMAILS = ["one@example.org", "two@example.org"]


@pytest.fixture(autouse=True)
def _in_memory_poe_rate_limit(settings):
    """The PoE rate limit's cache and ttsite's library load lock are redis in production (pib/settings.py);
    the tests run in one process with no redis (CI has none), so local memory holds them."""
    locmem = "django.core.cache.backends.locmem.LocMemCache"
    settings.CACHES = {**settings.CACHES, "poe": {"BACKEND": locmem, "LOCATION": "poe"},
                       "ttsite": {"BACKEND": locmem, "LOCATION": "ttsite"}}  # fmt: skip


@pytest.fixture(autouse=True)
def _clear_cache(_in_memory_poe_rate_limit):
    for alias in ("default", "poe", "ttsite"):
        caches[alias].clear()
    yield
    for alias in ("default", "poe", "ttsite"):
        caches[alias].clear()


@pytest.fixture(autouse=True)
def _no_github(monkeypatch):
    """The management index asks the public GitHub API for the newest browser test; no test reaches it. A test that
    wants an answer replaces `management.e2e.requests.get`."""
    import requests

    def blocked(*args, **kwargs):
        raise requests.ConnectionError("tests do not reach the network")

    monkeypatch.setattr("management.e2e.requests.get", blocked)


@pytest.fixture(autouse=True)
def _no_recovery_worker(monkeypatch):
    """Without the consumer's worker (fleet.recovery.Worker) a site power cycle runs where it is decided; a test that
    starts one (tests/test_fleet_recovery_worker.py, or manage.py fleet_consumer) has it stopped at its end."""
    from fleet import recovery

    monkeypatch.setattr(recovery, "_worker", None)
    monkeypatch.setattr(recovery, "_pending", set())
    yield
    if recovery._worker is not None:
        recovery._worker.stop()
        recovery._worker.thread.join(10)
