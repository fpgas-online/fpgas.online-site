"""The FPGA board hosts shown on the /fpgas/ pages, from fleet registration
alone: nothing about them is stored here.

A Pi's identity is its registered hostname, and everything else derives from
it. ``pi-sw<s>-p<p>`` is the VLAN-per-port scheme (welland: 10.21.<s>.<p>,
gateway ssh forward <s><pp>22); ``pi<p>`` is the legacy flat scheme (PS1:
10.21.0.<100+p>, forward <100+p>22). What is on it is what its FPGA check
reported this boot (fleet.services.offered_checks).

A Tiny Tapeout board is shown here only when it is an FPGA board; an ASIC
board is on tinytapeout.fpgas.online alone
(docs/superpowers/specs/2026-10-04-tinytapeout-listing-design.md).
"""

import logging
import re
from dataclasses import dataclass, replace

from fleet.services import Check, machine_hosts, offered_checks, reporting_machines
from ttsite.middleware import ttsite_address

log = logging.getLogger(__name__)

# ASCII digits, no leading zero, matched whole (fullmatch: `$` would let a
# trailing newline through): each port has exactly one spelling, so no
# registration can alias another Pi's page.
_NUMBER = r"[1-9][0-9]*"
_HOSTNAME = re.compile(
    rf"pi(?:-sw(?P<switch>{_NUMBER})-p(?P<port>{_NUMBER})|(?P<flat>{_NUMBER}))")

# fpgas-verify's board kinds (fpga-verified "board<i>") as people know them;
# the same titles as its own status table (fpgas.online-test-designs
# scripts/collect_verify_status.py BOARD_TITLES).
BOARD_TITLES = {
    "acorn": "Acorn",
    "arty": "Arty A7",
    "netv2": "NeTV2",
    "fomu": "Fomu EVT",
}


DOCS = "https://docs.fpgas.online/en/latest"
# stands for the address of the Tiny Tapeout site, which is a setting: Pi.link_sections puts it in
TT_SITE = "TT_SITE"

# What a board page shows for each kind of board the Pi's FPGA check reported
# (fpga-verified "board<i>"): `links` is one section of "Useful links"
# ((heading, ((text, url), ...))), and `demos` says whether the page's demo
# buttons are for that kind. `load` is the (text, url) beside the controls at the
# top: how to get a design onto this board, the thing a visitor came for; `note` is
# what the list says under a board that a visitor should know before choosing it. The page
# follows the report: a kind that is not here, and a report that names no board,
# gets no links of its own and no demo row, and nothing here says which Pi or which
# port carries which board.
# tests/test_board_page_links.py fetches every docs.fpgas.online page named here.
BOARD_PAGES = {
    "arty": {
        "demos": True,
        "load": ("How to load your own design onto this Arty", f"{DOCS}/user/boards/arty-a7/load.html"),
        "links": ("Digilent Arty A7", (
            ("The Arty A7 here, and what its page offers", f"{DOCS}/user/boards/arty-a7/about.html"),
            ("How to load a design onto it from this page", f"{DOCS}/user/boards/arty-a7/load.html"),
            ("Digilent's reference for the Arty A7",
             "https://digilent.com/reference/programmable-logic/arty-a7/start"),
            ("openXC7, an open source toolchain for its Artix-7 FPGA", "https://github.com/openXC7"),
            ("F4PGA, an open source toolchain for its Artix-7 FPGA", "https://f4pga.org"),
        )),
    },
    "acorn": {
        "demos": False,
        "load": ("How to load your own design onto this Acorn", f"{DOCS}/user/boards/acorn/load.html"),
        "links": ("SQRL Acorn", (
            ("The Acorn here, and what its page offers", f"{DOCS}/user/boards/acorn/about.html"),
            ("How to load a design onto it from this page", f"{DOCS}/user/boards/acorn/load.html"),
            ("openXC7, an open source toolchain for its Artix-7 FPGA", "https://github.com/openXC7"),
        )),
    },
    "fomu": {
        "demos": False,
        "note": "A design loads through its bootloader over USB. A design without a USB core of its own leaves USB"
                " after the load: Reset brings the bootloader back, and the board is ready when the status log says"
                " fpga-verified, about 100 s after the press.",
        "load": ("How to load your own design onto this Fomu", f"{DOCS}/user/boards/fomu-evt/load.html"),
        "links": ("Fomu EVT", (
            ("The Fomu EVT here, and what its page offers", f"{DOCS}/user/boards/fomu-evt/about.html"),
            ("How to load a design onto it from this page", f"{DOCS}/user/boards/fomu-evt/load.html"),
        )),
    },
    "netv2": {
        "demos": False,
        "load": ("How to load your own design onto this NeTV2", f"{DOCS}/user/boards/netv2/load.html"),
        "links": ("Kosagi NeTV2", (
            ("The NeTV2 here, and what its page offers", f"{DOCS}/user/boards/netv2/about.html"),
            ("How to load a design onto it from this page", f"{DOCS}/user/boards/netv2/load.html"),
            ("openXC7, an open source toolchain for its Artix-7 FPGA", "https://github.com/openXC7"),
        )),
    },
    "tt": {  # only the FPGA demo board is shown here (TT_SHOWN_HERE)
        "demos": False,
        "load": ("How to build your own design and load it, on the Tiny Tapeout site",
                 f"{DOCS}/user/boards/tt-fpga/own-bitstream.html"),
        "links": ("Tiny Tapeout FPGA demo board", (
            ("The Tiny Tapeout site, where this board has the Commander and ready-made designs", TT_SITE),
            ("What the board is", f"{DOCS}/user/boards/tt-fpga/about.html"),
            ("How to build your own bitstream and run it on the Tiny Tapeout site",
             f"{DOCS}/user/boards/tt-fpga/own-bitstream.html"),
        )),
    },
}

