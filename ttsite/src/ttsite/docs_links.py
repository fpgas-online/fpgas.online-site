"""Curated Tiny Tapeout documentation index shown at /docs/ and linked from board pages."""

# The shuttles the catalogue may name that have a page at tinytapeout.com/chips/<shuttle>/: {shuttle: its short name}.
# tt03p5 and tt10 have none. That site answers 200 with the title "404 Page not found" for a page it does not have, so
# a chip is linked only when it is listed here, and tests/test_tt_links.py reads each page's title.
CHIP_PAGES = {
    **{f"tt{n:02d}": f"TT{n:02d}" for n in range(1, 10)},
    "ttsky25a": "SKY 25a",
    "ttsky25b": "SKY 25b",
    "ttihp25a": "IHP 25a",
    "ttgf0p2": "GF 0.2",
    "ttgf0p3": "GF 0.3",
}

# Every shuttle, the oldest first, with the name that follows "Tiny Tapeout": the list's order, and how a page names a
# chip. Order and names are those of https://index.tinytapeout.com/index.json, Tiny Tapeout's own list, on 12 December
# 2026 (with "0.3" for its "0p3"). tt01 and tt10 are not in it; each stands by its number.
SHUTTLES = {
    "tt01": "1", "tt02": "2", "tt03": "3", "tt03p5": "3.5", "tt04": "4", "tt05": "5", "tt05of": "5 Open Frame",
    "tt06": "6", "tt07": "7", "ttihp0p1": "IHP 0.1", "tt08": "8", "ttihp0p2": "IHP 0.2", "tt09": "9", "tt10": "10",
    "ttihp25a": "IHP 25a", "ttihp0p3": "IHP 0.3", "ttcad25a": "CAD 25a", "ttihp25b": "IHP 25b", "ttsky25a": "SKY 25a",
    "ttgf0p1": "GF 0.1", "ttsky25b": "SKY 25b", "ttgf0p2": "GF 0.2", "ttihp26a": "IHP 26a", "ttihp0p4": "IHP 0.4",
    "ttsky26a": "SKY 26a", "ttsky26b": "SKY 26b", "ttgf26a": "GF 26a", "ttgf26b": "GF 26b", "ttgf0p3": "GF 0.3",
    "ttsky26c": "SKY 26c", "ttihp26b": "IHP 26b", "ttsky26d": "SKY 26d", "ttsky26e": "SKY 26e", "ttboat26": "BOAT 26",
    "ttgf26c": "GF 26c", "ttgf26d": "GF 26d", "ttgf26e": "GF 26e", "ttgf26f": "GF 26f",
}
_LAUNCHED = {shuttle: place for place, shuttle in enumerate(SHUTTLES)}


def launched(shuttle):
    """A shuttle's place in the order of SHUTTLES. One this list does not have is taken for newer than it, so a new chip
    is first in the list and not lost at its end; a board that named no shuttle ("") is older than all."""
    return _LAUNCHED.get(shuttle, len(SHUTTLES)) if shuttle else -1


def chip_url(shuttle):
    """The Tiny Tapeout site's page of a shuttle's chip, or ""."""
    return f"https://tinytapeout.com/chips/{shuttle}/" if shuttle in CHIP_PAGES else ""


DOCS = "https://docs.fpgas.online/en/latest"
USER_BOARDS = f"{DOCS}/user/boards"
OWN_BITSTREAM = f"{USER_BOARDS}/tt-fpga/own-bitstream.html"  # its title is "How to run your own design"

# What a visitor with a board's page open wants to do, by the kind of board, each on our own documentation; the page
# shows them under its title.
HOW_TO = {
    "fpga": (
        ("Run one of its designs", f"{USER_BOARDS}/tt-fpga/run-design.html"),
        ("Run your own design", OWN_BITSTREAM),
        ("What this board is", f"{USER_BOARDS}/tt-fpga/about.html"),
    ),
    "asic": (
        ("Select a design on the chip and drive it", f"{USER_BOARDS}/tt-asic/select-design.html"),
        ("What this board is", f"{USER_BOARDS}/tt-asic/about.html"),
    ),
}
# "Useful links" of a board's page: what every board shares, after what its kind adds.
USEFUL = {
    "fpga": (
        ("The ready-made designs' source", "https://github.com/fpgas-online/tinytapeout-fpga-demos"),
        ("tt-fpga-compiler: build a design for this board", "https://github.com/TinyTapeout/tt-fpga-compiler"),
    ),
}
USEFUL_ALL = (
    ("Demo board guide", "https://tinytapeout.com/guides/get-started-demoboard/"),
    ("MicroPython SDK docs", "https://github.com/TinyTapeout/tt-micropython-firmware"),
    ("Pinouts", "https://tinytapeout.com/specs/pinouts/"),
    ("The Commander's source, as used here", "https://github.com/fpgas-online/tt-commander-app"),
    ("Tiny Tapeout", "https://tinytapeout.com/"),
)

