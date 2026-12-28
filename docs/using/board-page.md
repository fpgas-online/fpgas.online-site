---
type: reference
owner: fpgas.online-site maintainers
reader: a visitor with a board's page open on welland.fpgas.online or ps1.fpgas.online
review: 2027-01-12
---

# The board page on welland and ps1

**Each part of a board's page on welland.fpgas.online and ps1.fpgas.online, and what it does.** The heading names the
board, and the links are the board's own. ps1 runs the version its own operator has deployed, so a button or an answer described here may be missing there. The Tiny Tapeout boards on
tinytapeout.fpgas.online have their own page, with the Tiny Tapeout Commander in it.

There is no login and no booking: open a board's page and use it. Nothing stops another visitor having the same page open.

## The parts of the page

| Part | What it does | What to know |
|---|---|---|
| Top of the page | Where the site shows it, as welland does: a yellow notice, "Under construction! Something broken? Tell us on GitHub". Under it, "All boards" and "What fpgas.online is" on the left, "Edit this page on GitHub" on the right. | "Tell us on GitHub" opens a new issue in this site's repository. The ✕ hides the notice for a week in that browser. |
| The list page | `/fpgas/` on the site has a card for each board: its name, its type, when its boot check passed, a note where one is needed, and a camera picture. "Use this board" opens the board's page. | A board is listed while its host has checked in lately and its check passed in this boot. Is yours not there? It is off, restarting or its check failed: choose another. A board's own address says which of these it is, and reloads itself while the board is starting. The Fomu EVT's card says that a design loads through its bootloader over USB, and that a design without a USB core of its own leaves USB after the load. Reset then brings the bootloader back, and the board is ready when the status log says `piview: fpga-verified`, about 100 s after the press. |
| Heading | The board's name and type. Under it are the number on the board's label and the name of its host. | A board with no name of its own is called by its type, followed by the number on its label when its check read one. A host whose check named no board is called by its host name. |
| Boot check | When the board's check passed, and the tests it passed. Each test the docs know links to what it does, and "The full results" to the whole report. | The host tests the board each time it starts ([what the check is](https://docs.fpgas.online/en/latest/verify/checks.html#boot-check)). You can use the board without knowing the tests' names: a board on the list passed. While the page is open, the line follows a restart: it says when the power was cut and when it comes back on, then that the board is restarting, with its last step, until the new check reports. |
| Upload | A file chooser and an "upload" button. The file goes into the `Uploads` folder in the host's home folder, under its own name. | It does not load the file into the FPGA; a command in the terminal does that. A file can be up to 64 MB, and the answer appears beside the button. A host that does not answer says that nothing was uploaded. A board whose designs are loaded on the Tiny Tapeout site has no upload here, and links to that site instead. |
| The board: Reset | Cuts the host's power and switches it back on, on welland about 10 s later. It asks you to confirm first. | [How to reset a board](reset.md). Everything written on the host is gone after it, and the board is checked again before it can be used. |
| Its Raspberry Pi: Ping | Asks the host whether it answers, and writes the replies in the status log. | The answer also appears beside the button. |
| Only this page | "Restart the video" reloads the slower camera stream, "Reconnect the terminal" opens the terminal again, and "Reconnect the status log" connects the log again. | They change nothing on the board. The terminal, the camera and the log also come back by themselves when the host's ssh server or camera comes up, and the log when its connection to the site stops answering. |
| How to load your own design | The links under the buttons open the steps for this type of board, on the documentation site. | For a Tiny Tapeout FPGA board it goes to the Tiny Tapeout site. [Using a board](https://docs.fpgas.online/en/latest/user/boards/index.html) lists every board's steps. |
| Demos | Four buttons that type commands into the terminal: Blink LEDs, Load MicroPython, Boot Linux and Check Wire. They run scripts from `~/Demos`; Check Wire runs from `~/ci/t1`. | Only on an Arty A7's page: the scripts are written for it. |
| Camera | A live view of the board. | [The camera on a board](camera.md) says what it shows and how to watch it outside the page. |
| Terminal | A shell on the board's host, logged in as `pi`, with nothing to type to get in. | Everybody on the board shares one terminal session. Each page and each ssh login gets a window of its own, and everybody sees every window and can type in it, so never type a password there. Leave with Ctrl-b, then d, or by closing the page ([the shared terminal](https://docs.fpgas.online/en/latest/user/shared-terminal.html)). |
| Status log | Shows the power state, the host's boot messages, the ping replies and the lines other visitors send. Every clock on the page is UTC. | The text field and "Send" post a message to everyone who has this board's page open. It appears there after the word `visitor:`. "Check PoE" writes the host's power state in the log, for example `status: PoE on`; it also runs once when the page opens. While a host starts after a reset, its link goes down once more about 20 s after it first came up, and comes back a few seconds later. Those lines end "(the Pi's own system takes over its network port: an expected step of a network boot)": the boot firmware fetched the system over the network, and the system now resets the port and asks for its address again. If the page's connection to the site stops answering, for example after your computer slept, the log says so within 35 s, `status log: no answer from the site since …; connecting again …`, and that lines sent in between may be missing; it then connects again by itself. |
| Accessing directly | The `vlc` command for the camera, and the user, port and password of the host with the `ssh` and `scp` commands for your own machine, each command with a copy button where your browser allows it. The password is shown for you to select. | [How to reach a board with your own ssh client](own-ssh-client.md). |
| Useful links | Links at the bottom of the page: the board's own pages, then this page, the camera, the reset and ssh pages. | They are for the board on the page. |

Whatever you write on a host, uploads included, is gone after its next reset.

## When there is no page

A board's address always answers. While the board is not offered, it says which of these holds, in place of the page:

- Restarting, starting or being checked: the page loads itself again and opens the board as soon as it is ready.
- A check that failed, or one that has not ended in a few minutes, or a host that has not been heard from for longer than a restart takes: it says so, and asks you to use another board.
- A Tiny Tapeout board: it links to the Tiny Tapeout site.
- A host whose check passed but found no board this site has a page for: it says so.
- A host connected at the place where the site sets up its Raspberry Pis: nothing there is offered to visitors.
- An address no board has: "There is no board at this address"; the address may be mistyped.

## Where ps1's page differs

ps1 runs the version its operator has deployed, which may be older than the one this page describes. Expect that some buttons and answers described here are missing there. ps1's hosts are named by one number (`pi9`) and not by a switch and a number (`pi-sw2-p46`).
