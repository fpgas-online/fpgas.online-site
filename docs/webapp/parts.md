---
type: explanation
owner: fpgas.online-site maintainers
reader: someone who runs a site and wants to know which part serves what
review: 2027-01-12
---

# The parts of the web application

This page explains which program and which Django app answers a request, and how a board and its video reach a page. It
describes the gateway that fpgas.online-infra deploys.
[The ps1 gateway](https://docs.fpgas.online/en/latest/sites/ps1-gateway.html) is its operator's own install and differs.
It does not list every URL; that is [The URLs of the web application](urls.md).

## The path of a request

nginx takes every request, decrypts it and chooses a program by the path. Only some paths go to Django.

| Program | systemd unit | Where nginx finds it | What it answers |
|---|---|---|---|
| gunicorn | `gunicorn.service` | `/run/gunicorn.sock` | Every page Django renders, with three worker processes |
| daphne | `daphne.service` | port 8085 | The WebSockets under `/ws/` that carry status messages |
| webssh | `wssh.service` | port 8888 | The terminal in the board page, `/wssh/` |
| mediamtx | `mediamtx.service` | port 8889 | The low-latency video, `/cam/`, where the site has it |
| nginx itself | `nginx.service` | files on disk | The slower video, `/live/`, and the static files |

gunicorn and daphne run the same Django project. They are separate processes and pass messages to each other through
redis. When a visitor presses Reset, a gunicorn worker switches the port and puts a line on the board's channel. Through
daphne that line reaches every browser with the board's page open.

## The Django apps

| App | What it does | What it stores |
|---|---|---|
| `pibfpgas` | The board list and the board pages under `/fpgas/`. It also decides which switch ports a visitor may switch. | nothing |
| `pistat` | The status log of a board page: it takes a line from a Pi or a page and sends it to the open pages. | nothing |
| `pibup` | The upload form. It copies the file to the Pi over SFTP, into `Uploads`. | nothing |
| `ttsite` | The whole Tiny Tapeout site, and the calls it passes to the `fpgas-tt` daemon on a Pi. | the Tiny Tapeout catalogue |
| `fleet` | The registry of Pis: what each one registered, and what its boot check reported. It also serves the label files. | the Pis, their boot events, and the gateway's port and lease records |
| `management` | The management pages, `/management/`, and the pages of the Pis, `/fleet/`. | nothing |
| `snmp_switch` | Power and link of a switch port, `/snmp/`, and the poller that reports link changes. | nothing |

`snmp_switch` comes from [fpgas.online-poe](https://github.com/fpgas-online/fpgas.online-poe), which the web application
installs as a dependency. The other six are in fpgas.online-site.

The stored tables are in one SQLite file, `/srv/www/pib/db.sqlite3`. What several processes must share is in redis. That
is the status channels, the wait after a change to a switch port, and the lock on a Tiny Tapeout library load.

## Two sites in one process

One Django process serves the site's own name, such as `welland.fpgas.online`, and `tinytapeout.fpgas.online`. The first
middleware, `TTSiteHostMiddleware`, compares the request's host name with the setting `TTSITE_HOST`. On a match the
request uses the URL map of `ttsite`; on any other name it uses the project's own map.

A second middleware, `UnderConstructionMiddleware`, adds the "under construction" banner to whole HTML pages. It acts
only where the setting `UNDER_CONSTRUCTION` is on, and then on both names. It leaves `/admin/` alone, and a visitor who
closes the banner does not see it for a week.

## How a board gets onto the site

No file lists the boards. Each Pi registers itself at boot and reports what it carries, over MQTT to the broker on the
gateway. The service `fleet-consumer` reads the broker, stores each message and passes the boot stages on to the open
pages.

```text
Pi ──MQTT──> mosquitto ──> fleet-consumer ──> database ──> gunicorn ──> the list and the pages
                                 │
                                 └──> redis ──> daphne ──> the status log of an open page
```

The site offers a Pi while both of these hold:

- The Pi is online, and its last status message is at most three minutes old.
- Its FPGA check passed in the boot it is running.

A Pi that stops reporting or fails its check leaves the list by itself. Its page then answers 404. A Pi on the gateway's
[setup port](https://github.com/fpgas-online/fpgas.online-infra/blob/main/docs/pi/setup-port.md) is never offered.

Everything else about a Pi follows from the hostname it registered. `pi-sw2-p46` is on switch 2, port 46. Its address is
`10.21.2.46`, its camera stream is named `pi-sw2-p46`, and its `ssh` port on the gateway is 24622.

The two sites divide the boards by what the check reported. The list at `/fpgas/` shows every board except a Tiny
Tapeout board with a chip. The Tiny Tapeout site shows every Tiny Tapeout board a check has reported. The Commander, the
designs and the upload appear only when the board's Pi is offered.

The Tiny Tapeout site also has a catalogue. It adds a title and a description to a board, by the board's USB serial
number. [The README](../../README.md#which-boards-the-tiny-tapeout-site-shows) has the rules in full.

## The video

Video never passes through Django. A Pi sends its camera's stream to nginx on the gateway, over RTMP. There it is cut
into HLS files on disk, under `/srv/streams/hls`, and served at `/live/`. The files cover the last ten minutes, which is
what lets a visitor rewind.

Where a site defines `webrtc_additional_hosts`, mediamtx offers the same stream over WebRTC. It takes the stream from
nginx only while someone watches. The browser agrees the connection through `/cam/`, and the video itself then goes
straight between the browser and mediamtx.

Django only writes the two addresses into the page, both made from the hostname. The page shows the HLS player until
WebRTC gives a picture, and then swaps to it.
[The camera on a Pi host](https://docs.fpgas.online/en/latest/setup/pi/camera.html) covers the Pi's side.
