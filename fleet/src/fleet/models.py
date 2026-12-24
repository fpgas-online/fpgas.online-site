"""Self-registered fleet machines (see the fleet self-registration design).

Machine = identity + presence (mutable; status/LWT churn). HardwareSnapshot
= append-only content-addressed history: a new row ONLY when the document
fingerprint changes. BootEvent = the boot-stage timeline, kept forever (D-6)."""

from django.db import models


class Machine(models.Model):
    """One machine on one switch port: a serial number is what a Pi says of itself, so a message that the gateway
    stamped with its port (services.port_prefix_on) is about the row of that port and serial, and of no other."""
    serial = models.CharField(max_length=32)
    # the port the gateway stamped on this row's messages ("pi-sw2-p47"), "" for a row made by messages with no stamp.
    # db_default: until a deploy restarts the services, the code from before this column still adds rows
    verified_port = models.CharField(max_length=64, blank=True, default="", db_default="")
    site = models.CharField(max_length=32)
    hostname = models.CharField(max_length=64, blank=True)
    first_seen = models.DateTimeField(auto_now_add=True)
    # when the Pi last spoke, by the site's clock: a live message of its own, not its will (services.is_will)
    last_seen = models.DateTimeField()
    # when its last live status beat arrived (services.status: online, not the broker's stored copy), by the site's clock;
    # None until one has since this column came. A power cut counts until the next beat, not the next message: a new
    # boot registers before its first beat, and the registration moves last_seen alone (site issue 331)
    last_beat = models.DateTimeField(null=True, blank=True)
    online = models.BooleanField(default=False)
    last_boot_id = models.CharField(max_length=40, blank=True)
    last_uptime_s = models.PositiveIntegerField(default=0)
    # when its present boot began, by the gateway's clock: a live beat's arrival less the uptime it carried
    # (services.status); None until such a beat. Not last_seen - last_uptime_s: a shutdown notice moves
    # last_seen with no uptime, and a retained replay moves the uptime without last_seen
    booted_at = models.DateTimeField(null=True, blank=True)
    # why its present boot began, from its status: {"reason": one of services.START_REASONS, "rsts": the chip's own
    # value}; None when its Pi root does not tell (services.start_reason)
    last_start = models.JSONField(null=True, blank=True)
    latest_snapshot = models.ForeignKey(
        "HardwareSnapshot", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["site", "hostname", "serial"]
        constraints = [models.UniqueConstraint(fields=["serial", "verified_port"], name="uniq_machine_serial_port")]

    def __str__(self):
        return f"{self.hostname or self.serial} @ {self.site}"


class HardwareSnapshot(models.Model):
    machine = models.ForeignKey(Machine, on_delete=models.CASCADE,
                                related_name="snapshots")
    fingerprint = models.CharField(max_length=64, db_index=True)
    document = models.JSONField()
    first_seen = models.DateTimeField(auto_now_add=True)
    last_confirmed = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["first_seen"]
        constraints = [models.UniqueConstraint(
            fields=["machine", "fingerprint"], name="uniq_machine_fingerprint")]


class BootEvent(models.Model):
    machine = models.ForeignKey(Machine, on_delete=models.CASCADE,
                                related_name="events")
    boot_id = models.CharField(max_length=40)
    stage = models.CharField(max_length=64)
    detail = models.JSONField(default=dict, blank=True)
    ts = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ["ts"]
        # (machine, stage): a machine's newest event of a stage is one seek (SQLite keeps the rowid, the id, last in
        # every index), as fleet.services.naming asks for every machine on each Tiny Tapeout host's page
        indexes = [models.Index(fields=["machine", "stage"], name="fleet_boote_machine_stage")]


class SitePowerCycle(models.Model):
    """A power cycle of a machine's switch port that the site did by itself (fleet.recovery, #204). Not a BootEvent:
    those are what the Pis say, and the broker takes them from anyone on the Pis' network."""

    # STARTED: the port may be off, and the consumer switches it on until the switch confirms that. Then it is FAILED:
    # whether the Pi lost its power is not known. ABANDONED: no answer in a day, the port may still be off. NOT_SENT:
    # nothing went to the switch.
    STARTED, DONE, FAILED, ABANDONED, NOT_SENT = RESULTS = ("started", "done", "failed", "abandoned", "not-sent")

    machine = models.ForeignKey(Machine, on_delete=models.CASCADE, related_name="site_power_cycles")
    event = models.ForeignKey(BootEvent, on_delete=models.CASCADE, related_name="+")  # the report that asked for it
    switch = models.PositiveIntegerField()
    port = models.PositiveIntegerField()
    reason = models.CharField(max_length=200)
    result = models.CharField(max_length=10, choices=[(r, r) for r in RESULTS], default=STARTED)
    at = models.DateTimeField()

    class Meta:
        ordering = ["id"]


class GatewayRecord(models.Model):
    """One record the site's gateway published about a board port: a link change (kind "port", from the switch
    poller), a DHCP lease event or the netboot files sent to it (kinds "lease" and "netboot", from dnsmasq's script).
    `doc` is the record as published and validated (services.parse_gateway_record); the columns are the parts a query
    needs. `machine` is the Pi it was matched to (by MAC first, else by hostname), or None when none is registered yet.
    A port has one netboot record, updated with each file (services.netboot_file), and it has no machine: dnsmasq does
    not say which device asked."""

    KINDS = ("port", "lease", "netboot")

    site = models.CharField(max_length=32)
    kind = models.CharField(max_length=8, choices=[(k, k) for k in KINDS])
    switch = models.PositiveIntegerField(null=True, blank=True)
    port = models.PositiveIntegerField(null=True, blank=True)
    hostname = models.CharField(max_length=64, blank=True)
    mac = models.CharField(max_length=17, null=True, blank=True)
    at = models.DateTimeField(db_index=True)
    doc = models.JSONField()
    machine = models.ForeignKey(Machine, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="gateway_records")

    class Meta:
        ordering = ["at", "id"]
        # (switch, port, at): whether another device was ACKed on a port since a machine was (management.fpga.seen_ports,
        # one device a port)
        indexes = [models.Index(fields=["machine", "kind", "at"]), models.Index(fields=["switch", "port", "at"])]


class BoardHold(models.Model):
    """One board kept from visitors for a while although it works (manage.py board_hold; services.held). It ends by
    itself at `until`. Kept after that: who held which board, when and why."""

    board = models.CharField(max_length=40)  # the value on its label that its check reads: a DNA, a USB serial
    kind = models.CharField(max_length=40)  # its type, as the check calls it ("acorn")
    label = models.CharField(max_length=100)  # that label as printed, when it was held
    pi_serial = models.CharField(max_length=32)  # the Pi it was on then
    since = models.DateTimeField(auto_now_add=True)
    until = models.DateTimeField()
    by = models.CharField(max_length=100)
    why = models.CharField(max_length=200)
    cleared_at = models.DateTimeField(null=True, blank=True)  # when it was ended before `until`, None when it was not
    cleared_by = models.CharField(max_length=100, blank=True)
    cleared_why = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["until"])]  # every page that offers a board asks for those that run

    def __str__(self):
        return f"{self.label} until {self.until:%Y-%m-%d %H:%M} UTC, by {self.by}: {self.why}"
