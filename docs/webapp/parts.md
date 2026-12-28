---
type: explanation
owner: fpgas.online-site maintainers
reader: someone who runs a site and wants to know which part serves what
review: 2027-01-12
---

# The parts of the web application

This page explains which part of the web application does what on a site's gateway, and where to look when one fails.
The web application is one project in Django, a Python web framework. It serves the board pages, the Tiny Tapeout pages
and the management pages. The page describes the gateway that fpgas.online-infra deploys;
[Where ps1 differs](#where-ps1-differs) is below. Each URL is on [The URLs of the web application](urls.md).

## The path of a request

The web server, nginx, takes every request, decrypts it and chooses a program by the path.

| Program | What it is | systemd unit | Where nginx finds it | What it answers |
|---|---|---|---|---|
| nginx | The web server | `nginx.service` | files on disk | The slower video, `/live/`, and the static files |
| gunicorn | Runs Django for ordinary requests | `gunicorn.service` | `/run/gunicorn.sock` | Every page Django makes |
| daphne | Runs Django for WebSockets, the connections a page keeps open | `daphne.service` | port 8085 | The status lines and link changes, under `/ws/` |
| webssh | A terminal in a web page | `wssh.service` | port 8888 | The board page's terminal, `/wssh/`: an ssh session to the Pi, as `pi` |
| mediamtx | A video server | `mediamtx.service` | port 8889 | The low-latency video, `/cam/`, where the site has it |

Four more programs on the gateway work behind these:

| Program | What it is | systemd unit | What it does here |
|---|---|---|---|
| mosquitto | A broker for MQTT, a protocol for short messages | `mosquitto.service` | Takes the messages the Pis send about themselves |
| `fleet_consumer` | A command of the web application | `fleet-consumer.service` | Reads those messages, stores them, and passes the boot stages to the open pages. It also [power cycles a Pi's port by itself](#a-power-cycle-by-the-site-itself) in one case |
| redis | A store in memory | `redis-server.service` | Holds what several processes share |
| nginx-rtmp | The RTMP server: an nginx of its own, apart from the web server | `nginx-rtmp.service` | Takes the camera streams the Pis send and writes the slower view's files. mediamtx takes a stream from it while someone watches |

gunicorn and daphne are separate processes, so they pass messages to each other through redis. An example is Reset on a
board's page. A gunicorn process switches the port and hands a line for that board to redis. Through daphne the line
reaches every browser with the page open. There it appears in the status log: the text box below the camera and the
terminal.

## The Django apps

| App | What it does | What it stores |
|---|---|---|
| `pibfpgas` | The board list and the board pages under `/fpgas/`. It also decides which switch ports can be switched. | nothing |
| `pistat` | The status log of a board page. It sends a Pi's boot stages, the answers to a ping and the visitors' lines to the open pages. | nothing |
| `pibup` | The upload form. It copies the file to the Pi over ssh, into `Uploads`. | nothing |
| `ttsite` | The whole Tiny Tapeout site, and the calls it passes to the `fpgas-tt` daemon on a Pi. | the Tiny Tapeout catalogue |
| `fleet` | The registry of Pis: what each one registered, and what its boot check reported. It also serves the label files. | the Pis, the hardware each one reported, their boot events, the gateway's port, lease and netboot records, the power cycles the site has done by itself, and the boards held from visitors |
| `management` | The management pages, `/management/`, and the pages of the Pis, `/fleet/`. | nothing |
| `snmp_switch` | Power and link of a switch port, `/snmp/`, and the poller that reports link changes. | nothing |

`snmp_switch` comes from [fpgas.online-poe](https://github.com/fpgas-online/fpgas.online-poe), which the web application
installs as a dependency. The other six are in fpgas.online-site.

The stored tables are in one SQLite file, `/srv/www/pib/db.sqlite3`. What several processes share is in redis: messages
to the open pages, the holds on switch ports, and the lock on a library load.

## A power cycle by the site itself

An Acorn's FPGA can keep its old design when its Pi restarts. The Pi's boot check then fails its `power-cycle` test, and
`fleet_consumer` power cycles the Pi's switch port once, or up to three times when the switch does not confirm it. It does so again only after that test has passed. The page of
the Pi under `/fleet/` says when it was done and why.

Only the first check of a boot counts, and only in the 15 minutes after the Pi started. A check that a visitor runs later
starts nothing. While the file `/etc/fpgas/no-site-power-cycle` exists on the gateway, the site does none of this. The
code is `fleet/recovery.py`.

## Two sites in one process

One Django process serves the site's own name, such as `welland.fpgas.online`, and `tinytapeout.fpgas.online`. For each
request it compares the host name with the setting `TTSITE_HOST`. On a match the request uses the URLs of `ttsite`; on
any other name it uses the site's own.

A site without the Tiny Tapeout pages keeps the setting empty, its default. Its pages then link to none, and a Tiny
Tapeout FPGA board's page has the upload form like any other board's.

Three more settings hold what is particular to one site: where it is, and whom to write to. Each is empty by default,
and an empty one leaves its words or its link out of the pages:

| Setting | At welland | Where a visitor reads it |
|---|---|---|
| `SITE_PLACE` | `Welland, South Australia` | The first lines of the Tiny Tapeout site, and the foot of each of its pages |
| `SITE_PLACE_SHORT` | `Welland` | "Where now" on a Tiny Tapeout board's page, before the Pi's hostname |
| `SITE_CONTACT_EMAILS` | a list of e-mail addresses | "Help out!" on the list of boards writes to them |

Where the setting `UNDER_CONSTRUCTION` is on, whole HTML pages on both names carry an "under construction" banner. The
pages under `/admin/` do not. A visitor who closes the banner does not see it for a week.

## How a board gets onto the site

No file lists the boards. Each Pi registers itself at boot and sends its messages to mosquitto on the gateway.

```text
Pi ──MQTT──> mosquitto ──> fleet-consumer ──> database ──> gunicorn ──> the list and the pages
                                 │
                                 └──> redis ──> daphne ──> the status log of an open page
```

A Pi's hostname says where it is. The site reads two forms: `pi-sw2-p46` is switch 2, port 46, and `pi9` is port 9 of a
single switch. The Pi's address, its camera stream and its `ssh` port on the gateway all follow from that name.

The list at `/fpgas/` shows a Pi when every row of this table holds. To find out why a board is missing, open `/fleet/`
and find its Pi. The Offered column has a ✗, and the reason shows when the pointer is on it.

| What must hold | When it does not |
|---|---|
| The Pi has registered | It has no row in `/fleet/`: see [When a Pi does not boot](https://docs.fpgas.online/en/latest/setup/netboot/not-booting.html) |
| It is online, and its last status message is at most three minutes old | The reason is "stopped checking in", or "missing" after six hours |
| Its FPGA check passed in the boot it is running | The reason says the check is running or has not started, or names what failed |
| It is not on the gateway's [setup port](https://github.com/fpgas-online/fpgas.online-infra/blob/main/docs/pi/setup-port.md) | The reason is "setup port" |
| Its hostname has one of the two forms, with no zero before a number | The reason is "no visitor page" |
| No other Pi with the same hostname was heard from later | The list shows the later Pi |
| At least one board it reported is shown on this site | The reason is "no visitor page", or the ✓ leads to the Tiny Tapeout site |

The last row is about Tiny Tapeout boards. The list shows one only when its report gives the variant `tt-fpga`, the FPGA
demo board, and does not contradict itself. Every other kind of board is shown. A Pi whose check passed and named no
board is on the list too.

The Tiny Tapeout site shows every Tiny Tapeout board that some Pi's check reported with a USB serial number, offered or
not. The Commander appears when the Pi is offered and the check read what the board carries, and with it a second tab, a
Linux shell on that Pi. The shell starts when its tab is first opened. The designs and the upload need an FPGA demo board
as well. [The README](../../README.md#which-boards-the-tiny-tapeout-site-shows) has the rest,
and what the catalogue adds.

## The video

Video never passes through Django. A Pi sends its camera's stream to the RTMP server, `nginx-rtmp.service`, on port 1935, over RTMP, a protocol for
sending live video. The gateway takes a stream only from its own network of Pis.

The slower view is HLS: short files of video and a playlist that names them. Both are in `/srv/streams/hls/source`, a
plain directory on disk. The RTMP server writes them there, and the web server serves them at `/live/`. The playlist covers the last ten
minutes, which is what lets a visitor rewind. The files on disk cover about twice that, up to about 300 MB a camera.

The low-latency view is WebRTC, a browser's own way to play live video. mediamtx offers it where the gateway defines
`webrtc_additional_hosts`. It takes the stream from the RTMP server only while someone watches. The browser sets the connection up
through `/cam/`, and the video then goes straight from mediamtx to the browser, on port 8189.

Django only writes the two addresses into the page. The page starts with the slower view and swaps to the low-latency
one when that gives a picture. [The camera on a Pi host](https://docs.fpgas.online/en/latest/setup/pi/camera.html)
covers the Pi's side.

## If something fails

`HOST` is the Pi's hostname and `ADDRESS` its address. The commands run on the gateway, except where the row says
otherwise. On the gateway, `journalctl` needs `sudo`: without it, it prints "No entries" (runs on the welland gateway:
[the RTMP server](https://github.com/fpgas-online/fpgas.online-docs/issues/254#issuecomment-8142521076), [the other services](https://github.com/fpgas-online/fpgas.online-docs/issues/254#issuecomment-8142869311)). Errors of nginx are in `/var/log/nginx/pib-error.log` for the site's own name, and in
`/var/log/nginx/tinytapeout.fpgas.online-error.log` for the Tiny Tapeout site.

| What the visitor sees | What carries it | Where to look |
|---|---|---|
| No page opens at all | nginx | `sudo journalctl -u nginx` |
| Every page is "502 Bad Gateway" | gunicorn | `sudo journalctl -u gunicorn.socket -u gunicorn` |
| The list is empty | mosquitto, then `fleet-consumer` | `sudo journalctl -u mosquitto -u fleet-consumer` |
| One board is missing from the list | its Pi | `/fleet/`, as [above](#how-a-board-gets-onto-the-site) |
| The status log repeats "socket closed, reconnecting" | daphne, and redis behind it | `sudo journalctl -u daphne -u redis-server` |
| The status log says "reset failed" and a number | gunicorn, then the switch | [what the number means](urls.md#requests-to-snmp) |
| The terminal box shows "502 Bad Gateway" | webssh | `sudo journalctl -u wssh` |
| The terminal box opens and has no prompt | the Pi's ssh server | `timeout 3 bash -c 'echo > /dev/tcp/ADDRESS/22' && echo answers`; when it answers, press "Reconnect the terminal" on the page |
| "No camera picture from this board right now" | the camera and its service on the Pi | on the Pi: `journalctl -u fpgas-cam` |
| The video is black, with a rewind button | the low-latency view, which is connected and gets no picture | press rewind for the slower view: when that moves, `sudo journalctl -u mediamtx`; when it does not, the next row |
| The slower view stands still | the stream from the Pi to the RTMP server | `stat -c %y /srv/streams/hls/source/HOST.m3u8`, twice, 30 seconds apart: the time must move on; `sudo journalctl -u nginx-rtmp` |
| The slower view stands still while that file's time moves on | nginx to the browser, HLS | open `/live/HOST.m3u8` on the site; the nginx error log |
| Only the slower view, with no rewind button | mediamtx, or port 8189 between it and the browser | `sudo journalctl -u mediamtx`; whether port 8189 is open, UDP and TCP. Then press the page's video button, or reload the page: it stops trying after ten errors. At ps1 this is normal. |

While a Pi boots, its status log shows how far it got. A stage that does not come names the part to look at:

| Line in the status log | What has happened |
|---|---|
| `switch: link up`, `dhcp:` and an address | The switch port has a link, and the gateway has given the Pi its address |
| `piview: online` | The Pi has checked in. It does so again as long as it runs |
| `piview: network-online` | Its network is up |
| `piview: time-synced` | Its clock is set |
| `piview: ssh-up` | Its ssh server has started. The terminal of every open page connects again; on a Tiny Tapeout page, only a shell that was opened |
| `piview: cam-streaming` | Every open page starts its video again, the low-latency view and the slower one. |
| `piview: tt-daemon-up` | The `fpgas-tt` daemon for Tiny Tapeout boards has started |
| `piview: network-state` | The state of its network link has changed. The Pi's page under `/fleet/` has the details |
| `piview: fpga-verifying` | The check of its FPGA board has started |
| `piview: pi-identified` | The check has read which Pi this is |
| `piview: fpga-board-found`, or `piview: fpga-no-board` | The check has found a board, or none |
| `piview: fpga-board-identified` | The check has read which board it is |
| `piview: fpga-test-started` and `piview: fpga-test-finished` | One test of the board, so these come once for each test |
| `piview: fpga-verified` | The check has ended. `/fleet/` shows whether it passed |
| `piview: shutdown` | The Pi is shutting down |
| `piview: offline` and a reason | The Pi has shut down, or the gateway has lost it |

## Where ps1 differs

The gateway at ps1 is its operator's own install, described on
[The ps1 gateway and switch](https://docs.fpgas.online/en/latest/sites/ps1-gateway.html). The configuration that
fpgas.online-infra holds for ps1 differs from welland's in these points:

| | welland | ps1 |
|---|---|---|
| Hostname of a Pi | `pi-sw2-p46`: switch and port | `pi9`: the port of the one switch |
| Its address | `10.21.2.46` | `10.21.0.109`: 100 and the port |
| Its `ssh` port on the gateway | 24622 | 10922 |
| Its slower video | `/live/pi-sw2-p46.m3u8` | `/live/pi9.m3u8` |
| Low-latency video | yes | no |
| Tiny Tapeout site | yes | no |
| Switch ports that can be switched | every access port | only a port a Pi has registered on |

## Whether a deploy is in progress

While a deploy updates the boards' root, and for the wave of reboots after it, the boards restart one by one. The site says so at `/fleet/deploy-hold.json` and in a line at the top of `/fleet/`, so that the browser test does not test the site then (fpgas.online-e2e-tests issue 66). Nothing sets it: the site reads the two files that the update leaves in the root, as the fleet watchdog does, with the watchdog's own code (fpgas.online-poe, `fleet_watchdog.root`) and its own configuration (`FLEET_WATCHDOG_CONFIG`, `/etc/fpgas/watchdog.yml` on a gateway with switches):

- **held** while the update lock `etc/nfsroot-watchdog/update.lock` is there, and until the generation marker `etc/nfsroot-watchdog/generation` is older than the watchdog's `root_update_hold` (an hour unless its configuration says otherwise). With the marker, `until` says when it ends; with the lock, it ends when the lock goes. `alarm` is true when the watchdog alarms too: a lock older than a day or that does not say since when, a marker from the future;
- **not held** otherwise;
- **unknown** when it cannot be told: the configuration is missing or not one the watchdog would load, the root is not a root, or a file is there and cannot be read, or the marker holds no time. `error` says which. A reader treats it as a page it cannot read: never as "not held".

A site without the setting (no switches, so no watchdog: ps1 today) answers 404.

## Keep a board from visitors for a while

A board that works is offered to visitors. To keep one for a test or a repair, hold it, on the gateway in `/srv/www/pib/`, as the user the site runs as (it writes the database):

```
venv/bin/python manage.py board_hold set acorn-willow --minutes 45 --by fo-acorn --why "fallback test"
venv/bin/python manage.py board_hold list
venv/bin/python manage.py board_hold clear acorn-willow --by fo-acorn --why "test over"
```

Name the board by its label: the name, the value under it, or both, in any capitals. The hold:

- takes the board off the lists; its page, an upload and the Tiny Tapeout site say "held for maintenance until 11:45 UTC, in 42 min";
- lasts through restarts and boot checks, and goes with the board to another Pi. A board of the same type whose check cannot read its value counts as the held one on the Pi that had that last;
- leaves every other board alone. One `/fpgas/` page serves all the boards of a Pi that it shows, so those are held together; a Tiny Tapeout board of that Pi stays on its own site, with its upload. Ping is refused only when every board of the Pi is held;
- ends by itself, after 12 hours at most. `set` on a held board gives it a new end, also while the check reads no value, and no visitor gets the board in between;
- stops the site's own power cycle of its Pi after a failed `power-cycle` check. The site does not make up for it when the hold ends: press Reset then. A hold covers reports that arrive while it is set; it does not cover a boot that reports after it ended, which the site judges like any other boot, so that a board failing its check is not left so for a whole boot with nobody watching;
- is shown with who and why on `/fleet/` and in `/fleet/registry.json` and `/fleet/SERIAL/machine.json` (`held`), which are public.

**It is not a lock.** It does not stop a power cut, because every access port can always be switched. It does not stop somebody who has the ssh command, an open terminal or a Tiny Tapeout page that was open before. What is done on a held board has to survive both.

**Two cases where a held board is offered after all.** The hold knows the board by the value its check reads. Where a check reads none, the board counts as the held one only on the Pi that read it last (or the hold began on):

- moved to another Pi whose first check reads no value, it is offered there. "Read it last" looks back 60 of that Pi's reports: a Pi that sends more without reading the value (one that restarts over and over) keeps the board held only if the hold began there;
- when a check reads no value and calls the board by another type, it is not the held type, and it is offered. An Acorn card is reported as `acorn` with its DNA by both of fpgas.online's images, the normal one and the fallback; another type comes from another PCI ID (rpi-hwid calls a PCIe Screamer `pcileech`).

A test that relies on the hold has to know how its board is reported at each step: a card that answers on PCIe at none (it is dark) is a case of its own.

## Test the switch poller's power-on after a Reset

Where the gateway switches a port back on by itself after a Reset (fpgas.online-poe's `SNMP_SWITCH_OWED_ON_FINISHER`), the switch poller switches it on when that does not happen. `leave_port_off` is a test tool for that: it switches one port off, as a Reset's first half, and leaves the on to the poller. Run it on the gateway, in `/srv/www/pib/`, as the user the switch poller runs as, with the poller's environment (`/etc/fpgas/poe.env`), and first check with the board tool that nobody uses the Pi:

```
venv/bin/python manage.py leave_port_off --switch 2 --port 38 --label "Pi 5 1 GB 80ba29ff33528664" --leave-it-off
venv/bin/python manage.py leave_port_off --switch 2 --port 38 --switch-on
```

`--leave-it-off` refuses, and sends nothing to the switch, unless the machine the site's records place on the port carries exactly that label, is not offered, has reported no boards and has none on hold. It prints when the power went off and when its on is due, in UTC, the record of the owed on, and the line that switches the port on by hand. On a gateway that does not release leases (poe's `SNMP_SWITCH_LEASE_RELEASE` is not set) it refuses, and sends nothing to the switch. It waits for the port's lease release (cause `power-cycle`), whose published record is what makes the site count the cut. If the release did not finish, or its record was not published, it ends with an error that says which, when the switch poller switches the port on, and the line that switches it on by hand: the port is off all the same. `--switch-on` is the way out of a test: it says whose port it is by the site's records, and switches it on at once only where a power cycle owes the port an on, as `--leave-it-off` leaves it. A port somebody switched off on purpose owes none, and is refused: switch it on from the management page. Where the record was lost after a `--leave-it-off` (the store restarted), `--switch-on --even-without-record --label "<label>"` switches it on when the label matches the site's records.
