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
3. Wait one and a half to three minutes, by board: the host starts again, and the board is checked before it can be used. On welland the power stays off for about 10 s. With the power off that long, a Pi 5 Acorn host's check passed about 96 s after the press, on 24 December 2026 ([the record](https://github.com/fpgas-online/fpgas.online-docs/issues/254#issuecomment-8007315686)). Welland's Fomu EVT is on a Pi 3B+. In each of three Resets, its status log showed `piview: fpga-verified` 105 s after the press. Two were on 24 December 2026, at 09:28 and 09:39 UTC ([the record](https://github.com/fpgas-online/fpgas.online-docs/issues/254#issuecomment-8028633589)). One was on 25 December 2026, at 23:00 UTC ([the record](https://github.com/fpgas-online/fpgas.online-docs/issues/254#issuecomment-8102587884)). A Pi 4 Tiny Tapeout FPGA host took about three minutes (site commit `df91aac`), measured before a Reset kept the power off that long.

## Check

On welland, the status log says that the power is cut and comes back on by itself, and `snmp: set power off at` with the time in UTC and when it is due back on. It then says `snmp: set power on at` with the time and who switched it on, `by the Reset`, and shows the host's boot messages. On ps1, it says that the power was cut and restored, with `snmp: set power off` and `snmp: set power on, by the Reset`. The line under the board's name, on every page open on the board, says when the power was cut, by the switch's clock, and on welland when it comes back on; then that it was switched on again, and the host's last step. It shows the new check's result when the check reports, without a reload.

On tinytapeout.fpgas.online, the status log shows `power-cycle: the power is cut.`, followed by the words beside the button. Where the request itself switched the power back on, it shows `power-cycle: done` instead. The status pill shows the board again, and the page loads itself again after about five minutes. If you opened the **Linux shell** tab or chose a file to upload, it does not reload. It says instead: "The board should be ready. Load this page again when you have finished here."

The terminal and the camera connect again by themselves; if one does not, press its button under "Only this page". While the board is being checked, its address says that it is restarting, starting or being checked, and loads itself again until the board is ready. While the power is off it says when the power comes back on by itself; afterwards, for 15 minutes, when it was switched on again and by whom. Press the button a second time only if the page tells you to.

## If it fails

| What you see | Likely cause | Fix |
|---|---|---|
| `reset failed (429)`, or `power-cycle refused (HTTP 429)`, with "Not done: this board's power was switched a moment ago" or "is being switched at this moment" beside the button | somebody else reset the board, or switched its power from the management pages | look at the status log; press it again only if the board has not come back in three minutes (five on tinytapeout.fpgas.online) |
| `reset failed (429)`, or `power-cycle refused (HTTP 429)`, with no such words | the board was power-cycled a moment ago | wait, then press it again |
| "Somebody reset this board a moment ago. This page goes on by itself when the board answers." on the page at the board's address (welland, ps1) | somebody else reset the board, or switched its power from the management pages | wait: the page goes on to the board by itself when it is back |
| a line that starts `snmp: the switch did not confirm` | the switch did not confirm the second half of the reset | at welland the switch poller tries again: wait until the log says `snmp: set power on at` and `by the switch poller`; if it says `the port may still be off`, press the button again. If the line came with `reset failed (502)`, do as that message says: press **Reset** again, at once |
| `reset failed (502)` in the status log, or "The reset did not work" beside the button or on the page at the board's address, with `was switched off` | the switch cut the power and did not confirm switching it back on | press **Reset** again: it can be pressed again at once. The status log then says `snmp: set power on, by the Reset` |
| `reset failed`, or `power-cycle refused`, with another reason | the reason it gives | press it again later; if it repeats, the site cannot cycle this board |
| "The site gave no answer that can be read: the power may or may not have been cut." (welland, ps1), or "The site did not answer: the power may or may not have been cut." with `power-cycle: failed: ...` in the log (Tiny Tapeout) | the site did not answer | look at the status log for the host's boot messages; press the button again only if there are none |
| "Not known whether the power was cut: …" beside the button, or on the page at the board's address (welland, ps1, Tiny Tapeout) | the site answered, but its answer says neither that the power was cut nor that it was restored | look at the status log for the host's boot messages; press the button again only if there are none after three minutes beside the button on welland and ps1, or five on the page at the board's address and on tinytapeout.fpgas.online |
| "The reset did not work: the switch did not cut the power." on the page at the board's address (welland, ps1), or "The power-cycle did not work: the switch did not cut the power." (Tiny Tapeout) | the switch answered that the board's power is still on | press it again later; if it repeats, the site cannot cycle this board |
| An upload says that the host "did not answer, so nothing was uploaded" | the host is still starting | wait a little longer, then upload again |

## Next

- [The board page on welland and ps1](board-page.md)
- [Using a board](https://docs.fpgas.online/en/latest/user/boards/index.html)
