import ipaddress
import socket

import pytest
from django.core.cache import caches


class OutsideFetch(AssertionError):
    """A test without @pytest.mark.outside tried to reach another host (site issue 366)."""


# This machine's own host name, read before any test runs (gethostname asks the kernel, not a name server).
OWN_NAME = socket.gethostname().lower()


def is_local(host):
    """Whether a name or address is this machine's own: a test may reach it without the marker. Its own host name is
    one: socket.getfqdn() reverse-looks it up (site issue 376)."""
    if isinstance(host, bytes):
        host = host.decode()
    if host in (None, "", "localhost") or str(host).endswith(".localhost"):
        return True
    if str(host).lower() == OWN_NAME:
        return True
    try:
        return ipaddress.ip_address(str(host).split("%")[0]).is_loopback
    except ValueError:
        return False


def fail_on_outside(tried):
    """Fail a test that tried to reach another host, whatever the code it ran did with the refusal."""
    if tried:
        pytest.fail(f"this test reached for {', '.join(tried)} without @pytest.mark.outside: mark it, so that it runs "
                    "in the outside-links workflow and not in the pull request's test job (site issue 366)",
                    pytrace=False)


@pytest.fixture(autouse=True)
def _no_outside_fetch(request, monkeypatch):
    """Every test without @pytest.mark.outside has name lookups and connections to other hosts refused, and is failed
    at its end if it tried (tests/test_outside_marker.py). A marked test is left alone: it runs only in the
    outside-links workflow.

    What it sees: socket.getaddrinfo (so urllib, requests and asyncio lookups), socket.gethostbyname,
    gethostbyname_ex and gethostbyaddr, and connect/connect_ex of an IPv4 or IPv6 socket (so a connection to an address
    with no lookup).
    What it does not see (site issue 376): UDP sendto, a name bound with `from socket import getaddrinfo` before this
    fixture runs, a raw `_socket.socket`, a subprocess (curl, ping, uv), and anything done at collection or in a
    module- or session-scoped fixture (tests/test_packaging.py's uv build is one: see its wheel_names). A test that
    reaches another host one of these ways is not failed by this fixture."""
    tried = []
    if request.node.get_closest_marker("outside"):
        yield tried
        return
    real_getaddrinfo, real_connect, real_connect_ex = socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex
    real_byname, real_byname_ex, real_byaddr = socket.gethostbyname, socket.gethostbyname_ex, socket.gethostbyaddr

    def refuse(host):
        tried.append(host if not isinstance(host, bytes) else host.decode())
        raise OutsideFetch(f"{host}: tests without @pytest.mark.outside do not reach other hosts (site issue 366)")

    def getaddrinfo(host, *args, **kwargs):
        if not is_local(host):
            refuse(host)
        return real_getaddrinfo(host, *args, **kwargs)

    def byname(real):
        def lookup(host):
            if not is_local(host):
                refuse(host)
            return real(host)
        return lookup

    def checked(real):
        def connect(sock, address):
            if sock.family in (socket.AF_INET, socket.AF_INET6) and not is_local(address[0]):
                refuse(address[0])
            return real(sock, address)
        return connect

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket, "gethostbyname", byname(real_byname))
    monkeypatch.setattr(socket, "gethostbyname_ex", byname(real_byname_ex))
    monkeypatch.setattr(socket, "gethostbyaddr", byname(real_byaddr))
    monkeypatch.setattr(socket.socket, "connect", checked(real_connect))
    monkeypatch.setattr(socket.socket, "connect_ex", checked(real_connect_ex))
    yield tried
    fail_on_outside(tried)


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