# The links every board page has, whatever the board.
PAGE_LINKS = ("This page", (
    ("What each part of this page does", f"{DOCS}/user/boards/board-page.html"),
    ("What the camera shows", f"{DOCS}/user/boards/camera.html"),
    ("How to reset the board, and what a reset clears", f"{DOCS}/user/boards/reset.html"),
    ("How to reach the board with your own ssh client", f"{DOCS}/user/own-ssh-client.html"),
))


# A Tiny Tapeout board is named by what it is, which is its variant.
TT_TITLES = {
    "tt-fpga": "TT FPGA",
    "tt-asic": "TT ASIC",
}

# The Tiny Tapeout variants this site's own list shows. An allow-list: an
# ASIC board, one that was not identified, and anything unexpected are not
# shown.
TT_SHOWN_HERE = ("tt-fpga",)


def is_tiny_tapeout(board):
    """Whether a reported board is, or says it is, a Tiny Tapeout board: by
    the board module that checked it or by its identity's kind."""
    return "tt" in (board["board"].lower(), board.get("identity", {}).get("kind", "").lower())


def shown_here(board):
    """Whether this site's own pages show a board a Pi reported. An entry
    that could not be read is not shown. A Tiny Tapeout board is shown only
    when the board module and the identity's kind (when there is one) both
    say `tt` and the variant is on the allow-list: anything that disagrees
    with itself is hidden rather than believed."""
    if not board["board"]:
        return False
    if not is_tiny_tapeout(board):
        return True
    kind = board.get("identity", {}).get("kind", "tt")
    return board["board"] == "tt" and kind == "tt" and board.get("variant") in TT_SHOWN_HERE


def board_title(board):
    """A reported board as people read it: its title and, when one was read,
    its variant ("Acorn (cle-215+)"). A Tiny Tapeout board's title says its
    variant already. A board this site has no title for keeps the kind the
    Pi sent."""
    if board["board"] == "tt" and board.get("variant") in TT_TITLES:
        return TT_TITLES[board["variant"]]
    title = BOARD_TITLES.get(board["board"], "Tiny Tapeout" if board["board"] == "tt" else board["board"])
    variant = board.get("variant")
    return f"{title} ({variant})" if variant and variant != "-" else title


@dataclass(frozen=True)
class Pi:
    port: int
    switch: int | None = None  # None: the legacy flat scheme
    found: tuple = ()  # the boards its FPGA check reported this boot
    check: Check | None = None  # that check: its machine, its whole report and when it was made

    @classmethod
    def from_hostname(cls, hostname, found=(), check=None):
        """The Pi a registered hostname names, or None for one that names
        no port."""
        m = _HOSTNAME.fullmatch(hostname)
        if m is None:
            return None
        if m["flat"] is not None:
            return cls(port=int(m["flat"]), found=tuple(found), check=check)
        return cls(port=int(m["port"]), switch=int(m["switch"]), found=tuple(found), check=check)

    @property
    def hostname(self):
        if self.switch is None:
            return f"pi{self.port}"
        return f"pi-sw{self.switch}-p{self.port}"

    @property
    def ip(self):
        if self.switch is None:
            return f"10.21.0.{100 + self.port}"
        return f"10.21.{self.switch}.{self.port}"

    @property
    def ssh_port(self):
        """The gateway's per-Pi ssh dnat port (e.g. 23422 -> 10.21.2.34:22)."""
        if self.switch is None:
            return (100 + self.port) * 100 + 22
        return self.switch * 10000 + self.port * 100 + 22

    @property
    def stream_url(self):
        return f"/live/{self.hostname}.m3u8"

    @property
    def whep_url(self):
        # WebRTC low-latency live view (mediamtx via nginx /cam/<host>/whep);
        # same stream key as HLS: the hostname, not the bare port.
        return f"/cam/{self.hostname}/whep"

    @property
    def boards(self):
        return ", ".join(board_title(board) for board in self.found if board["board"])

    @property
    def kinds(self):
        """The kinds of board this Pi's FPGA check reported, each once, in
        the check's order."""
        return tuple(dict.fromkeys(board["board"] for board in self.found if board["board"]))

    @property
    def has_demos(self):
        """Whether the page's demo buttons are for a board this Pi reported."""
        return any(BOARD_PAGES.get(kind, {}).get("demos") for kind in self.kinds)

    @property
    def load_links(self):
        """((text, url), ...): how to get a design onto each kind of board this Pi reported, in the check's order."""
        return tuple(BOARD_PAGES[kind]["load"] for kind in self.kinds if kind in BOARD_PAGES)

    @property
    def link_sections(self):
        """The "Useful links" sections: (heading, ((text, url), ...)) for each
        kind of board this Pi reported, in the check's order, then the links
        every board page has. A site without the Tiny Tapeout pages links to none."""
        own = []
        for heading, links in (BOARD_PAGES[kind]["links"] for kind in self.kinds if kind in BOARD_PAGES):
            own.append((heading, tuple((text, f"{ttsite_address()}/" if url == TT_SITE else url) for text, url in links
                                       if url != TT_SITE or ttsite_address())))
        return (*own, PAGE_LINKS)


