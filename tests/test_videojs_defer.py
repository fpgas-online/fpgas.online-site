"""video.min.js does not block a camera page's first paint, and everything that uses it still finds it (site issue 268).

A ``<script>`` in ``<head>`` with neither ``defer`` nor ``async`` stops the browser building the page until the file has
arrived and run: every page with a camera waited on the 600 KB player that way. With ``defer`` it is fetched while the
page is parsed and run once parsing is done, in document order with the other deferred and module scripts, and before
DOMContentLoaded. video.js still sets up its players itself (``data-setup``), and finds them all in the document.

What this asks of every page with a player:
- the player is loaded once, ``defer``, neither ``async`` (which runs in no fixed order) nor a module, and keeps its
  ``integrity``;
- it is the first of the deferred and module scripts, so those after it (no-picture.js, whep-live.js, board.js) find
  ``videojs`` when they run;
- a script that runs before it (an inline script, or a classic one without ``defer``) and uses ``videojs`` waits for
  DOMContentLoaded, which comes after every deferred script.

The players take their source from data-setup, never a ``<source>`` child (tests/test_hls_source.py): a ``<video>`` with
nothing to select gives Chrome's native HLS nothing to take before the later video.js sets the source itself.

The last check reads text, not code: a script that names ``videojs`` and also ``DOMContentLoaded`` passes, wherever its
call is; and a script that reads a player (``el.player``, ``videojs.getPlayer``) without naming ``videojs`` is not
looked at. The players themselves now exist a little later than before: video.js sets them up from a timer it arms when
it runs, so after the other deferred scripts. Every script of ours reads a player lazily (from DOMContentLoaded, an
event or a click) and copes with none; a new one that reads it at its top level must not rely on it being there.
"""

import pathlib
from html.parser import HTMLParser

import pytest
from django.test import Client
from ttsite.models import Board

from tests.fleet_pis import verified_pi

ROOT = pathlib.Path(__file__).resolve().parent.parent
PLAYER = "videojs/8.4.0/video.min.js"


class Scripts(HTMLParser):
    """Every <script> in document order: its attributes and, for an inline one, its text."""

    def __init__(self):
        super().__init__()
        self.scripts, self._inline = [], None

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.scripts.append({"attrs": dict(attrs), "text": ""})
            self._inline = self.scripts[-1]

    def handle_data(self, data):
        if self._inline is not None:
            self._inline["text"] += data

    def handle_endtag(self, tag):
        if tag == "script":
            self._inline = None


def runs_late(script):
    """Whether the browser runs this script after parsing (deferred classic, or a module without async)."""
    a = script["attrs"]
    return "src" in a and "async" not in a and ("defer" in a or a.get("type") == "module")


def file_of(src):
    """The repository file an external script's address names, by its path below /static/ or the site root."""
    rel = src.split("/static/", 1)[-1].lstrip("/")
    found = [p for p in ROOT.glob(f"*/src/*/static/{rel}")]
    assert len(found) == 1, f"{src}: {found}"
    return found[0]


def check(client, path):
    p = Scripts()
    p.feed(client.get(path).content.decode())
    players = [s for s in p.scripts if s["attrs"].get("src", "").endswith(PLAYER)]
    assert len(players) == 1, f"{path}: the player is loaded {len(players)} times"
    (player,) = players
    a = player["attrs"]
    assert "defer" in a and "async" not in a and a.get("type") in (None, "text/javascript"), (path, a)
    assert a.get("integrity", "").startswith("sha384-"), (path, a)

    late = [s for s in p.scripts if runs_late(s)]
    assert late[0] is player, f"{path}: {late[0]['attrs']['src']} runs before the player"

    for s in p.scripts:
        if runs_late(s):
            continue
        text = s["text"] if "src" not in s["attrs"] else file_of(s["attrs"]["src"]).read_text()
        if "videojs" in text:
            assert "DOMContentLoaded" in text, f"{path}: {s['attrs'].get('src', 'an inline script')} uses videojs " \
                                               "before the deferred player has run"
    return p.scripts


@pytest.fixture
def welland(settings):
    settings.DOMAIN_NAME = "welland.fpgas.online"
    settings.PI_PW = "cGFzc3dvcmQ="  # the board page renders it into the wssh iframe
    return Client(HTTP_HOST="welland.fpgas.online")


@pytest.fixture
def tinytapeout():
    return Client(HTTP_HOST="tinytapeout.fpgas.online")


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/fpgas/pi-sw2-p21.html", "/fpgas/"])
def test_welland_pages_defer_the_player(welland, path):
    verified_pi("pi-sw2-p21", ("tt", "tt-fpga"))
    check(welland, path)


@pytest.mark.django_db
def test_tinytapeout_board_page_defers_the_player(tinytapeout):
    Board.objects.create(slug="tt07", usb_serial="07070707aaaa0007", kind="asic", title="Tiny Tapeout 7")
    verified_pi("pi-sw2-p7", ("tt", "tt-fpga", {"usb_serial": "07070707aaaa0007", "chip": "asic"}))
    scripts = check(tinytapeout, "/board/tt07/")
    # board.js (a module) and whep-live.js use the player; the first runs after it, the second waits for the document
    assert any(s["attrs"].get("src", "").endswith("ttsite/board.js") for s in scripts)


@pytest.mark.django_db
def test_tinytapeout_index_defers_the_player(tinytapeout):
    Board.objects.create(slug="tt07", usb_serial="07070707aaaa0007", kind="asic", title="Tiny Tapeout 7")
    verified_pi("pi-sw2-p7", ("tt", "tt-fpga", {"usb_serial": "07070707aaaa0007", "chip": "asic"}))
    scripts = check(tinytapeout, "/")
    # its inline script starts the thumbnails' players itself, from DOMContentLoaded
    assert any("videojs(v)" in s["text"] for s in scripts)


def test_the_check_sees_a_blocking_player_and_an_early_user():
    """The check fails on what it is for: a blocking player, an async one, one after another deferred script, and an
    inline script that calls videojs while the page is parsed."""
    head = '<script defer src="/static/videojs/8.4.0/video.min.js" integrity="sha384-x"></script>'
    good = head + '<script defer src="/static/js/no-picture.js"></script>'
    bad = [
        '<script src="/static/videojs/8.4.0/video.min.js" integrity="sha384-x"></script>',
        '<script async src="/static/videojs/8.4.0/video.min.js" integrity="sha384-x"></script>',
        '<script defer src="/static/videojs/8.4.0/video.min.js"></script>',
        '<script defer src="/static/js/no-picture.js"></script>' + head,
        head + '<script>videojs(document.querySelector("video"))</script>',
    ]

    class Page:
        def __init__(self, html):
            self.content = html.encode()

    class C:
        def __init__(self, html):
            self.html = html

        def get(self, path):
            return Page(self.html)

    check(C(good), "/good")
    for html in bad:
        with pytest.raises(AssertionError):
            check(C(html), "/bad")
