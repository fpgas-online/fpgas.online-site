"""fleet.recovery's worker (site issue 297): in the consumer, the switch work of a site power cycle runs in a thread of
its own, so that the consumer goes on handling messages while a cycle runs. Only WHERE the cycle runs changes: every
guard is evaluated as before, in the consumer thread, before the record (tests/test_fleet_recovery.py, which runs
without the worker, holds those). The worker also checks the switch-off file and the holds again just before the cut,
so that a person who puts either down while a job waits sees no cut after it.

These tests start the real worker thread. Its database connection is its own, so they use transactional_db."""

import datetime
import json
import threading

import pytest
from django.utils import timezone
from fleet.management.commands import fleet_consumer
from fleet.models import BoardHold, Machine, SitePowerCycle
from snmp_switch import switches
from snmp_switch import views as poe

from fleet import consumer, recovery

from .test_fleet_recovery import KEPT, WILLOW, Port, boot, machine, report, results

pytestmark = pytest.mark.django_db(transaction=True)

WAIT = 10  # seconds a test waits for the worker before it fails


class Switch:
    """A stand-in for poe's cycle_port: records each cycle and, while `gate` is clear, holds it in the middle (a cycle
    that takes its time, as one with a finisher does: about 10.5 s)."""

    def __init__(self):
        self.cycled, self.gate, self.inside = [], threading.Event(), threading.Event()
        self.gate.set()

    def __call__(self, switch, port, why):
        self.inside.set()
        assert self.gate.wait(WAIT), "the test never let the cycle finish"
        self.cycled.append((switch, port))
        return ["off", "on"]


@pytest.fixture()
def worker(monkeypatch):
    switch = Switch()
    monkeypatch.setattr(poe, "cycle_port", switch)
    monkeypatch.setattr(recovery, "_next_try", 0)
    w = recovery.start_worker()
    switch.worker = w
    yield switch
    switch.gate.set()
    w.stop()  # its own, even where the test has put recovery._worker aside (a restart)
    w.thread.join(WAIT)
    assert not w.thread.is_alive(), "the worker did not stop"


def idle(w):
    """Wait until the worker has done every job given to it."""
    done = threading.Event()
    threading.Thread(target=lambda: (w.jobs.join(), done.set()), daemon=True).start()
    assert done.wait(WAIT), "the worker did not finish its jobs"


def status(serial, uptime=60):
    body = json.dumps({"online": True, "boot_id": "b2", "uptime_s": uptime}).encode()
    assert consumer.dispatch(f"fpgas/welland/pi/{serial}/status", body) == "status"


def test_a_status_is_handled_while_a_power_cycle_runs(worker):
    m, other = machine("a1", "pi-sw2-p42"), machine("a2", "pi-sw2-p43")
    Machine.objects.filter(pk=other.pk).update(last_seen=timezone.now() - datetime.timedelta(minutes=5))
    worker.gate.clear()
    report(m, KEPT)  # queued: the consumer goes on at once
    assert worker.inside.wait(WAIT)
    before = timezone.now()
    status("a2")  # handled while the cycle is in its middle
    assert Machine.objects.get(pk=other.pk).last_seen >= before
    assert worker.cycled == [] and results(m) == ["started"]
    worker.gate.set()
    idle(worker.worker)
    assert worker.cycled == [(2, 42)] and results(m) == ["done"]


def test_the_switch_off_file_put_down_while_a_job_waits_stops_its_cut(worker, settings, tmp_path, caplog):
    settings.FLEET_NO_POWER_CYCLE_FILE = str(tmp_path / "no-site-power-cycle")
    first, second = machine("a1", "pi-sw2-p42"), machine("a2", "pi-sw2-p43")
    worker.gate.clear()
    report(first, KEPT)
    assert worker.inside.wait(WAIT)
    report(second, KEPT)  # decided while the file is not there: it waits behind the first
    (tmp_path / "no-site-power-cycle").touch()
    worker.gate.set()
    idle(worker.worker)
    assert worker.cycled == [(2, 42)]
    assert results(second) == ["not-sent"]
    assert "was put down while it waited: nothing was sent to its switch" in caplog.text


def test_a_hold_made_while_a_job_waits_stops_its_cut(worker, caplog):
    first, second = machine("a1", "pi-sw2-p42"), machine("a2", "pi-sw2-p43")
    worker.gate.clear()
    report(first, KEPT)
    assert worker.inside.wait(WAIT)
    report(second, {**KEPT, "board0_identity_dna": WILLOW})
    BoardHold.objects.create(board=WILLOW, kind="acorn", label="acorn-willow", pi_serial="a2", by="tester",
                             why="a test", until=timezone.now() + datetime.timedelta(minutes=30))
    worker.gate.set()
    idle(worker.worker)
    assert worker.cycled == [(2, 42)]
    assert results(second) == ["not-sent"]
    assert "its board was held while it waited: nothing was sent to its switch" in caplog.text


def test_one_port_gets_one_job_however_many_reports_come(worker):
    """What bounds the queue: the record is written before the job is queued, so the next report for the port meets
    the 20-minute rule at once. At most one job per port waits; at most one per access port in all."""
    m = machine("a1", "pi-sw2-p42")
    worker.gate.clear()
    report(m, KEPT)
    assert worker.inside.wait(WAIT)
    boot(m, "b3")
    report(m, KEPT, "b3")
    assert worker.worker.jobs.unfinished_tasks == 1
    worker.gate.set()
    idle(worker.worker)
    assert worker.cycled == [(2, 42)] and SitePowerCycle.objects.count() == 1


