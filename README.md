# fpgas.online-site

Django web application for the [fpgas.online](https://fpgas.online) FPGA-as-a-Service platform.

## Overview

This is the web frontend that lets users interact with remote FPGA boards. It provides real-time board status, demo execution, file uploads, and PoE switch management through a browser interface.

## How it fits together

[The web application](docs/webapp.md) is the start of its documentation:

- [The parts](docs/webapp/parts.md): the programs, the Django apps, the two host names, how a board gets onto the site, the video, and where to look when something fails.
- [The URLs](docs/webapp/urls.md): what each URL does, what serves it, and what its answers mean.
- [What a deploy does](docs/webapp/deploy.md): what is installed and written on the gateway, and what restarts.

[Using a board](docs/using.md) is for a visitor: [the board page](docs/using/board-page.md), [the camera](docs/using/camera.md), [how to reset a board](docs/using/reset.md) and [how to reach a board with your own ssh client](docs/using/own-ssh-client.md).

## Which switch ports can be switched

[The URLs](docs/webapp/urls.md#which-switch-ports-can-be-switched) says which ports the PoE endpoints (`/snmp/`) act on and how long a port is held. The rule is code: `pibfpgas/poe.py`, named by `SNMP_SWITCH_PORT_POLICY` in `pib/settings.py`. The hold times are `SNMP_SWITCH_ON_AFTER_OFF` and `SNMP_SWITCH_OFF_AFTER_ON`, which fpgas.online-poe reads.

The site also power cycles a port by itself, in one case: [A power cycle by the site itself](docs/webapp/parts.md#a-power-cycle-by-the-site-itself). Each one is a `SitePowerCycle` row; attempts the switch did not confirm end after three.

## Fleet consumer and the switch dashboard

`manage.py fleet_consumer` (a systemd service on the gateway) subscribes the Pis' and the gateway's topics on the site's MQTT broker (`FLEET_MQTT`) and feeds every message through `fleet.consumer.dispatch`; anything that is not exactly the agreed shape is logged and ignored:

| Topic | From | Stored as |
|-------|------|-----------|
| `fpgas/<site>/pi/<serial>/registration`, `status`, `event` | the Pi's fleet agent | `Machine`, `HardwareSnapshot`, `BootEvent` |
| `fpgas/<site>/gw/port` | the gateway's switch poller (`switch_poller`, fpgas.online-poe) | `GatewayRecord` kind `port`: `{"schema": 1, "switch", "port", "hostname", "link": "up"\|"down"\|"bounced", "at"}` |
| `fpgas/<site>/gw/lease` | the gateway's dnsmasq script | `GatewayRecord` kind `lease`: `{"schema": 1, "switch", "port", "hostname", "at", "event": "add"\|"old"\|"del"\|"released", "family", "address", "mac", "server", "lifetime_s", "acked_at", "expires", "interface", "cause"?}` |
| `fpgas/<site>/gw/netboot` | the gateway's dnsmasq script, for each main boot file it has sent (firmware, configuration, kernel, initramfs) | `GatewayRecord` kind `netboot`, one row a port, updated in place. Received: `{"schema": 1, "switch", "port", "hostname", "at", "file", "bytes", "address", "interface"}`; stored: `{"file", "kernel_at"}` and the time |

A gateway record is valid only if its `hostname`, when given, is `pi-sw<switch>-p<port>` of its own `switch` and `port`, its `acked_at` is an ISO 8601 time with an offset or null, and its `expires` is seconds since the epoch or null (anything else is logged and ignored). It is matched to its `Machine` by MAC (the registration's `machine.macs`); only a record with no MAC (a v6 `released` record) falls back to the newest machine registered on its hostname. A record with a MAC no machine has (a visitor's laptop on a board's port) is stored with no machine, so its ack is never credited to the Pi on that port. `fleet.services.latest_gateway_lease(machine)` gives the newest lease record for a machine; `old` comes on every renewal, so its `doc["acked_at"]` is the gateway's last DHCPACK to it.

With `FLEET_MQTT["port_prefix"]` on (off by default), the consumer also takes the Pis' messages in the form `port/<port>/fpgas/...`, and what a Pi says then counts only for the switch port it came from: [Messages stamped with their switch port](docs/verify-events.md#messages-stamped-with-their-switch-port). A record of the gateway in that form is refused.

The netboot records say how far booting got on a port, which is all there is to see of a device that never registers. `boot` of a board port in `/management/switches.json` has the last file sent and its time, whether a kernel was sent in that boot and, where the device on the port is not registered, the last lease to an unregistered device; the same in words is in the title of the page's "not registered" mark. Another boot begins with `bootcode.bin`, with the first file after a DHCPACK on the port, or `fleet.services.NETBOOT_GAP_SECONDS` after the last file. What the records cannot say: which device asked (after a swap the port's records can still be the old device's: look at the times); a request dnsmasq could not answer (no record), and one the device gave up at its very start, which dnsmasq counts as sent. The time is when the gateway's script ran, a little after the transfer. When many boards boot at once dnsmasq hands the files over minutes late and not in order, so the last file, and whether a kernel was sent, can then be wrong until the port's next boot.

Each stored port or lease record also goes out live: a line in the board page's status log (`switch: link down`, `dhcp: old 10.2.9.2 aa:bb:cc:dd:ee:ff`), and each port record to the switch dashboard (`/management/switches/`) on `ws/switches/`, which draws the port's new link state at once. The dashboard's 15 s refresh stays as the fallback (it reads through a 15 s server cache), and the page is complete without JavaScript. Because that reading can be older than the change, `switch-events.js` keeps each pushed record per (switch, port) and draws it again after every refresh (and after a PoE button press) until a reading that started at or after the record (the switch's `read_from_ms` in `switches.json`, when the read that gave its ports began; `""` for a switch not answering, whose records are kept) arrives, when the reading replaces it. A PoE or link press is kept the same way, until a reading that started after the PoE service's confirmation time (`at` in its answer): from the press the button shows the state pressed for (the PoE admin state, never the PoE detection status, which lags an off by seconds) with the twirl, and the hold's countdown shows only once such a reading has arrived; with none in 90 s the twirl stops and an error toast says so, as it does for a press the site has not answered in 30 s. A PoE press asks no question first; disabling a link still does. `SWITCH_POLLER_SITE`, `SWITCH_POLL_SECONDS` and `SNMP_SWITCH_LEASE_RELEASE` in `pib/settings.py` configure the poller.

Gateway records are pruned as they arrive (at most once per 10 minutes per process; a prune that fails is logged and does not stop the record being pushed): for each (site, kind, switch, port) the newest record is kept, plus everything from the last `GATEWAY_RECORD_DAYS` days (default 7; overridable in `local_settings.py`).

## The Tiny Tapeout site

[The parts](docs/webapp/parts.md#two-sites-in-one-process) says how one process serves the Tiny Tapeout site and the site's own name. The host name of the Tiny Tapeout site is the setting `TTSITE_HOST`.

### Which boards the Tiny Tapeout site shows

The boot check on each Pi (fpgas-verify) is the authority on what is connected. The site shows every Tiny Tapeout board some registered Pi's check reported, and takes everything about it from that report and from the Pi's own registration, at the moment of the request (`ttsite/boards.py`, over `fleet.services.reporting_machines`):

- **What the page offers** follows the device the check reported in the boot its Pi is running now: a board that said it carries the FPGA breakout (`chip` `fpga`) gets the Commander, the gallery and upload; a board with a Tiny Tapeout chip gets the Commander; a board the check found and could not read gets a page that says so, with the check's own reason; a board whose Pi is restarting, is running its check, has stopped reporting or did not find the board this boot gets a page that says that. The camera and Reset are on every one of those pages. A board that somebody holds (`manage.py board_hold`, [docs/webapp/parts.md](docs/webapp/parts.md#keep-a-board-from-visitors-for-a-while)) has neither controls nor Reset there until the hold ends. A board stays its Pi's until a check on that Pi names another board. The report's `variant` is not asked, because the check calls every Raspberry Pi USB device `tt-fpga` before reading it ([fpgas.online-test-designs issue #124](https://github.com/fpgas-online/fpgas.online-test-designs/issues/124)).
- **Where the board is** is the hostname its Pi registered: its address, its camera and its switch port for Reset follow from that. No file says which board is on which port, so a board moved to another port keeps its page and what the page offers (uploads are kept on the Pi, so a board moved to another Pi leaves those behind). A board several Pis name is on the one whose report came last, whatever each Pi is doing now; a board put back on a Pi without restarting it is found there at that Pi's next check.
- **No list is needed.** Every reported board has the address `/board/tt-<usb serial>/`, with every feature of its kind; where a row names the board, that address redirects to the row's.
- The Commander's WebSocket, `/ws/board/<slug>/serial`, is answered by Django with `X-Accel-Redirect: /_tt-serial/<the Pi's address>`; nginx has one internal location of that name that proxies to the Pi's bridge (fpgas.online-infra, `roles/ttsite`).

The catalogue (`ttsite.models.Board`) only adds words: a row names a board by its USB serial (the value on its label) and gives it a page address, a title and a description. A row of kind `asic` with a shuttle and no serial is about that chip: every reported board that carries the chip gets its words, and the row has a tile of its own only while no reported board carries the chip. Any other row without a serial is a page about a board that is not here yet. The fleet broker takes reports from anything on the site LAN, as the welland pages already assume: `ttsite/boards.py` says what that lets a report do here and what bounds it. Rows are loaded from `/etc/fpgas-online/tt-boards.yaml`, which is rendered on the host by the [fpgas.online-infra](https://github.com/fpgas-online/fpgas.online-infra) Ansible `ttsite` role:

```bash
uv run python manage.py ttsite_loadboards /etc/fpgas-online/tt-boards.yaml --prune
# on the deploy host:
/srv/www/pib/venv/bin/python manage.py ttsite_loadboards /etc/fpgas-online/tt-boards.yaml --prune
```

`--prune` deletes rows whose slug is absent from the file; it refuses to run against an empty `tt_boards` list unless `--allow-empty` is also given. A file from before the catalogue was by USB serial (with `switch`, `port`, `enabled` and `commander`) still loads; those keys are not read.

The `TTSITE_COMMANDER_VERSION` setting (also in `pib/settings.py`, overridable in `local_settings.py`) pins the embedded [Commander fork](https://github.com/fpgas-online/tt-commander-app) bundle version under `STATIC_URL`; when it is empty the board pages show a "bundle not deployed" notice instead of the Commander embed. `TTSITE_COMMANDER_LEGACY_VERSION` pins the older bundle in the same way, for a board that reports an SDK older than 2; no catalogue key chooses the bundle.

An FPGA emulation board's page also has a design gallery, an "Upload your own bitstream" form and, where `TTSITE_LIBRARY_BASE_URL` is set, the VGA library. They call the `/api/board/` URLs, which pass most requests on to the `fpgas-tt` daemon on the Pi (port 8765): [the URLs and their answers](docs/webapp/urls.md#tinytapeoutfpgasonline).

After a successful Run/upload the page calls the Commander embed's
`refreshDesigns()` (embed bundle >= 0.2.0; older bundles are tolerated), so
`TTSITE_COMMANDER_VERSION` should be `0.2.0` or newer for FPGA boards.

## Tech Stack

- Django 4.2+
- Django Channels with Daphne (ASGI, WebSocket support)
- Redis (channel layer backend; how long a switch port is held; the VGA library load lock)
- nginx (reverse proxy)
- gunicorn with uvicorn's worker class (the HTTP pages, over ASGI)

## Installation

```bash
pip install git+https://github.com/fpgas-online/fpgas.online-site.git
```

Or for development:

```bash
git clone git@github.com:fpgas-online/fpgas.online-site.git
cd fpgas.online-site
pip install -e .
```

## Deployment

The `site` role of [fpgas.online-infra](https://github.com/fpgas-online/fpgas.online-infra) installs the tip of `main` on the gateway, with the package versions in `gateway-requirements.txt`; a merge alone deploys nothing. [What a deploy does](docs/webapp/deploy.md) says what is installed, where the settings live and what restarts.

The wheel ships the `pib` project package (`settings.py`, `urls.py`, `asgi.py`, `asgi.base.py`) alongside the Django apps. `pib/local_settings.py` is gitignored and is never packaged -- it only ever exists on the deploy host. `tests/` is excluded from the wheel.

## Directory Structure

```
pib/                          Django project (settings, urls, asgi)
pibfpgas/src/pibfpgas/        Board list and board pages
pistat/src/pistat/            Status log (views and WebSocket consumers)
pibup/src/pibup/              File upload
ttsite/src/ttsite/            Tiny Tapeout site
fleet/src/fleet/              Registry of Pis, MQTT consumer, label files
management/src/management/    Management pages and the Pis' pages
docs/webapp.md, docs/webapp/  The web application's pages on docs.fpgas.online
docs/using.md, docs/using/    What a visitor does with a board, on docs.fpgas.online
manage.py                     Django management script
pyproject.toml                Package configuration
```

## Linting

- **ruff**: blocking

## Related Repos

- [fpgas.online-poe](https://github.com/fpgas-online/fpgas.online-poe) -- PoE switch management (dependency)
- [fpgas.online-infra](https://github.com/fpgas-online/fpgas.online-infra) -- Ansible deployment
- [fpgas.online-setup-pi](https://github.com/fpgas-online/fpgas.online-setup-pi) -- Pi-side status reporter scripts

## License

Apache 2.0
