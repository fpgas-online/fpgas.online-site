"""What every template can use: the theme a management page renders in (the site's own, by the host the request came to),
the management pages' navigation, and the words for where the site is."""

from django.conf import settings
from django.urls import NoReverseMatch, reverse
from ttsite.middleware import serves_ttsite

TT_THEME = "ttsite/base.html"
WELLAND_THEME = "fleet/base.html"


def theme(request):
    """`management_theme`: the base template management/base.html extends. tinytapeout.fpgas.online's own look
    on that host, the fleet pages' look on every other (welland.fpgas.online, ps1.fpgas.online, ...)."""
    return {"management_theme": TT_THEME if serves_ttsite(request) else WELLAND_THEME}


def place(request):
    """`site_place` and `site_place_short`: where the site is (pib/settings.py). "" leaves the phrase out of a page."""
    return {"site_place": settings.SITE_PLACE, "site_place_short": settings.SITE_PLACE_SHORT}


# The management section's pages, in the navigation's order, each by the first of its url names this host has: the
# Pis are /fleet/ where the host has the fleet pages, else /management/fpgas/ (tinytapeout.fpgas.online). First, the way
# back to the boards' list (site issue 252), where the host has /fpgas/: tinytapeout.fpgas.online's own header has its
# "Boards" already, so it is left out there.
NAV = (("Boards", ("fpgas-index",)), ("Management", ("management-index",)),
       ("Raspberry Pis", ("fleet-list", "management-fpgas")),
       ("Switch ports", ("management-switches",)), ("Visitor stats", ("management-stats",)))


def _url(request, names):
    for name in names:
        try:
            return reverse(name, urlconf=getattr(request, "urlconf", None))
        except NoReverseMatch:
            continue
    return ""


def nav(request):
    """`management_nav`: [(title, url, current)] of the management pages this host has (site #131: one navigation,
    the same names everywhere). The current page is the link with the longest address that the page's address
    begins with: the page asked for, or the one it is below (a Pi's own page /fleet/<serial>/ is under Raspberry Pis,
    /management/switches/ is not under Management)."""
    links = [(title, url) for title, names in NAV if (url := _url(request, names))]
    path = request.path
    current = max((url for _, url in links if path.startswith(url)), key=len, default=None)
    return {"management_nav": [(title, url, url == current) for title, url in links]}
