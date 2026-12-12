"""Why a Pi's present boot began, on its own page and in machine.json, from its status (fpgas.online-setup-pi,
onpi/restart-reason)."""

import re

import pytest
from django.test import Client

from tests.test_management_fpgas import REAL, pi


@pytest.mark.django_db
@pytest.mark.parametrize("start, words, title", [
    ({"reason": "power-on-reset", "rsts": "0x1000"}, "power-on reset", ' title="PM_RSTS 0x1000"'),
    ({"reason": "restart", "rsts": "0x1020"}, "restarted, power kept", ' title="PM_RSTS 0x1020"'),
    ({"reason": "unknown", "rsts": "0x0"}, "unknown", ' title="PM_RSTS 0x0"'),
    (None, "–", ""),
])
def test_the_pis_page_and_machine_json_say_why_its_boot_began(settings, start, words, title):
    settings.DOMAIN_NAME = "welland.fpgas.online"
    machine = pi("pi-sw2-p46", REAL["pi-sw2-p46"])
    machine.last_start = start
    machine.save()
    client = Client(HTTP_HOST="welland.fpgas.online")
    html = client.get(f"/fleet/{machine.serial}/").content.decode()
    assert re.search(r">Start</a></th><td(.*?)>(.*?)</td>", html).groups() == (title, words)
    assert client.get(f"/fleet/{machine.serial}/machine.json").json()["machine"]["start"] == start
