"""Every page of Tiny Tapeout's and of our documentation the Tiny Tapeout site links exists. tinytapeout.com answers 200 for a page it does not have,
with the title "404 Page not found", so the title is what is read."""

import re
import urllib.request

import pytest
from django.test import Client
from ttsite.docs_links import DOCS, HOW_TO, SECTIONS, USEFUL, USEFUL_ALL, chip_url
from ttsite.models import Board

from .fleet_pis import verified_pi

LINKED = {link["url"] for section in SECTIONS for link in section["links"]} | {
    url for links in (*HOW_TO.values(), *USEFUL.values(), USEFUL_ALL) for _, url in links}
PAGES = sorted(url for url in LINKED if url.startswith(("https://tinytapeout.com/", DOCS)))


@pytest.mark.outside
@pytest.mark.parametrize("url", PAGES)
def test_every_documentation_page_linked_exists(url):
    request = urllib.request.Request(url, headers={"User-Agent": "fpgas.online-site tests"})
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 (a fixed https URL)
        title = re.search(r"<title[^>]*>(.*?)</title>", response.read().decode(), re.S)[1]
    assert "Page not found" not in title


@pytest.mark.django_db
@pytest.mark.parametrize("shuttle, linked", [("tt04", True), ("ttgf0p2", True), ("tt03p5", False), ("tt10", False)])
def test_a_chip_is_linked_only_where_its_page_exists(shuttle, linked):
    Board.objects.create(slug="a-chip", kind="asic", shuttle=shuttle, title="A chip")
    c = Client(HTTP_HOST="tinytapeout.fpgas.online")
    for path in ("/", "/board/a-chip/"):
        html = c.get(path).content.decode()
        assert "A chip" in html and (f"tinytapeout.com/chips/{shuttle}/" in html) is linked
    assert bool(chip_url(shuttle)) is linked


@pytest.mark.django_db
@pytest.mark.parametrize("kind, page", [("fpga", "tt-fpga/run-design.html"), ("asic", "tt-asic/select-design.html")])
def test_a_boards_page_leads_to_our_documentation_of_its_kind(kind, page):
    """Issue #99."""
    Board.objects.create(slug="a-board", usb_serial="0a0a0a0a0a0a0a0a", kind=kind, title="A board")
    verified_pi("pi-sw2-p6", ("tt", "tt-fpga", {"usb_serial": "0a0a0a0a0a0a0a0a", "chip": kind}))
    html = Client(HTTP_HOST="tinytapeout.fpgas.online").get("/board/a-board/").content.decode()
    assert f'href="{DOCS}/user/boards/{page}"' in html.split('id="tt-how-to"')[1].split("</p>")[0]
