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
HOW_TO["kianv"] = HOW_TO["asic"]  # a KianV SoC is a design on such a chip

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
        {"label": "Demo board guide", "url": "https://tinytapeout.com/guides/get-started-demoboard/", "note": "the board you are driving"},
        {"label": "Commander app (upstream)", "url": "https://github.com/TinyTapeout/tt-commander-app", "note": "what this page embeds"},
        {"label": "Commander app (fpgas.online fork)", "url": "https://github.com/fpgas-online/tt-commander-app", "note": "web-transport fork"},
    ]},
    {"title": "Specs", "links": [
        {"label": "Tech specs", "url": "https://tinytapeout.com/specs/", "note": ""},
        {"label": "Pinouts & PMODs", "url": "https://tinytapeout.com/specs/pinouts/", "note": ""},
        {"label": "MicroPython SDK / firmware", "url": "https://github.com/TinyTapeout/tt-micropython-firmware", "note": "the REPL you see in the terminal tab"},
        {"label": "Demo board PCB", "url": "https://github.com/TinyTapeout/tt-demo-pcb", "note": ""},
    ]},
    {"title": "FPGA emulation", "links": [
        {"label": "FPGA breakout guide", "url": "https://tinytapeout.com/guides/fpga-breakout/", "note": "iCE40UP5K ASIC simulator"},
        {"label": "tt-support-tools", "url": "https://github.com/TinyTapeout/tt-support-tools", "note": "tt_fpga.py harden / configure"},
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
        {"label": "fpgas.online", "url": "https://fpgas.online/", "note": "the general FPGA boards"},
        {"label": "How fpgas.online works", "url": f"{DOCS}/admin/how-it-works.html", "note": "the servers and Raspberry Pis behind these pages"},
        {"label": "Source: fpgas.online-site", "url": "https://github.com/fpgas-online/fpgas.online-site", "note": ""},
    ]},
]
