# What fpgas-verify sends to the site

As of 2026-10-03. Four points were corrected on 2026-12-28 against current main: the number of kinds of boot event,
the two function names in the table of what the site reads, and `pcie-other` in the titles. The rest stands as of
2026-10-03.

On every boot, `fpgas-verify` on each Pi sends eight kinds of boot event to
the site over MQTT. Each carries a flat `detail` of string key/value pairs:
the check starting, each board it found (`board` + `variant`), who each board
is, each test, and a final `pass` / `fail` / `missing` / `changed` / `error`.

The Pis on welland run `fpgas-online-verify 0.0.post771`. Main has moved on
since (the `fpga-identity/1` schema landed on 2026-10-02), so where the two
differ, this page says which one it describes.

## At a glance

```
fpgas-verify ──> fleet-event ──> fleet_consumer ──> BootEvent table
(every Pi boot)  (MQTT, QoS 1)   (on the gateway)   (every event kept)
                                                          │
             ┌──────────────────────────┬─────────────────┴──────────┐
             v                          v                            v
        Port gate and              hwid labels                /fleet/<serial>/
        board names                (fpga-identity/1           (current boot,
        (pibfpgas pages)           events only)               shown raw)
```

## Boot events

The events below come in send order. The last column counts each one in
welland's database on 2026-10-03, which holds events since 2026-05-18.

| Stage | When it is sent | Detail keys | On welland |
| --- | --- | --- | --- |
| `fpga-verifying` | First, as the check starts | `started_at` (ISO time, UTC) | 129 |
| `fpga-board-found` | Once per board found, before any test | `board`, `variant`, `where` (PCI slot, USB path or JTAG IDCODE) | 35 |
| `fpga-no-board` | Instead of the above, when nothing is found | `reason` | 7 |
| `fpga-board-identified` | Once per board, after it is probed | who the board is: see below | 18 (Acorns only) |
| `fpga-test-started` | Before each test | `test` (main adds `board`) | 189 |
| `fpga-test-finished` | After each test | `test`, `result`, `reason` (main adds `board`) | 187 |
| `fpga-verified` | Last, always, even if the check crashed | `result`, `mode`, `reason`?, then per board `board<i>` = `"<board> <variant> <result>"`, `board<i>_tests`, `board<i>_reason`, `board<i>_bitstreams`, `board<i>_state_*`, `board<i>_identity_*`, and `changed<j>` | 209 |

Each event is one `fleet-event <stage> --detail k=v ...` call
(fpgas.online-setup-pi `fleet-scripts/fleet_event.py`). It publishes
`{"stage", "boot_id", "ts", "detail"}` with QoS 1 to
`fpgas/<site>/pi/<serial>/event`. The site's `fleet_consumer` stores it as a
`BootEvent` row. Values are always single-line strings; `-` means "read, and
none". A broker that does not answer within 15 s stops the progress events,
but `fpga-verified` is still tried.

`fpga-verified` results:

- `pass`: every board passed every test.
- `fail`: a test failed. `board<i>_reason` says which.
- `missing`: no installed board type was found (seen on the Orange Pi ports
  p18 to p24).
- `changed`: a board's identity or flash differs from the last recorded
  state.
- `error`: `fpgas-verify` itself failed.

An `fpga-verified` from pi-sw2-p46 on 2026-10-03, as stored (shortened):

```json
{"result": "pass", "mode": "auto",
 "board0": "acorn cle-215+ pass",
 "board0_tests": "pcie-link=pass pcie-bar0=pass jtag=pass flash=pass ddr=pass p2-uart=pass p2-serial=pass scratch=pass p2-gpio=pass",
 "board0_bitstreams": "vivado-bitstreams-acorn-pcie-20261001-ge568a408e7bd",
 "board0_identity_variant": "cle-215+", "board0_identity_dna": "0x54b48664b04854"}
```

## Boards found on welland

Every Pi with a board sends `fpga-board-found` each boot, naming the board
for every board type. (The board pages take the name from `fpga-verified`
instead, which is sent even when the progress events are lost: see "What the
site reads".) Only the Acorn sends
`fpga-board-identified` in the deployed version. Each host's newest boot, on
2026-10-03:

| Hosts | `board` | `variant` | `where` | Newest result |
| --- | --- | --- | --- | --- |
| pi-sw2-p46, pi-sw2-p47 | `acorn` | `cle-215+` | `0001:01:00.0` (PCI) | pass |
| pi-sw1-p38, pi-sw2-p37 | `acorn` | `-` (variant not known) | `0001:01:00.0` (PCI) | fail |
| pi-sw2-p9, p10, p12, p15 | `arty` | `a7-35` | `1-1.4` (USB) | fail |
| pi-sw1-p10, p12, p14, p16, p18 | `netv2` | `a7-35` | `0x0362d093` (JTAG IDCODE) | fail |
| pi-sw2-p33, p35, p36 | `tt` | `tt-fpga` | `1-1.2` (USB) | fail |
| pi-sw1-p17 | `fomu` | `evt` | `1-1.1.3` (USB) | pass |
| pi-sw2-p18 to p24 | (sends `fpga-no-board`) | | | missing |

`fpgas-verify`'s own status script (`scripts/collect_verify_status.py`
`BOARD_TITLES`) titles the `board` key: acorn → Acorn, arty → Arty A7,
netv2 → NeTV2, tt → TT FPGA, fomu → Fomu EVT, pcie-other → Unrecognised PCIe FPGA.

