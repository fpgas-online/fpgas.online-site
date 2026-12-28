---
type: explanation
owner: fpgas.online-site maintainers
reader: a visitor watching a board through its page
review: 2027-01-12
---

# The camera on a board

This page explains the video on a board's page: the two views, how far behind they are, and what the camera points
at. It is for a visitor watching a design run. It does not cover how a host sends its camera's picture, which is [The camera on a Pi host](https://docs.fpgas.online/en/latest/setup/pi/camera.html), for operators.

## The two views

Where the browser can take it, the page first shows a low-latency view, under a second behind the camera. On 26 Dec 2026 (UTC) the view ran 0.25 to
0.42 s behind the camera, if the delay held steady over the 80 s measured
([the record](https://github.com/fpgas-online/fpgas.online-docs/issues/254#issuecomment-8138059400)). That was one page load on one board, viewed
over the internet with a 0.26 s network round trip. The figure includes the network but not the camera's own capture time,
because the measurement read the clock drawn in the picture. A **rewind**
button swaps the low-latency view for a slower stream with a window you can scroll back through. That stream is about 4 s
behind, steady over ten minutes, measured at welland on 24 Dec 2026. A **live** button
swaps back. If the low-latency view never gives a picture, the slower stream stays. The page tries the fast view about ten times in a row, then stops; reload the page to try again.

When the low-latency view has shown a picture and then loses it, for example when the board's power is cut by
**Reset**, a box saying "Camera reconnecting: no picture since" and the time of the last picture, in UTC, covers it.
The box adds that the board's power was cut, and when, only when the page was told so. The page keeps trying the
fast view and the box goes as soon as a picture moves again: in the fast view, or in the slower stream once that
has new video. Video from before the loss is never played as if live. If you pressed **rewind**, your slower view
is left as it is.

```{figure} screenshots/camera-live.png
:alt: The low-latency view of a Tiny Tapeout FPGA board: a clock is at the top left of the picture, and a rewind button at the top right

The low-latency view, with its **rewind** button. A Tiny Tapeout FPGA board, 11 Oct 2026.
```

```{figure} screenshots/camera-rewind.png
:alt: The slower view of the same board after rewind: a live button is at the top right, in the place of rewind

The slower view after **rewind**, with its **live** button.
```

Both views run at 6 frames a second by default; an operator can change that ([the camera's documentation](https://github.com/fpgas-online/fpgas.online-cam/blob/main/docs/camera.md)).

On ps1 there is only the slower stream, several seconds behind the camera: ps1 does not run WebRTC ([the infra documentation](https://github.com/fpgas-online/fpgas.online-infra/blob/main/docs/upstream-gateway/ipv4.md)).

When a host sends no picture, a box saying "No camera picture from this board right now" stands in place of the slower player. The page asks again every 15 seconds while it is open and visible,
and the player comes back with the picture. The button **Restart the video**, under "Only this page", asks at once, and reloads the slower stream. The page also restarts its view by itself when the host reports that its camera is streaming. That report has
come 35 s before the camera's new video reached the site, in one Reset on 24 Dec 2026 ([setup-pi issue 42](https://github.com/fpgas-online/fpgas.online-setup-pi/issues/42)).

## Watching outside the page

The board's page gives the stream's command under "Accessing directly", with a copy button, for a player on your own machine:

```console
$ vlc https://welland.fpgas.online/live/HOST.m3u8
```

`HOST` is the host's name, as the page shows it. The address plays the slower stream.

## What the camera points at

Each row gives a kind of board and what its video shows. How much of the board is in view differs by host: the thumbnail on the site's list page shows it before you open a board.

| Board | What the video shows |
| ----- | -------------------- |
| Acorn | The four user LEDs at the card's end. The lens sits 60 mm above them ([The camera over an Acorn](https://docs.fpgas.online/en/latest/boards/acorn/overview/camera.html)). |
| Arty A7 | A part of the board. |
| Fomu EVT | The upper face, with the RGB LED and the touch pads. |
| NeTV2 | The board's HDMI output, through a USB grabber. It is black until a design drives that output. |
| Tiny Tapeout | A part of the demo board from above. On most hosts the seven-segment display is in view. |

A host without a camera or a grabber has no video.
