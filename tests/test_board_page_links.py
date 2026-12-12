"""Every docs.fpgas.online page a board page links is served (#52, #105: two links had an empty href, and the pages
named in October 2026 had moved by December). The SERVED pages are read, as in test_management_check_docs.py, so a page
the docs rename or drop fails here rather than in front of a visitor."""

import urllib.request

import pytest
from pibfpgas.pis import BOARD_PAGES, BOARD_TITLES, DOCS, PAGE_LINKS

SECTIONS = [*(page["links"] for page in BOARD_PAGES.values()), PAGE_LINKS]
LINKS = [link for _, links in SECTIONS for link in links] + [page["load"] for page in BOARD_PAGES.values()]
DOCS_PAGES = sorted({url for _, url in LINKS if url.startswith(DOCS)})


def test_every_kind_with_a_title_has_links():
    assert set(BOARD_TITLES) <= set(BOARD_PAGES)


def test_every_link_has_a_text_and_an_https_address():
    for heading, links in SECTIONS:
        assert heading and links
    for text, url in LINKS:
        assert text and url.startswith("https://"), (text, url)


@pytest.mark.parametrize("url", DOCS_PAGES)
def test_every_docs_page_linked_is_served(url):
    # Read the Docs refuses Python's default user agent (403): name this test
    request = urllib.request.Request(url, headers={"User-Agent": "fpgas.online-site tests (#105)"})
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 (a fixed https URL)
        assert response.status == 200