## fpga-board-identified

The deployed version sends this only from the Acorn, with no `schema` and no
`kind`. The site's label-input builder (`fleet/hwid.py`) requires both, so it
drops every one of these events today. Main sends it for every board type, in
rpi-hwid's field names.

| | Deployed (0.0.post771) | Main (since 2026-10-02) |
| --- | --- | --- |
| Boards that send it | Acorn only | Every board type |
| `schema` | absent | `fpga-identity/1` |
| `kind` | absent | rpi-hwid kind: `acorn`, `arty`, `netv2`, `tt`, `fomu`, `pcileech`, `unknown-fpga` |
| How a board is told apart | `board`, `variant`, `bdf`, `pci_ids`, `subsystem` | `board`, `variant`, `bdf` / `usb` / `serial` (TT: `usb_serial`) |
| Chip identity | `dna`, `idcode`, `identifier`, `build` | `dna`, `idcode` plus decoded `idcode_*`, `identifier`, `build`, `soc_model` |
| Flash | `flash_part`, `flash_jedec`, `flash_unique_id` | `flash`, `flash_jedec`, `flash_extended_id`, `flash_sfdp`, `flash_uid` (+ bits, state, note), `flash_size_bytes`, `flash_status`, `flash_config`, `flash_quad`, `flash_source` |
| Tiny Tapeout | n/a | `usb_serial`, `mcu`, `shuttle`, `chip`, `repo`, `commit`, `demoboard`, `demoboard_version`, `sdk` |
| A read that failed | absent | `<field>_error` with the reason |

On main, a key that is absent was not read, and `-` was read and is none.
`docs/identity.md` in fpgas.online-test-designs has each field's type.
pi-sw2-p46's event on 2026-10-03 (deployed version):

```json
{"board": "acorn", "variant": "cle-215+", "bdf": "0001:01:00.0",
 "pci_ids": "10ee:7021", "subsystem": "1e24:021f",
 "identifier": "fpgas-online Acorn PCIe SoC cle-215+ 2026-10-01 15:34:49", "build": "operational",
 "dna": "0x54b48664b04854", "idcode": "0x3636093",
 "flash_part": "S25FL256S", "flash_jedec": "0x010219", "flash_unique_id": "edcbeececb2b2a88b04f914d2e46af90"}
```

## What the site reads

The `/fpgas/` pages come from fleet registration alone: no table of Pis or
boards is kept. A Pi is listed when its registered hostname names a port
(`pi-sw<s>-p<p>`, or `pi<p>` at a flat site), it is the newest machine on
that hostname, it is online with a status beat in the last 3 minutes, and
its FPGA check passed in the boot it is running now.

| Site code | Reads | Uses it for |
| --- | --- | --- |
| `fleet/services.py` `machine_hosts()`, `checked_in()` | the registration's hostname (and the [stamp](#messages-stamped-with-their-switch-port), when there is one); the status beat's `online` and arrival time | Which machine is on each port, and whether it is there now |
| `fleet/services.py` `offered_checks()` | `fpga-verifying`, `fpga-verified` `result`, current boot only | Which Pis `/fpgas/` lists and serves pages and uploads for |
| `fleet/services.py` `fpga_checks()` | `fpga-verified` `board<i>` and `board<i>_identity_*`, current boot only | The board name on `/fpgas/` and each board page, and which boards are shown: a Tiny Tapeout board only when its variant is `tt-fpga` (`pibfpgas/pis.py` `listed()`) |
| `management/fpga.py` `board_tests()` and the functions beside it | `fpga-verified` `board<i>_tests`, `board<i>_reason` and the other `board<i>_*` fields about its tests | Each board's checks on the management pages |
| `ttsite/boards.py` `why_no_controls` | `fpga-verified` `board<i>_tests`, `board<i>_reason`, current boot only | What a Tiny Tapeout board's page says when the board is not offered |
| `fleet/services.py` `found_boards()` | `fpga-board-found` `board`, `variant`, `where`, current boot only | Nothing on the board pages any more; the events are still stored and shown on `/fleet/<serial>/` |
| `fleet/hwid.py` `fpga_boards()` | `fpga-board-identified` with `schema` `fpga-identity/1` | rpi-hwid label documents |
| `fleet/consumer.py` `_bridge()` | the stage name of every event | A `piview: <stage>` line in that Pi's status log (group `pistat_<hostname>`) |
| `/fleet/<serial>/` page | every event of the current boot | Shown raw, for debugging |

Not read anywhere yet: `fpga-no-board`'s reason.