def offered(hostnames=None):
    """The Pis to offer, in (switch, port) order: those whose registered
    machine has checked in recently and passed its FPGA check this boot
    (fleet.services.offered_checks), and whose page is about no held board
    (page_hold). The others still boot and take ssh, so
    someone can log in and see what is wrong, but users are not sent to
    them. `hostnames`: of those hostnames only."""
    pis = (Pi.from_hostname(host, check.boards, check) for host, check in offered_checks(hostnames).items()
           if page_hold(check.held_boards, check.holds) is None)
    return sorted((pi for pi in pis if pi is not None),
                  key=lambda pi: (pi.switch or 0, pi.port))


def page_hold(boards, holds):
    """The hold (fleet.services.held) that keeps a Pi's page, uploads and ping from visitors, or None. `holds`: of each of
    `boards`. One page serves every board of a Pi that this site shows, so a hold on any of them counts; one on a board
    of the Tiny Tapeout site does not, which holds it there, unless the Pi has no other board."""
    of = list(zip(boards, holds, strict=False))
    shown = [hold for board, hold in of if shown_here(board)]
    return max(filter(None, shown or [hold for _, hold in of]), key=lambda hold: hold.until, default=None)


def site_hold(boards, holds, ttsite=False):
    """The hold that keeps from visitors what one site serves on a Pi, or None: on the Tiny Tapeout site (`ttsite`) a
    hold on its Tiny Tapeout board, on this site the hold page_hold() names. `holds`: of each of `boards`."""
    if not ttsite:
        return page_hold(boards, holds)
    of = [hold for board, hold in zip(boards, holds, strict=False) if is_tiny_tapeout(board)]
    return max(filter(None, of), key=lambda hold: hold.until, default=None)


def hold_on(hostname, ttsite=False):
    """The hold that keeps the page of the Pi with this hostname from visitors, or None; with `ttsite`, the hold that
    keeps its Tiny Tapeout board from them (site_hold)."""
    machine = machine_hosts([hostname]).get(hostname)
    return next((site_hold(m["last_boards"], m["holds"], ttsite) for m in (reporting_machines([machine]) if machine
                                                                           else ())), None)


def offered_pi(hostname, ttsite=None):
    """The Pi with this hostname, if it has checked in and passed its FPGA check this boot, or None. What ping and
    upload go by, and a hold on one board of it takes nothing from another:

    - ping (`ttsite` None) serves the Pi, so it is refused only when every board of the Pi is held;
    - an upload through this site (`ttsite` False) is refused when its page is held (page_hold), and one through the
      Tiny Tapeout site (True) when its Tiny Tapeout board is (site_hold)."""
    check = offered_checks([hostname]).get(hostname)
    if check is None:
        return None
    if ttsite is None:
        if check.holds and all(check.holds):
            return None
    elif site_hold(check.held_boards, check.holds, ttsite) is not None:
        return None
    return Pi.from_hostname(hostname, check.boards, check)


def listed(hostnames=None):
    """The offered Pis this site's own pages show, each with only the boards
    shown here (shown_here). A Pi that reported boards and has none left is
    not listed; one whose report named no board at all is listed as it
    always was. `hostnames`: of those hostnames only (one host's own page)."""
    pis = []
    for pi in offered(hostnames):
        shown = tuple(board for board in pi.found if shown_here(board))
        if shown or not pi.found:
            pis.append(replace(pi, found=shown))
        else:
            log.info("%s is not listed: none of the boards it reported is shown here", pi.hostname)
    return pis


def listed_pi(hostname):
    """The listed Pi with this hostname, or None."""
    return next((pi for pi in listed() if pi.hostname == hostname), None)
