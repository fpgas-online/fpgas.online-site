---
type: how-to
owner: fpgas.online-site maintainers
reader: a visitor whose board or host no longer answers
review: 2027-01-12
---

# How to reset a board

**You have a board's page open, and the board or its host no longer answers. You want it to start again**. A reset
cuts the host's power and restores it, so the host and the board start from scratch.

## What you need

- The board's page on welland.fpgas.online, ps1.fpgas.online or tinytapeout.fpgas.online.

There is no login: anyone with the page open can reset the board. A reset ends the terminal of anyone else using the board.
Everything written on the host is gone after it, uploads included. The page asks you to confirm before it cuts the power.

## Steps

1. On welland or ps1, press **Reset**, in the box "The board", and confirm. ps1 runs the version its operator has deployed, so its page may name the button or answer differently.
2. On tinytapeout.fpgas.online, press **Power-cycle board** instead, and confirm. The button is there only on a board whose power the site can switch.
3. Wait one and a half to three minutes, by board: the host starts again, and the board is checked before it can be used. On welland the power stays off for about 10 s. With that off, a Pi 5 Acorn host's check passed about 96 s after the press, on 24 December 2026 ([the record](https://github.com/fpgas-online/fpgas.online-docs/issues/254#issuecomment-8007315686)). The Fomu's Pi 3B+ took about 100 s ([23 December 2026](https://github.com/fpgas-online/fpgas.online-docs/issues/254#issuecomment-7955643324)), and a Pi 4 Tiny Tapeout FPGA host about three minutes (site commit `df91aac`). Both were measured before the off was that long.

## Check

On welland, the status log says that the power is cut and comes back on by itself. It then says `snmp: set power on at` with the time in UTC, and shows the host's boot messages. On ps1, or if the switch did not take the off, it says that the power was cut and restored. The line under the board's name says that the board is restarting, with its last step. It shows the new check's result when the check reports, without a reload.

On tinytapeout.fpgas.online, the status log shows `power-cycle: the power is cut.`, followed by the words beside the button. Where the request itself switched the power back on, it shows `power-cycle: done` instead. The status pill shows the board again, and the page loads itself again after about five minutes. If you opened the **Linux shell** tab or chose a file to upload, it does not reload, and says "The board should be ready. Load this page again when you have finished here."

The terminal and the camera connect again by themselves; if one does not, press its button under "Only this page". While the board is being checked, its address says that it is starting or being checked, and loads itself again until the board is ready. Press the button a second time only if the page tells you to. Some of these words do not yet reach every page, as the next paragraph says.

Only the page that pressed the button says that the power comes back on by itself. The power-on line does not say who switched it on ([site issue 305](https://github.com/fpgas-online/fpgas.online-site/issues/305)). The page that pressed it can miss its own power-off line ([issue 302](https://github.com/fpgas-online/fpgas.online-site/issues/302)). A page loaded during the restart has no status log ([issue 303](https://github.com/fpgas-online/fpgas.online-site/issues/303)). Another page open on the board may give the cut a second later in its state line than in its log ([issue 304](https://github.com/fpgas-online/fpgas.online-site/issues/304)).

## If it fails

| What you see | Likely cause | Fix |
|---|---|---|
| `reset failed (429)`, or `power-cycle refused (HTTP 429)`, with "Not done: this board's power was switched a moment ago" or "is being switched at this moment" beside the button | somebody else reset the board, or switched its power from the management pages | look at the status log; press it again only if the board has not come back in three minutes (five on tinytapeout.fpgas.online) |
| `reset failed (429)`, or `power-cycle refused (HTTP 429)`, with no such words | the board was power-cycled a moment ago | wait, then press it again |
| `snmp: the switch did not confirm switching the power back on` | the switch did not confirm the second half of the reset | wait: the site tries again by itself and says `snmp: set power on at`; if the log says `the port may still be off`, press the button again |
| `reset failed`, or `power-cycle refused`, with another reason | the reason it gives | press it again later; if it repeats, the site cannot cycle this board |
| "The site gave no answer that can be read: the power may or may not have been cut." (welland, ps1), or "The site did not answer: the power may or may not have been cut." with `power-cycle: failed: ...` in the log (Tiny Tapeout) | the site did not answer | look at the status log for the host's boot messages; press the button again only if there are none |
| An upload says that the host "did not answer, so nothing was uploaded" | the host is still starting | wait a little longer, then upload again |

## Next

- [The board page on welland and ps1](board-page.md)
- [Using a board](https://docs.fpgas.online/en/latest/user/boards/index.html)