The broker takes anonymous messages from any Pi on the site LAN, so the
listing is only as trustworthy as that (fpgas.online-infra#196). The
addresses the site reaches (upload, ping, ssh) derive from the port's
hostname, never from anything a message says.

## Messages stamped with their switch port

This is off, and changes nothing while it is off. It is for a gateway whose broker has a listener of its own for each
switch port, which puts the port before every topic its Pi publishes:

```
port/pi-sw2-p47/fpgas/<site>/pi/<serial>/<kind>
```

The Pi cannot choose that part, the stamp. `FLEET_MQTT["port_prefix"] = True` makes the site believe it. Turn it on only
together with those listeners: without them anybody on the site LAN can publish such a topic. Solve
[issue 246](https://github.com/fpgas-online/fpgas.online-site/issues/246) first: a Tiny Tapeout board that is moved to
another Pi stays with the old one for as long as that keeps running. While it is off, the site ignores every `port/...`
topic.

**It protects only once the Pis cannot reach the broker's plain listener.** What arrives there has no stamp, and the site
goes on taking it. Until then a Pi can still forge the messages of a Pi that has no stamped record, and the gateway's own
records (`fpgas/<site>/gw/port`, `gw/lease`, `gw/netboot`).

With the setting on (the code is `fleet/ports.py`):

- **One record for each port and serial number.** A stamped message reads and writes only the record of its own port. It
  never takes over a record of another port, or one with no stamp.
- **What is refused, and logged:** a stamp that is no access port in the switches file, a registration that names another
  host than its stamp, a payload that is not what the fleet agent sends, and any stamped `gw` topic. A host name that the
  Pi could not read (null) is taken: the stamp says the port.
- **Who speaks for a port:** a stamped record before one with no stamp, then the one heard from last.
- **History:** when a Pi has registered with a stamp on the port that its record with no stamp names, the old record is
  history. The lists leave it out.
- **A lease** belongs to the stamped record on the port that the gateway's record names, if that has the MAC. Otherwise it
  belongs to a record with no stamp that has the MAC and names that port. A MAC alone decides nothing: a Pi
  says which MAC it has.
- **A Tiny Tapeout board** stays with the Pi that has reported it longest. It leaves that Pi when the Pi's own check finds
  no board, reports other boards instead, or when the Pi has been silent for 6 hours. So after a board moved, its page
  can stay with the old Pi until the old Pi has run its check again. Two things are left
  open, as the serial number of a board is only what a Pi says: a Pi can claim a board that no other Pi has at that
  moment, and keeps it then; and a Pi that was silent for 6 hours gets its board back as soon as it is heard again (one
  status is enough), also when the board was moved meanwhile.
- **The newest Pi root**, which marks older ones on `/fleet/`, is the newest that Pis on two ports report.

A serial number is then no name of one machine, and the addresses say which is meant:

| Address | With one record | With more than one |
| --- | --- | --- |
| `/fleet/SERIAL/` | that Pi's page | a list of the records, with the word conflict when more than one port reports the serial number now |
| `/fleet/SERIAL/?port=pi-sw2-p47` | that record's page, or 404 | the same |
| `machine.json`, `rpi-hwid.json`, `label.png`, `label.pdf` under it, without `?port=` | the answer | 409, unless all the others are history |

`?port=` with nothing after it means the record with no stamp. Every link on the site names the port.

**Turning it off again** brings back the records with no stamp, as they were left. The stamped records stay in the
database and are not shown. A Pi that has only a stamped record is missing until it registers again.

A Pi that is moved to another port gets a new record there. The old one stays on `/fleet/` as missing.

### The migration

Migration `fleet.0010` adds the column for the stamp and drops the rule that a serial number is unique. SQLite
builds the table of the Pis again for that, and leaves the table of their events alone. With 200 Pis and 300,000 events
(a file of 261 MB) it took 0.2 to 0.4 seconds. The whole file is locked meanwhile. The consumer waits up to 5 seconds for a
lock, and in the measurement it waited at most 0.24 seconds and lost no message. A migration that stops with "database is
locked" has changed nothing: run it again. That happened only backwards, with a write every 5 ms. Until the deploy
restarts the services, the old code goes on working with the new table.

Backwards, it stops when a serial number has records of more than one port, changes nothing, and lists them: delete the
ones that are not to be kept, then run it again. With one record each it goes back, stamped or not.

## Sources

- fpgas.online-test-designs `7ee3a5e` (main, 2026-10-03):
  `verify/src/fpgas_online_verify/runner.py` (`EVENTS`, `details()`, `run()`),
  `identity.py`, `core.py` (`flatten()`, `publish()`),
  `scripts/collect_verify_status.py` (`BOARD_TITLES`), `docs/identity.md`.
- fpgas.online-setup-pi main: `fleet-scripts/fleet_event.py`.
- fpgas.online-site `e00e8dc` (main): `fleet/consumer.py`,
  `fleet/services.py`, `fleet/hwid.py`, `fleet/views.py`, `pibfpgas/views.py`.
- welland's gateway on 2026-10-03: the `BootEvent` table, read through
  `manage.py shell`, and the NFS root's dpkg database.
