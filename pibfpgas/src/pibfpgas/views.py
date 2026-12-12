# pibfpgas - the FPGA board pages

import base64

from django.conf import settings
from django.shortcuts import render
from pibup.forms import MAX_MB, UploadFileForm
from ttsite.boards import reported

from management import check_docs

from .away import away
from .labels import Card
from .pis import listed, listed_pi


def home(request):

    return render(request, "index.html",
            {
                "cards": [Card.of(pi) for pi in listed()],
                "boot_check_docs": check_docs.BOOT_CHECK,
                "domain_name": settings.DOMAIN_NAME,
                # only where some Pi has reported a Tiny Tapeout board: a site without one has nothing there
                "tt_site": f"https://{settings.TTSITE_HOST}/" if reported() else "",
                })


def render_pi(request, pi, template):
    return render(request, template,
            {
                "pi": pi,
                "card": Card.of(pi),
                "pw": settings.PI_PW,
                # The Pis' login is public by design; the page states it next
                # to the ssh command. PI_PW is base64 (it rides in the web
                # terminal's URL); a value that is not is a broken deploy and
                # fails the page loudly rather than printing nonsense.
                "pw_plain": base64.b64decode(settings.PI_PW, validate=True).decode(),
                "domain_name": settings.DOMAIN_NAME,
                "form": UploadFileForm(),
                "max_mb": MAX_MB,
                "tt_site": f"https://{settings.TTSITE_HOST}/",
                })


def one(request, hostname):
    # hostname: the Pi's registered hostname (pi-sw2-p46, or pi9 at a flat site)
    pi = listed_pi(hostname)
    if pi is None:
        return away(request, hostname)
    return render_pi(request, pi, 'fpga.html')
