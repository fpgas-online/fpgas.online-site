---
type: reference
owner: fpgas.online-site maintainers
reader: someone who wants to know what a URL does or who serves it
review: 2027-01-12
---

# The URLs of the web application

This page lists what each URL does and what serves it, for the two host names of a gateway that fpgas.online-infra
deploys. [The ps1 gateway](https://docs.fpgas.online/en/latest/sites/ps1-gateway.html) is its operator's own install and
differs. [The parts of the web application](parts.md) explains the programs and the apps.

In the tables, `HOST` is a Pi's registered hostname, such as `pi-sw2-p46`, and `SERIAL` is its serial number. The column
"Served by" names the Django app, or the program when Django does not answer. No URL needs a login except `/admin/`.
Over plain HTTP, nginx redirects every path to HTTPS, except the certificate challenges under
`/.well-known/acme-challenge/`.

## The site's own name

This is the `domain_name` of the gateway, for example `welland.fpgas.online`.

| URL | Served by | What it does |
|---|---|---|
| `/` | nginx | Redirects to `/fpgas/` |
| `/fpgas/` | `pibfpgas` | The list of the offered boards |
| `/fpgas/HOST.html` | `pibfpgas` | The board's page; 404 when the list does not show that Pi |
| `/fpgas/tt.html` | `pibfpgas` | An older page for a Tiny Tapeout board on port 21 only; 404 when there is none ([issue #188](https://github.com/fpgas-online/fpgas.online-site/issues/188)) |
| `/pibup/upload?host=HOST` | `pibup` | The upload form; a POST copies the file, at most 64 MB, into `Uploads` on the Pi |
| `/pibup/success?host=HOST` | `pibup` | The page shown after an upload |
| `/pistat/stat/HOST/STATUS` | `pistat` | Writes a line into the status log of that name; any name is accepted ([issue #189](https://github.com/fpgas-online/fpgas.online-site/issues/189)) |
| `/pistat/ping/HOST` | `pistat` | Pings the Pi three times and writes each reply into its status log; 404 for a Pi that is not offered |
| `/snmp/status` | `snmp_switch` | Reads whether the port's power is on |
| `/snmp/toggle` | `snmp_switch` | Switches the port's power off and on again |
| `/snmp/power` | `snmp_switch` | Switches the port's power on or off |
| `/snmp/link` | `snmp_switch` | Enables or disables the port's link |
| `/fleet/` | `management` | The registered Pis, each with its board and its boot check |
| `/fleet/registry.json` | `management` | The same Pis, for programs |
| `/fleet/SERIAL/` | `management` | One Pi's page |
| `/fleet/SERIAL/machine.json` | `management` | The same Pi, for programs |
| `/fleet/SERIAL/rpi-hwid.json` | `fleet` | The input for the Pi's labels, as a download |
| `/fleet/SERIAL/label.png?id=ID`, `label.pdf?id=ID` | `fleet` | One of the Pi's labels, as an image or as the PDF to print |
| `/management/` | `management` | The state of the site, failures first |
| `/management/fpgas/` | `management` | Redirects to `/fleet/` |
| `/management/switches/` | `management` | Every switch and every port |
| `/management/switches.json` | `management` | The same ports, for programs |
| `/ws/pistat/HOST/` | daphne, `pistat` | WebSocket: the status log of a board page, both ways |
| `/ws/switches/` | daphne, `pistat` | WebSocket: the link changes of the switch ports |
| `/wssh/` | webssh | The terminal of the board page |
| `/live/HOST.m3u8` | nginx | The camera's HLS stream |
| `/cam/HOST/whep` | mediamtx | Opens the camera's WebRTC stream; only where the gateway defines `webrtc_additional_hosts` |
| `/static/`, and any path not listed | nginx | A file from the static files, such as `/dcws.js`; 404 when there is none |

The `/fleet/` URLs work only where the gateway defines `fleet_broker`. Django's own admin site, `/admin/`, is in the URL
map. Under this name nginx has no location that passes it on.

## `tinytapeout.fpgas.online`

This is the `ttsite_domain` of a gateway that defines `tt_boards`. In the table, `SLUG` is a board's name in the
catalogue. A board the catalogue does not name has `tt-` and its USB serial number instead.

| URL | Served by | What it does |
|---|---|---|
| `/` | `ttsite` | The boards, grouped by kind |
| `/board/SLUG/` | `ttsite` | The board's page |
| `/board/SLUG/status.json` | `ttsite` | Whether the daemon on the board's Pi answers, and what it reports; kept for five seconds |
| `/docs/` | `ttsite` | Links to documentation |
| `/api/board/SLUG/designs` | `ttsite` | The designs on an FPGA board, from the daemon |
| `/api/board/SLUG/designs/NAME/enable` | `ttsite` | POST: runs a design; the body may set its clock, `clock_hz` |
| `/api/board/SLUG/bitstream` | `ttsite` | POST: uploads a bitstream, at most 256 KiB |
| `/api/board/SLUG/library` | `ttsite` | The designs of the VGA library |
| `/api/board/SLUG/library/NAME/load` | `ttsite` | POST: copies a library design to the Pi if it lacks it, and runs it |
| `/ws/board/SLUG/serial` | `ttsite`, then nginx | WebSocket to the board's serial port: Django names the Pi, and nginx connects to the daemon on it |
| `/management/`, `/management/switches/`, `/management/switches.json` | `management` | As under the site's own name |
| `/management/fpgas/` | `management` | The registered Pis; this name has no `/fleet/` |
| `/pistat/`, `/pibup/`, `/snmp/` | `pistat`, `pibup`, `snmp_switch` | As under the site's own name, but an upload is at most 1 MB |
| `/admin/` | Django | Django's own admin site, behind a login |
| `/ws/pistat/HOST/` | daphne, `pistat` | WebSocket: the status log of a board page, both ways |
| `/live/HOST.m3u8` | nginx | The camera's HLS stream |
| `/cam/HOST/whep` | mediamtx | As under the site's own name |
| `/static/` | nginx | The static files, with the Commander under `/static/tt-commander/` |

Under this name `/fpgas/`, `/fleet/` and `/wssh/` answer 404. So does `/ws/switches/`: the switch page here shows a
change only at its next refresh ([infra issue #324](https://github.com/fpgas-online/fpgas.online-infra/issues/324)).

## Requests to `/snmp/`

Each is a POST with a JSON body that names the port, for example `{"port": 46, "switch": 2}`. The body for `/snmp/power`
also has `"on"`, and the body for `/snmp/link` has `"enabled"`, each `true` or `false`.

| Answer | Meaning |
|---|---|
| 400 | The body is not valid |
| 403 | The port is not one the site may switch, the body is not sent as JSON, or the request comes from another site's page |
| 429 | The port was switched a moment ago; `Retry-After` gives the seconds to wait |
| 502 | The switch did not answer or did not take the change |
| 503 | The switches are not configured on this gateway, or redis does not answer |

[The README](../../README.md#which-switch-ports-may-be-switched) says which ports the site may switch and how long a
port is held.

## Answers of `/pibup/upload`

| Answer | Meaning |
|---|---|
| 400 | No `host` was given |
| 404 | The site does not offer that Pi |
| 502 | The Pi did not answer, refused the login, or the transfer stopped; the page says whether part of the file arrived |
| 503 | The site has no usable password for the Pis |

## Answers of `/api/board/`

Each answer is JSON. An error has the keys `error` and `detail`. When the daemon answers a call about a design or a
bitstream, its status and body are passed on unchanged. A POST needs the page's CSRF token.

| Answer | Meaning |
|---|---|
| 400 | The request lacks a field, or the bitstream is over 256 KiB |
| 404 | No Pi reports the board, the board carries a chip, or the site has no library or no such design in it |
| 409 | The upload has the name of a library design, or a library load is already running on the board |
| 501 | The daemon on the Pi is too old for the library |
| 502 | The Pi or the library's archive does not answer |
| 503 | The Pi has not named the board in this boot or its check did not pass; for a library load, also a design file still being published, or redis not answering |
| 504 | A library load ran out of time |
