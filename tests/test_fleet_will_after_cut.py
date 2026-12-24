"""A Pi's will that arrives after its port's power was cut is not word from the Pi since the cut.

The broker sends a Pi's will when its session's keepalive runs out, about 90 s after the Pi last spoke. If the power
was cut in between, and the will names the boot the site knows (the next boot has not spoken yet), the will is
applied. It must not count as the Pi speaking after the cut: the board is restarting until its next boot speaks."""

from datetime import timedelta

import pytest
from django.utils import timezone
from fleet.models import GatewayRecord, Machine

from fleet import services

SERIAL = "55effc3376226b41"
BOOT = "4d6f1a0e-1111-2222-3333-444455556666"


@pytest.mark.django_db
def test_a_will_applied_after_a_power_cut_leaves_the_board_restarting():
    now = timezone.now()
    spoke = now - timedelta(seconds=100)
    m = Machine.objects.create(serial=SERIAL, site="welland", hostname="pi-sw2-p41", online=True,
                               last_seen=spoke, last_boot_id=BOOT)
    cut = spoke + timedelta(seconds=5)
    GatewayRecord.objects.create(site="welland", kind="lease", switch=2, port=41, hostname="pi-sw2-p41",
                                 mac="98:fe:54:13:e0:75", machine=m, at=cut,
                                 doc={"family": 4, "address": "10.21.2.41", "mac": "98:fe:54:13:e0:75",
                                      "event": "released", "acked_at": None, "cause": "power-cycle"})
    assert services.power_cut_since([m.pk]) == {m.pk: cut}
    assert services.restarting({m.pk: spoke}, now) == {m.pk}

    # the will of the boot whose power was cut, 90 s after that boot last spoke
    services.status(SERIAL, {"online": False, "reason": "connection-lost", "boot_id": BOOT}, retained=False)

    m.refresh_from_db()
    assert not m.online
    assert m.last_seen == spoke, "the will is not word from the Pi: last_seen stays when it last spoke"
    assert services.power_cut_since([m.pk]) == {m.pk: cut}
    assert services.restarting({m.pk: m.last_seen}, now) == {m.pk}


@pytest.mark.django_db
def test_a_link_up_between_the_pis_last_word_and_its_will_still_says_it_is_starting():
    """The port came up after the Pi last spoke, and its will came after that: the link-up is news of a start."""
    now = timezone.now()
    spoke = now - timedelta(seconds=100)
    m = Machine.objects.create(serial=SERIAL, site="welland", hostname="pi-sw2-p41", online=True,
                               last_seen=spoke, last_boot_id=BOOT)
    for seconds, link in ((5, "down"), (20, "up")):
        GatewayRecord.objects.create(site="welland", kind="port", switch=2, port=41, hostname="pi-sw2-p41",
                                     machine=m, at=spoke + timedelta(seconds=seconds), doc={"link": link})
    services.status(SERIAL, {"online": False, "reason": "connection-lost", "boot_id": BOOT}, retained=False)
    m.refresh_from_db()
    assert services.link_up_since(m.pk, m.last_seen, now) == spoke + timedelta(seconds=20)


@pytest.mark.django_db
def test_the_pi_that_spoke_last_speaks_for_its_port_even_when_the_other_ones_will_came_later():
    """A Pi taken off a port leaves its will with the broker; the next Pi on the port registers before the will comes.
    The port is the new Pi's: the old one's will is not word from it."""
    now = timezone.now()
    old = Machine.objects.create(serial=SERIAL, site="welland", hostname="pi-sw2-p41", online=True,
                                 last_seen=now - timedelta(seconds=100), last_boot_id=BOOT)
    new = Machine.objects.create(serial="c36b093f773d46b8", site="welland", hostname="pi-sw2-p41", online=True,
                                 last_seen=now - timedelta(seconds=30), last_boot_id="other-boot")
    services.status(SERIAL, {"online": False, "reason": "connection-lost", "boot_id": BOOT}, retained=False)
    assert services.newest_machines(["pi-sw2-p41"])["pi-sw2-p41"].pk == new.pk
    assert old.pk != new.pk


@pytest.mark.django_db
def test_a_shutdown_notice_is_the_pis_own_word():
    now = timezone.now()
    m = Machine.objects.create(serial=SERIAL, site="welland", hostname="pi-sw2-p41", online=True,
                               last_seen=now - timedelta(seconds=100), last_boot_id=BOOT)
    services.status(SERIAL, {"online": False, "reason": "shutdown", "boot_id": BOOT}, retained=False)
    m.refresh_from_db()
    assert not m.online and m.last_seen > now - timedelta(seconds=5)


@pytest.mark.django_db
@pytest.mark.parametrize("payload", [{"online": False, "boot_id": BOOT}, {"online": False, "reason": "", "boot_id": BOOT},
                                     {"online": False, "reason": "restart", "boot_id": BOOT}])
def test_an_offline_that_is_not_a_will_still_moves_last_seen(payload):
    """Only the will is the broker's word: an offline with another reason, or none (an older agent), is the Pi's."""
    now = timezone.now()
    m = Machine.objects.create(serial=SERIAL, site="welland", hostname="pi-sw2-p41", online=True,
                               last_seen=now - timedelta(seconds=100), last_boot_id=BOOT)
    services.status(SERIAL, payload, retained=False)
    m.refresh_from_db()
    assert not m.online and m.last_seen > now - timedelta(seconds=5)


@pytest.mark.django_db
def test_a_will_with_an_uptime_does_not_move_the_boot_start():
    """No agent puts an uptime in its will, but anything on the broker can: it is not a live beat."""
    now = timezone.now()
    booted = now - timedelta(hours=1)
    m = Machine.objects.create(serial=SERIAL, site="welland", hostname="pi-sw2-p41", online=True,
                               last_seen=now - timedelta(seconds=100), last_boot_id=BOOT, booted_at=booted)
    services.status(SERIAL, {"online": False, "reason": "connection-lost", "boot_id": BOOT, "uptime_s": 5},
                    retained=False)
    m.refresh_from_db()
    assert m.booted_at == booted