SECTIONS = [
    {"title": "Using the boards here", "links": [
        {"label": "Run a design on an FPGA demo board", "url": f"{USER_BOARDS}/tt-fpga/run-design.html", "note": ""},
        {"label": "The designs that come with it", "url": f"{USER_BOARDS}/tt-fpga/designs.html", "note": "inputs, clock and source of each"},
        {"label": "How to run your own design", "url": OWN_BITSTREAM, "note": "on an FPGA demo board"},
        {"label": "Select a design on a chip demo board", "url": f"{USER_BOARDS}/tt-asic/select-design.html", "note": ""},
        {"label": "Power-cycle a board, and what that clears", "url": f"{USER_BOARDS}/reset.html", "note": ""},
        {"label": "What the camera shows", "url": f"{USER_BOARDS}/camera.html", "note": ""},
    ]},
    {"title": "Getting started", "links": [
        {"label": "Tiny Tapeout", "url": "https://tinytapeout.com/", "note": "the project"},
        {"label": "Demo board guide", "url": "https://tinytapeout.com/guides/get-started-demoboard/", "note": "the board that carries each chip and FPGA here"},
        {"label": "Commander app (upstream)", "url": "https://github.com/TinyTapeout/tt-commander-app", "note": "Tiny Tapeout's own app for a demo board"},
        {"label": "Commander app (fpgas.online fork)", "url": "https://github.com/fpgas-online/tt-commander-app", "note": "the version on the board pages here, which reaches a board through this site"},
    ]},
    {"title": "Specs", "links": [
        {"label": "Tech specs", "url": "https://tinytapeout.com/specs/", "note": ""},
        {"label": "Pinouts & PMODs", "url": "https://tinytapeout.com/specs/pinouts/", "note": ""},
        {"label": "MicroPython SDK / firmware", "url": "https://github.com/TinyTapeout/tt-micropython-firmware", "note": "the program on the demo board; the Commander's REPL tab is its Python prompt"},
        {"label": "Demo board PCB", "url": "https://github.com/TinyTapeout/tt-demo-pcb", "note": ""},
    ]},
    {"title": "FPGA emulation", "links": [
        {"label": "FPGA breakout guide", "url": "https://tinytapeout.com/guides/fpga-breakout/", "note": "the board with the iCE40UP5K FPGA that takes the chip's place"},
        {"label": "tt-support-tools", "url": "https://github.com/TinyTapeout/tt-support-tools", "note": "its tt_fpga.py builds a Tiny Tapeout project for the FPGA board"},
        {"label": "Breakout PCB", "url": "https://github.com/TinyTapeout/breakout-pcb", "note": ""},
    ]},
    {"title": "Chips", "links": [
        {"label": name, "url": chip_url(shuttle), "note": ""} for shuttle, name in CHIP_PAGES.items()
    ]},
    {"title": "KianV", "links": [
        {"label": "KianV uLinux SoC (TT06)", "url": "https://tinytapeout.com/chips/tt06/tt_um_kianV_rv32ima_uLinux_SoC/", "note": ""},
        {"label": "kianRiscV", "url": "https://github.com/splinedrive/kianRiscV", "note": "source + Linux images"},
        {"label": "QSPI Pmod", "url": "https://github.com/mole99/qspi-pmod", "note": "flash + PSRAM the SoC needs"},
    ]},
    {"title": "This instance", "links": [
        {"label": "fpgas.online", "url": "https://fpgas.online/", "note": "the boards with other FPGAs"},
        {"label": "How fpgas.online works", "url": f"{DOCS}/admin/how-it-works.html", "note": "the servers and Raspberry Pis behind these pages"},
        {"label": "Source: fpgas.online-site", "url": "https://github.com/fpgas-online/fpgas.online-site", "note": ""},
    ]},
]
