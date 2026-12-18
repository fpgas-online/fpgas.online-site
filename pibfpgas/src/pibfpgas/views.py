# pibfpgas - the FPGA board pages

import base64

from django.conf import settings
from django.shortcuts import render
from pibup.forms import MAX_MB, UploadFileForm
from ttsite.middleware import ttsite_address

from management import check_docs

from .away import away, not_ready
from .labels import Card
from .pis import listed, listed_pi


def home(request):
    cards = [Card.of(pi) for pi in listed()]
    away_boards = not_ready(cards)
    return render(request, "index.html",
            {
                "cards": cards,
                "not_ready": [board for board in away_boards if not board["held"]],
                "held": [board for board in away_boards if board["held"]],
                "contact_emails": settings.SITE_CONTACT_EMAILS,
                "boot_check_docs": check_docs.BOOT_CHECK,
                "domain_name": settings.DOMAIN_NAME,
                "tt_site": ttsite_address(),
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
                "tt_site": ttsite_address(),
                })


def one(request, hostname):
    # hostname: the Pi's registered hostname (pi-sw2-p46, or pi9 at a flat site)
    pi = listed_pi(hostname)
    if pi is None:
        return away(request, hostname)
    return render_pi(request, pi, 'fpga.html')