def test_finishing_cut_short_cycles_leaves_the_queued_and_the_running_alone(worker, monkeypatch):
    """finish_interrupted() switches on the port of a record still "started": that is not a record whose job waits
    or runs in this process, or it would switch a port on in the middle of its off."""
    first, second = machine("a1", "pi-sw2-p42"), machine("a2", "pi-sw2-p43")
    port = Port("on", "on")
    monkeypatch.setattr(switches, "requested_port", port.asked.append)
    monkeypatch.setattr(switches, "open_port", lambda ref: port)
    worker.gate.clear()
    report(first, KEPT)
    assert worker.inside.wait(WAIT)
    report(second, KEPT)
    recovery.finish_interrupted()
    assert port.sent == [] and results(first) == results(second) == ["started"]
    worker.gate.set()
    idle(worker.worker)
    assert results(first) == results(second) == ["done"] and port.sent == []


def test_the_consumer_leaves_finishing_to_the_worker_while_it_runs(worker, monkeypatch):
    asked = []
    monkeypatch.setattr(recovery, "finish_interrupted", lambda: asked.append(threading.current_thread().name))
    fleet_consumer.on_message(None, None, type("Message", (), {"topic": "x", "payload": b"", "retain": False}))
    assert asked == []


def test_a_cycle_whose_switch_raises_stays_started_as_before_and_the_next_one_runs(worker, monkeypatch, caplog):
    first, second = machine("a1", "pi-sw2-p42"), machine("a2", "pi-sw2-p43")
    works = poe.cycle_port

    def broken(switch, port, why):
        monkeypatch.setattr(poe, "cycle_port", works)  # only this one
        raise RuntimeError("the switch library broke")

    monkeypatch.setattr(poe, "cycle_port", broken)
    report(first, KEPT)
    idle(worker.worker)  # the test database (sqlite in memory, shared cache) fails two writers at once instead of
    report(second, KEPT)  # making one wait as a file does: the reports are not written while the worker writes
    idle(worker.worker)
    assert "the switch library broke" in caplog.text
    assert results(first) == ["started"]  # the port may be off: finish_interrupted() switches it on, as before
    assert results(second) == ["done"] and worker.cycled == [(2, 43)]
    assert worker.worker.thread.is_alive()


def test_a_worker_that_has_stopped_stops_the_consumer_loudly(worker):
    worker.worker.stop()
    worker.worker.thread.join(WAIT)
    with pytest.raises(SystemExit, match="the site's power cycle worker has stopped"):
        fleet_consumer.on_message(None, None, type("Message", (), {"topic": "x", "payload": b"", "retain": False}))


def test_a_job_still_queued_at_a_restart_ends_failed_with_its_port_on(worker, monkeypatch):
    """A consumer stopped with a job queued: its record says "started" though nothing was sent. At the next start
    finish_interrupted() switches its port on (it is on: a known state) and records it failed: one of its three
    attempts, so it errs towards fewer cycles, never more."""
    first, second = machine("a1", "pi-sw2-p42"), machine("a2", "pi-sw2-p43")
    worker.gate.clear()
    report(first, KEPT)
    assert worker.inside.wait(WAIT)
    report(second, KEPT)
    # the stop: the process ends, and with it the worker, its queue and what it knew of its jobs
    monkeypatch.setattr(recovery, "_worker", None)
    monkeypatch.setattr(recovery, "_pending", set())
    port = Port("on", "on")
    monkeypatch.setattr(switches, "requested_port", port.asked.append)
    monkeypatch.setattr(switches, "open_port", lambda ref: port)
    recovery.finish_interrupted()  # the next start
    assert results(second) == ["failed"] and {"switch": 2, "port": 43} in port.asked


def test_trouble_outside_a_cycle_is_logged_and_the_worker_goes_on(worker, monkeypatch, caplog):
    """What _cycle() does not catch itself (here finish_interrupted() with its database locked) is the worker's: it is
    logged, the thread lives, and the next job runs."""
    works, broke = recovery.finish_interrupted, []

    def broken():
        if not broke:
            broke.append(True)
            raise RuntimeError("the database is locked")
        works()

    monkeypatch.setattr(recovery, "finish_interrupted", broken)
    first, second = machine("a1", "pi-sw2-p42"), machine("a2", "pi-sw2-p43")
    report(first, KEPT)
    idle(worker.worker)
    assert broke and "the database is locked" in caplog.text and worker.worker.alive()
    report(second, KEPT)
    idle(worker.worker)
    assert results(second) == ["done"] and worker.cycled == [(2, 42), (2, 43)]


def test_a_record_is_never_finished_in_the_moment_between_its_writing_and_its_queueing(worker, monkeypatch):
    """finish_interrupted() in the worker must not take a record the consumer has just written but not yet queued for
    a cut short one: the writing and the queueing are one step to it."""
    m = machine("a1", "pi-sw2-p42")
    port = Port("on")
    monkeypatch.setattr(switches, "requested_port", port.asked.append)
    monkeypatch.setattr(switches, "open_port", lambda ref: port)
    real, finisher = worker.worker.submit, []

    def submit(record_id):  # the worker's own 60 s turn comes in exactly then
        finisher.append(threading.Thread(target=recovery.finish_interrupted))
        finisher[0].start()
        finisher[0].join(0.5)
        real(record_id)

    monkeypatch.setattr(worker.worker, "submit", submit)
    report(m, KEPT)
    finisher[0].join(WAIT)
    idle(worker.worker)
    assert port.sent == [] and results(m) == ["done"]
