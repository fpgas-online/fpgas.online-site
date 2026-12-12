"""docs/webapp/urls.md lists the URLs Django has, under each host name, and no others.

Only Django's half is compared. Which path nginx passes to which program is in fpgas.online-infra (roles/site,
roles/ttsite), so a row served by nginx, webssh or mediamtx alone is not checked here."""

import re
from pathlib import Path

import pytest
from django.urls import URLPattern, get_resolver
from pistat.routing import websocket_urlpatterns

PAGE = Path(__file__).parents[1] / "docs" / "webapp" / "urls.md"
# section heading -> the urlconf that host name uses (ttsite.middleware)
HOSTS = {"The site's own name": "pib.urls", "`tinytapeout.fpgas.online`": "ttsite.urls"}
# "Served by" cells that name no Django app
NOT_DJANGO = {"nginx", "webssh", "mediamtx", "nothing"}


def _plain(route):
    """A path() or re_path() route with every argument as `*`: fleet/<str:serial>/ -> fleet/*/."""
    route = re.sub(r"\(\?P<\w+>[^)]*\)", "*", route)
    route = re.sub(r"<[^>]+>", "*", route)
    return route.removeprefix("^").removesuffix("$")


def _django_urls(urlconf):
    """Every URL of `urlconf` and the WebSocket routes. Django's own admin site counts as its one entry page."""

    def walk(patterns, prefix):
        for pattern in patterns:
            url = prefix + _plain(str(pattern.pattern))
            if url == "/admin/":
                yield url
            elif isinstance(pattern, URLPattern):
                yield url
            else:
                yield from walk(pattern.url_patterns, url)

    return {*walk(get_resolver(urlconf).url_patterns, "/"), *walk(websocket_urlpatterns, "/")}


def _documented(heading):
    """{URL: its "Served by" cell} of the table under `heading`, with HOST, SERIAL, ... as `*` and no query."""
    section = PAGE.read_text(encoding="utf-8").split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]
    urls = {}
    for row in re.findall(r"^\| (`/.*) \|$", section, flags=re.MULTILINE):
        first, served_by, _ = row.split(" | ", 2)
        for url in re.findall(r"`([^`]+)`", first):
            assert url.startswith("/"), f"{PAGE.name}: {url} in the URL column must be a whole path"
            urls[re.sub(r"[A-Z]{2,}", "*", url.split("?")[0])] = served_by
    return urls


@pytest.mark.parametrize("heading, urlconf", HOSTS.items())
def test_urls_page_lists_the_urls_django_has(heading, urlconf):
    django, documented = _django_urls(urlconf), _documented(heading)
    claimed = {url for url, served_by in documented.items() if served_by not in NOT_DJANGO}
    missing, gone = sorted(django - set(documented)), sorted(claimed - django)
    assert not missing and not gone, (
        f'docs/webapp/urls.md, "{heading}": no row for {missing or "none"}; a row for a URL Django does not have: '
        f'{gone or "none"}'
    )
