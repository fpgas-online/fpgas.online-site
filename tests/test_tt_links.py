"""Every Tiny Tapeout page the site links has a page behind it. tinytapeout.com answers 200 for a page it does not have,
with the title "404 Page not found", so the title is what is read."""

import re
import urllib.request

import pytest
from django.test import Client
from ttsite.docs_links import SECTIONS, chip_url
from ttsite.models import Board

PAGES = sorted({link["url"] for section in SECTIONS for link in section["links"]
                if link["url"].startswith("https://tinytapeout.com/")})


@pytest.mark.parametrize("url", PAGES)
def test_every_tiny_tapeout_page_linked_exists(url):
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
