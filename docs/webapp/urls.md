---
type: reference
owner: fpgas.online-site maintainers
reader: someone who wants to know what a URL does or who serves it
review: 2027-01-12
---

# The URLs of the web application

This page lists what each URL does and what serves it, for the two host names of a gateway that fpgas.online-infra
deploys. [The parts of the web application](parts.md) explains the programs and the apps, and
[where ps1 differs](parts.md#where-ps1-differs).

In the tables, `HOST` is a Pi's registered hostname, such as `pi-sw2-p46`, and `SERIAL` is its serial number. The column
"Served by" names the Django app, or the program when Django does not answer. Over plain HTTP, nginx redirects every
path to HTTPS, except the certificate challenges under `/.well-known/acme-challenge/`.

A path that nginx passes to Django and that Django does not have answers 404, with a page that leads to the boards.

No URL needs a login except `/admin/`, and nothing reserves a board. Several visitors can use one board at once, so any
work on a board or its switch port can interrupt someone.

## The site's own name

This is the `domain_name` of the gateway, for example `welland.fpgas.online`.

| URL | Served by | What it does |
|---|---|---|
| `/` | nginx | Redirects to `/fpgas`, which redirects to `/fpgas/` |
| `/fpgas/` | `pibfpgas` | The list of the offered boards, with a line for each that is held or not ready |
| `/fpgas/HOST.html` | `pibfpgas` | The board's page. When the list does not show that Pi: a page with status 404 that says whether the board is restarting, is being checked or did not pass its check, that somebody holds it until a time ([hold](parts.md#keep-a-board-from-visitors-for-a-while)), or that no board has this address. A board that is restarting, starting or being checked also says, from fpgas.online-poe's records of its port's power cycle, when the power comes back on by itself, or when it was switched on again and by whom. While the board may come back by itself, the page reloads every 30 seconds, until 15 minutes after the Pi stopped or started, or its network connection came up. When it does not come back by itself (silent for longer, check failed or never ended) the page has a Reset |
| `/fpgas/tt.html` | `pibfpgas` | Redirects to `/fpgas/` |
| `/pibup/upload?host=HOST` | `pibup` | The upload form; a POST copies the file, at most 64 MB, into `Uploads` on the Pi. It answers a redirect to the next row, or [JSON](#answers-of-pibupupload) |
| `/pibup/success?host=HOST` | `pibup` | The page shown after an upload from a browser without JavaScript: the board's page sends the file itself and stays open |
| `/pistat/ping/HOST` | `pistat` | Pings the Pi three times and writes each reply into the status box; 404 for a Pi that is not offered |
| `/snmp/status` | `snmp_switch` | Reads whether the port's power is on |
| `/snmp/toggle` | `snmp_switch` | Switches the port's power off and on again |
| `/snmp/power` | `snmp_switch` | Switches the port's power on or off |
| `/snmp/link` | `snmp_switch` | Enables or disables the port's link |
| `/fleet/` | `management` | The registered Pis, each with its board and its boot check |
| `/fleet/registry.json` | `management` | The same Pis, for programs |
| `/fleet/deploy-hold.json` | `management` | Whether a deploy is in progress: `held`, `not held` or `unknown`, for programs (the browser test). 404 on a site without the fleet watchdog |
| `/fleet/SERIAL/` | `management` | One Pi's page; 404 for a serial number that has not registered. Where [the gateway names the port of each message](../verify-events.md#messages-stamped-with-their-switch-port), this and the addresses below it take `?port=HOST` |
| `/fleet/SERIAL/machine.json` | `management` | The same Pi, for programs |
| `/fleet/SERIAL/rpi-hwid.json` | `fleet` | The input for the Pi's labels, as a download |
| `/fleet/SERIAL/label.png?id=ID`, `/fleet/SERIAL/label.pdf?id=ID` | `fleet` | One of the Pi's labels, as an image or as the PDF to print |
| `/management/` | `management` | The state of the site, failures first |
| `/management/fpgas/` | `management` | Redirects to `/fleet/` |
| `/management/switches/` | `management` | Every switch and every port |
| `/management/switches.json` | `management` | The same ports, for programs |
| `/ws/pistat/HOST/` | daphne, `pistat` | WebSocket: the lines of the status box. A visitor's line goes to every open page of that board, with "visitor:" before it, cut to 200 characters. A power cycle's lines carry what happened to the power, as fpgas.online-poe sends it (`power`). A page's heartbeat, `{"heartbeat": n}`, is answered with the same `n` to that page only, and kept nowhere |
| `/ws/switches/` | daphne, `pistat` | WebSocket: the link changes of the switch ports |
| `/wssh/` | webssh | The terminal of the board page |
| `/live/HOST.m3u8` | nginx | The camera's HLS stream |
| `/cam/HOST/whep` | mediamtx | Sets up the camera's WebRTC stream; WHEP is the protocol for that. Only where the gateway defines `webrtc_additional_hosts` |
| `/admin/` | nginx | 403: Django's own admin site is not passed on under this name |
| `/static/`, and any path not listed | nginx | A file from the static files, such as `/dcws.js`; 404 when there is none |

The `/fleet/` URLs work only where the gateway defines `fleet_broker`.

## `tinytapeout.fpgas.online`

This is the `ttsite_domain` of a gateway that defines `tt_boards`. In the table, `SLUG` is a board's name in the
catalogue, or `tt-` and the board's USB serial number. The second form works for every board a Pi has reported. Where
the catalogue names the board, its page redirects to the first form.

| URL | Served by | What it does |
|---|---|---|
| `/` | `ttsite` | The boards, grouped by kind; in each group, the boards a visitor can use come first, and the newest chip first among them. A line at the top names the chips and the FPGA boards that can be used now, the newest chip first. KianV boards have cards only when one is connected |
| `/board/SLUG/` | `ttsite` | The board's page. While its Pi restarts or checks the board, the page looks again every 30 seconds and loads itself when that has changed, until 15 minutes after the Pi stopped or started, or its network connection came up |
| `/board/SLUG/status.json` | `ttsite` | Whether the daemon on the board's Pi answers, and what it reports; when it does not, `pi` says whether the Pi itself still checks in with the fleet and when it last did, so the page says "board service not answering" for a Pi that checks in and "Pi offline" only for one that does not; kept for five seconds |
| `/docs/` | `ttsite` | Links to documentation |
| `/api/board/SLUG/designs` | `ttsite` | The designs on an FPGA board, from the daemon |
| `/api/board/SLUG/designs/NAME/enable` | `ttsite` | POST: runs a design; the body may set its clock, `clock_hz`, in Hz. Without it the board's SDK sets the clock: 100 Hz, or the design's own where the SDK's `config.ini` has a section of its name |
| `/api/board/SLUG/bitstream` | `ttsite` | POST: uploads a bitstream, at most 256 KiB |
| `/api/board/SLUG/library` | `ttsite` | The designs of the VGA library, and in `dropped` how many of the archive's entries the site left out |
| `/api/board/SLUG/library/NAME/load` | `ttsite` | POST: copies a library design to the Pi if it lacks it, and runs it |
| `/ws/board/SLUG/serial` | `ttsite`, then nginx | WebSocket to the board's serial port: Django names the Pi, and nginx connects to the daemon on it |
| `/management/`, `/management/switches/`, `/management/switches.json` | `management` | As under the site's own name |
| `/management/fpgas/` | `management` | The registered Pis; this name has no `/fleet/` |
| `/pistat/ping/HOST` | `pistat` | As under the site's own name |
| `/pibup/upload?host=HOST`, `/pibup/success?host=HOST` | `pibup` | As under the site's own name, but an upload is at most 1 MB |
| `/snmp/status`, `/snmp/toggle`, `/snmp/power`, `/snmp/link` | `snmp_switch` | As under the site's own name |
| `/admin/` | Django | Django's own admin site, behind a login |
| `/ws/pistat/HOST/` | daphne, `pistat` | WebSocket: the lines of the status box. A visitor's line goes to every open page of that board, with "visitor:" before it, cut to 200 characters. A power cycle's lines carry what happened to the power, as fpgas.online-poe sends it (`power`). A page's heartbeat, `{"heartbeat": n}`, is answered with the same `n` to that page only, and kept nowhere |
| `/ws/switches/` | nothing | 404: nginx does not pass it to daphne under this name, so the switch page here shows a change at its next refresh, within 15 seconds |
| `/live/HOST.m3u8` | nginx | The camera's HLS stream |
| `/cam/HOST/whep` | mediamtx | As under the site's own name |
| `/static/` | nginx | The static files, with the Commander under `/static/tt-commander/` |

Under this name `/fpgas/`, `/fleet/` and `/wssh/` answer 404. The Linux shell on a Tiny Tapeout board's page is a frame
with the `/wssh/` of the site's own name.

## Requests to `/snmp/`

Each is a POST with a JSON body that names the port, for example `{"port": 46, "switch": 2}`. The body for `/snmp/power`
also has `"on"`, and the body for `/snmp/link` has `"enabled"`, each `true` or `false`.

| Answer | Meaning |
|---|---|
| 400 | The body is not valid JSON, or names no port of a configured switch |
| 403 | The port cannot be switched ([below](#which-switch-ports-can-be-switched)), the body is not sent as JSON, or the request comes from another site's page |
| 429 | The port was switched a moment ago (`"reason": "held"`), or is being switched at this moment (`"reason": "locked"`); `Retry-After` gives the seconds to wait |
| 502 | The switch did not answer or did not take the change; after `/snmp/toggle` the port may be left off, and the answer says so |
| 503 | The switches are not configured on this gateway, or redis does not answer |

`/snmp/toggle` answers 200 with the two states it set, `{"46": ["off", "on"]}`. Where the gateway switches the power back
on by itself after a pause (fpgas.online-poe's `SNMP_SWITCH_OWED_ON_FINISHER`), it answers as soon as the power is off,
with `{"46": ["off", "pending"]}`, and the board's status log then says when the power came back on, or that it did not.

## Which switch ports can be switched

An access port is a port for one device, as the gateway's `switches` describes it. The site can switch:

| Gateway | Ports |
|---|---|
| With `switches` defined, as at welland | Every access port, with or without a registered board. Trunks, uplinks and other ports are refused. |
| With a single switch, as at ps1 | A port that some Pi has registered on, whether or not that Pi still runs |
| With a single switch, under the Tiny Tapeout name | A port whose Pi last reported a Tiny Tapeout board |

A board that hung before it registered can so be reset from `/management/switches/` where `switches` is defined.

After a change the port is held, and a request in that time gets the answer 429. The power and the link of a port are
held apart from each other.

| Last change | Held for |
|---|---|
| Switched off | 10 seconds |
| Switched on, or reset | 60 seconds |

## Answers of `/pibup/upload`

A POST that says `Accept: application/json`, as the script of the board's page does, gets JSON: `host`, `file` and
`size` after an upload, or `error`, the reason in words, with one of the numbers below. Any other POST gets a redirect
to `/pibup/success` after an upload, or a page with the reason.

| Answer | Meaning |
|---|---|
| 400 | No `host` was given; or, with `Accept: application/json`, no file or an empty one |
| 404 | The site does not offer that Pi; nothing was uploaded |
| 413 | nginx's own answer: the file is larger than the limit |
| 502 | The Pi did not answer, refused the login, or the transfer stopped; the page says whether part of the file arrived. An upload is given up when nothing moves for 10 seconds, or after 45 seconds in all |
| 503 | The site has no usable password for the Pis |

## Answers of `/api/board/`

Each answer is JSON. An error has the keys `error` and `detail`. When the daemon on the Pi answers a call about a design
or a bitstream, its status and body are passed on unchanged. So other numbers than these can come from the daemon. A
POST needs the page's CSRF token.

| Answer | Meaning |
|---|---|
| 400 | An upload without a name or a file, or over 256 KiB; or a body for `enable` that is not a JSON object or sets `ui_in` or `ui_in_mask` |
| 404 | No Pi reports the board, the board carries a chip, or the site has no library or no such design in it |
| 409 | The upload has the name of a library design, or a library load is already running on the board |
| 501 | The daemon on the Pi is too old for the library |
| 502 | The Pi does not answer, or the library's archive does not give the file, or gives an index the site cannot show most of (and no copy from the last 24 hours is kept) |
| 503 | The Pi has not named the board in this boot or its check did not pass; for a library load, also a design file still being published, or redis not answering |
| 504 | A library load ran out of time |
