import pytest
from fleet.models import Machine
from fleet.services import boot_event, fingerprint, fpga_states, register_document, status

DOC = {"schema": 1, "machine": {"serial": "c36b093f773d46b8"},
       "connection": {"site": "welland", "hostname": "pi-sw2-p47"},
       "peripherals": {"usb": []}}


def test_fingerprint_stable_and_order_insensitive():
    assert fingerprint({"x": 1, "y": [2]}) == fingerprint({"y": [2], "x": 1})
    assert len(fingerprint(DOC)) == 64


@pytest.mark.django_db
def test_register_dedupes_and_appends_only_on_change():
    m, changed = register_document(DOC)
    assert changed and m.snapshots.count() == 1
    _, changed = register_document(DOC)
    assert not changed and m.snapshots.count() == 1
    doc2 = {**DOC, "peripherals": {"usb": [{"vid": "0403", "pid": "6010"}]}}
    m, changed = register_document(doc2)
    assert changed and m.snapshots.count() == 2
    register_document(DOC)                       # flap back reuses the row
    assert Machine.objects.get().snapshots.count() == 2


@pytest.mark.django_db
def test_status_drives_online_flag_and_ignores_unknown():
    register_document(DOC)
    m = status("c36b093f773d46b8", {"online": True, "boot_id": "b1",
                                    "uptime_s": 61})
    assert m.online and m.last_boot_id == "b1"
    m = status("c36b093f773d46b8", {"online": False, "reason": "connection-lost"})
    assert m.online is False
    assert status("nope", {"online": True}) is None


@pytest.mark.django_db
def test_boot_event_recorded_with_stage_and_boot_id():
    register_document(DOC)
    ev = boot_event("c36b093f773d46b8",
                    {"stage": "ssh-up", "boot_id": "b1",
                     "ts": "2026-08-31T07:00:00Z", "detail": {}})
    assert ev.stage == "ssh-up"
    assert boot_event("nope", {"stage": "x", "boot_id": "b"}) is None


@pytest.mark.django_db
def test_an_event_that_comes_again_after_newer_ones_changes_nothing():
    """The Pi sends until the broker has acknowledged: its old "verifying" once more, after the result."""
    register_document(DOC)
    serial = "c36b093f773d46b8"
    status(serial, {"online": True, "boot_id": "b1", "uptime_s": 61})
    verifying = {"stage": "fpga-verifying", "boot_id": "b1", "ts": "2026-12-12T07:00:00.123456+00:00", "detail": {}}
    verified = {"stage": "fpga-verified", "boot_id": "b1", "ts": "2026-12-12T07:01:00.123456+00:00",
                "detail": {"result": "pass", "board0": "acorn"}}
    assert boot_event(serial, verifying) and boot_event(serial, verified)
    assert boot_event(serial, verifying) is None and boot_event(serial, verified) is None
    assert [e.stage for e in Machine.objects.get().events.order_by("id")] == ["fpga-verifying", "fpga-verified"]
    assert set(fpga_states().values()) == {"pass"}
    # not the same: a later check, another boot, other words, and one without a time
    for other in ({"ts": "2026-12-12T07:02:00.123456+00:00"}, {"boot_id": "b2"}, {"detail": {"result": "fail"}},
                  {"ts": None}, {"ts": None}):
        assert boot_event(serial, {**verified, **other})


@pytest.mark.django_db
def test_why_a_boot_began_is_kept_with_that_boot_alone():
    register_document(DOC)
    serial, start = "c36b093f773d46b8", {"reason": "power-on-reset", "rsts": "0x1000"}
    beat = {"online": True, "boot_id": "b1", "uptime_s": 61, "start": start}
    assert status(serial, beat, retained=True).last_start == start  # the broker's copy names its own boot too
    status(serial, {"online": False, "reason": "connection-lost"})  # the will says nothing about the boot
    assert Machine.objects.get().last_start == start
    unreadable = {"reason": "unreadable", "rsts": None}
    assert status(serial, {**beat, "start": unreadable}).last_start == unreadable
    assert status(serial, {**beat, "boot_id": "b2", "start": None}).last_start is None  # a board that cannot tell
    status(serial, beat)
    status(serial, {"online": True, "boot_id": "b3", "uptime_s": 5})  # an older Pi root
    assert Machine.objects.get().last_start is None


@pytest.mark.django_db
@pytest.mark.parametrize("sent", ["power-on-reset", 5, [], {}, {"reason": "power-on-reset"}, {"reason": "x", "rsts": "0x20"},
                                  {"reason": "unreadable", "rsts": "0x20"}, {"reason": "restart", "rsts": None},
                                  {"reason": ["restart"], "rsts": "0x20"}, {"reason": "restart", "rsts": 32},
                                  {"reason": "restart", "rsts": "0x20<b>"}, {"reason": "restart", "rsts": "0x" + "1" * 99}])
def test_a_start_that_cannot_be_read_is_logged_and_spoils_nothing(sent, caplog):
    register_document(DOC)
    m = status("c36b093f773d46b8", {"online": True, "boot_id": "b1", "uptime_s": 61, "start": sent})
    assert m.online and m.last_boot_id == "b1" and m.last_start is None
    assert "unreadable start" in caplog.text
