---
type: how-to
owner: fpgas.online-site maintainers
reader: someone using a board through a site who wants their own ssh client
review: 2027-01-12
---

# How to reach a board with your own ssh client

**You have a board's page open. You want a shell on its host from your own machine, or to copy files to it.** It
works on welland.fpgas.online and tinytapeout.fpgas.online. On ps1.fpgas.online, which runs the version its operator has deployed, the page may differ from what is described here.

Each page also has a terminal, which needs nothing of this. On tinytapeout.fpgas.online it is the
**Linux shell** tab beside the Commander.

## What you need

- A machine with `ssh` and `scp`.
- The board's page, from the site's list of boards.

Whatever you write on a host is gone after its next reset.

## Steps

1. On the board's page, find the section **Accessing directly**. It names the user, the host and the port of
   this board. A Tiny Tapeout board's page has the `ssh` command only while it shows the Commander. Each command has a **copy** button where your browser allows it; the password is shown for you to select.
2. Copy the `ssh` command under it and run it on your machine. It has this form, with the site's name and the port
   that the page shows:

   ```console
   $ ssh -p PORT pi@welland.fpgas.online
   ```

3. The first time you connect, `ssh` asks whether to continue connecting. Type `yes`.
4. Give the password. The page shows it next to the command, under "Accessing directly".

   You are now in the board's shared terminal session, in a window of your own. Everybody on the board sees it and
   can type in it. To leave, press Ctrl-b, then d. For a shell that nobody else sees, add `-t` and `plain`:
   `ssh -t -p PORT pi@welland.fpgas.online plain`. From a terminal the Pi does not know, such as kitty, you get a message
   and a plain shell; `TERM=xterm-256color ssh ...` joins the session ([the shared terminal](https://docs.fpgas.online/en/latest/user/shared-terminal.html)).
5. To copy files to the host, use `scp`. Put only those files in one folder on your machine. In that folder, run the
   `scp` command. The pages on welland and ps1 show it; the Tiny Tapeout site's page does not, so take the port from its
   `ssh` command. The `*` sends every file in the folder into `Uploads` in the host's home folder:

   ```console
   $ scp -P PORT * pi@welland.fpgas.online:Uploads
   ```

## Check

After step 4, a command runs on the host and prints its name:

```console
$ hostname
```

After step 5, `ls Uploads` on the host lists the files you copied.

## If it fails

| What you see | Likely cause | Fix |
|---|---|---|
| `Connection refused`, or no answer | the host is not up, for example after a reset | wait a few minutes, then connect again |
| `ssh` waits a long time, then connects | your network has IPv6, but it does not work, and `ssh` tries it first | add `-4` after `ssh` or `scp`: it uses IPv4 only |
| `Permission denied` | the password was mistyped | copy it again from the page |

## Next

Reaching a board by its own name, with no port number, is planned:
[fpgas.online-infra issue 191: per-board ssh names, and an ssh proxy that routes by user name](https://github.com/fpgas-online/fpgas.online-infra/issues/191).
A Compute Blade at ps1 has no board page; it has its own login:
[How to log in to a host at ps1](https://docs.fpgas.online/en/latest/setup/ps1-login.html).
