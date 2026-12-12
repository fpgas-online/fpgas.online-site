"""Each site's pages name its own place, host names and contact addresses, or none (issue #219): never another's.

The pages are the awkward fleet's: a board of every kind, at work, restarting, failed, on the setup port and gone."""

import html
import re

import pytest
from django.test import Client
from pibfpgas.pis import BOARD_TITLES

from tests import awkward_fleet as fleet
from tests.fleet_pis import verified_pi

# a site nobody runs, and what it says when it has no Tiny Tapeout pages and none of the words
MADE_UP = {"DOMAIN_NAME": "atlantis.example.net", "TTSITE_HOST": "tt.atlantis.example.net",
           "SITE_PLACE": "The Sunken Hall, Atlantis", "SITE_PLACE_SHORT": "Atlantis",
           "SITE_CONTACT_EMAILS": ["keeper@atlantis.example.net"]}
NOTHING_SAID = {"TTSITE_HOST": "", "SITE_PLACE": "", "SITE_PLACE_SHORT": "", "SITE_CONTACT_EMAILS": []}

# case aside: also the host names welland.fpgas.online and tinytapeout.fpgas.online
OF_A_SITE = re.compile(r"welland|south australia|adelaide|ps1|pumping station|chicago|tinytapeout\.fpgas\.online", re.I)
E_MAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def text(page):
    """What a reader sees of a page, its markup out and its white space single."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", page)).split())


def pages(machines):
    """{(host, path): the answer} for every page and document of the made-up site."""
    hosts = {fleet.WELLAND: MADE_UP["DOMAIN_NAME"], fleet.TINYTAPEOUT: MADE_UP["TTSITE_HOST"]}
    asked = [(hosts[host], path) for host, path in fleet.addresses(machines)]
    asked += [(hosts[fleet.WELLAND], f"/pibup/success?host={hostname}") for _, hostname in machines]
    asked += [(host, "/no/such/page/") for host in hosts.values()] + [(hosts[fleet.TINYTAPEOUT], "/docs/")]
    return {(host, path): fleet.get(host, path) for host, path in asked}


@pytest.mark.parametrize("changes", [{}, NOTHING_SAID], ids=["its own words", "nothing said"])
def test_no_page_names_another_site(db, settings, monkeypatch, tmp_path, changes):
    own = {**MADE_UP, **changes}
    for name, value in own.items():
        setattr(settings, name, value)
    settings.UNDER_CONSTRUCTION = True
    machines = fleet.install(settings, monkeypatch, tmp_path, site="atlantis")
    settings.MANAGEMENT_TIME_ZONE = "Atlantic/Azores"
    for number, kind in enumerate(BOARD_TITLES, 1):  # a flat site's host names, and every kind the list can show
        verified_pi(f"pi{number}", (kind, "-"), serial=f"flat{number}")
        machines.append((f"flat{number}", f"pi{number}"))
    answers = pages(machines)

    ours = {*own["SITE_CONTACT_EMAILS"], f"pi@{own['DOMAIN_NAME']}"}  # pi@: the ssh commands
    found = {}
    for address, answer in answers.items():
        body = html.unescape(answer.content.decode())
        strange = {*OF_A_SITE.findall(body), *(set(E_MAIL.findall(body)) - ours)}
        if strange:
            found[address] = strange
    assert found == {}

    # and those were the pages: each kind's board page, one away, the upload forms, the 404s, the Tiny Tapeout pages
    site, tt_host = own["DOMAIN_NAME"], own["TTSITE_HOST"]
    shown = [path for (host, path), answer in answers.items() if answer.status_code == 200]
    assert {f"/fpgas/pi{number}.html" for number in range(1, len(BOARD_TITLES) + 1)} <= set(shown)
    assert {"/fpgas/", "/fpgas/pi-sw2-p23.html", "/fleet/", "/management/", "/management/switches/",
            "/pibup/upload?host=pi1", "/pibup/success?host=pi1"} <= set(shown)
    assert "Details of its Raspberry Pi" in answers[site, "/fpgas/pi-sw1-p16.html"].content.decode()
    assert "There is no page at this address" in answers[site, "/no/such/page/"].content.decode()
    if tt_host:
        assert f"https://{tt_host}/" in answers[site, "/fpgas/"].content.decode()
        for path in ("/", "/docs/", "/board/fpga-row/", "/board/chip-row/", "/board/lost-row/",
                     f"/board/tt-{fleet.USB_UNREAD}/", "/no/such/page/"):
            assert '<footer class="tt-footer">' in answers[tt_host, path].content.decode(), path


@pytest.mark.parametrize("host, place, short, footer, hero, where", [
    ("tinytapeout.fpgas.online", "Welland, South Australia", "Welland",
     "A community-run Tiny Tapeout hardware instance hosted by fpgas.online at Welland, South Australia — not operated by",
     "hardware, hosted at Welland, South Australia. Anyone can drive", "Where nowWelland, on pi-sw2-p6"),
    ("tt.example.net", "", "",
     "A community-run Tiny Tapeout hardware instance hosted by fpgas.online — not operated by",
     "hardware. Anyone can drive", "Where nowOn pi-sw2-p6"),
    ("tt.example.net", "Kai's <Hall>, Oslo", "Kai's",
     "A community-run Tiny Tapeout hardware instance hosted by fpgas.online at Kai's <Hall>, Oslo — not operated by",
     "hardware, hosted at Kai's <Hall>, Oslo. Anyone can drive", "Where nowKai's, on pi-sw2-p6"),
])
def test_the_tiny_tapeout_pages_say_where_the_site_is(db, settings, host, place, short, footer, hero, where):
    settings.TTSITE_HOST, settings.SITE_PLACE, settings.SITE_PLACE_SHORT = host, place, short
    verified_pi("pi-sw2-p6", ("tt", "tt-fpga", {"usb_serial": "0a0a0a0a0a0a0a0a", "chip": "fpga"}))
    c = Client(HTTP_HOST=host)
    index = text(c.get("/").content.decode())
    board = text(c.get("/board/tt-0a0a0a0a0a0a0a0a/").content.decode())
    assert hero in index and footer in index
    assert footer in board and where in board
    # the pages whose own app is another's, in the same look
    assert footer in text(c.get("/management/").content.decode()) and footer in text(c.get("/nowhere/").content.decode())


@pytest.mark.parametrize("emails, link", [
    (["one@example.org"], '<a href="mailto:one@example.org?subject=Helping%20with%20fpgas.online" target="_blank">'),
    (["one@example.org", "two@example.org"],
     '<a href="mailto:one@example.org,two@example.org?subject=Helping%20with%20fpgas.online" target="_blank">'),
    ([], None),
])
def test_help_out_writes_to_the_sites_own_addresses_or_is_not_there(db, settings, emails, link):
    settings.SITE_CONTACT_EMAILS = emails
    page = Client(HTTP_HOST="welland.fpgas.online").get("/fpgas/").content.decode()
    buttons = page.split('<table class="button">')[1].split("</table>")[0]
    assert "How to use a board" in buttons and buttons.count("<td>") == (3 if link else 2)
    assert (f"{link}Help out!</a>" in buttons) if link else ("Help out!" not in page and "mailto:" not in page)
