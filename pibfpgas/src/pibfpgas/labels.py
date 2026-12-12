"""What a visitor reads about an offered Pi's boards: each by the name on its own label, never by the switch port its Pi
is on (Tim, 4 October 2026), and its boot check's result with its time. The names are management.fpga's, so the visitor
pages and the dashboards cannot call one board two names."""

from dataclasses import dataclass

from fleet.timeago import said_ago_time
from management.fpga import report_boards
from ttsite.boards import SERIAL
from ttsite.middleware import ttsite_address

from management import check_docs

from .pis import BOARD_PAGES


@dataclass(frozen=True)
class BoardLabel:
    name: str  # "acorn-sycamore", "TT FPGA 4df39a7a6856f86f", "Fomu"
    type: str  # "Acorn CLE-215+"; "" when the name says it
    id: str  # the value printed under the name on its label; "" when the name has it or there is none
    tests: tuple  # the names of the tests it passed in its boot check, in the check's order
    tt_url: str = ""  # a Tiny Tapeout board's own page on the Tiny Tapeout site; "" at a site without one


def label(board):
    """The BoardLabel of one board of management.fpga.report_boards()."""
    tests = tuple(name for name, result in board["tests"] if result == "pass")
    # ttsite.boards.page: a board's serial always leads to its page there (a Pi sent it: only one that is plainly one)
    serial = board["usb_serial"]
    tt_url = f"{ttsite_address()}/board/tt-{serial}/" if ttsite_address() and SERIAL.fullmatch(serial) else ""
    if board["name"] != board["title"]:  # rpi-hwid has a name for it
        return BoardLabel(board["name"], board["type"], board["label_id"], tests, tt_url)
    if board["label_id"]:  # its type and the id its check read: "TT FPGA 4df39a7a6856f86f"
        return BoardLabel(board["label"], "" if board["type"] == board["title"] else board["type"], "", tests, tt_url)
    return BoardLabel(board["type"], "", "", tests, tt_url)


def labels(pi):
    """The BoardLabel of each board of `pi` its page shows (pibfpgas.pis.listed), in its check's order."""
    if pi.check is None:
        return ()
    return tuple(label(reported) for reported, found in zip(report_boards(pi.check.detail), pi.check.boards, strict=True)
                 if any(found is shown for shown in pi.found))


def checked(pi):
    """When its boot check passed, as `<time>` html: "2 d ago", the exact time in UTC as its title."""
    return said_ago_time(pi.check.at) if pi.check else ""


@dataclass(frozen=True)
class Card:
    pi: object
    boards: tuple
    checked: str

    @classmethod
    def of(cls, pi):
        return cls(pi, labels(pi), checked(pi))

    @property
    def title(self):
        """The boards' names, or the Pi's host name when its check passed and named no board."""
        return " + ".join(board.name for board in self.boards) or self.pi.hostname

    @property
    def types(self):
        return " + ".join(board.type for board in self.boards if board.type)

    @property
    def ids(self):
        return " + ".join(board.id for board in self.boards if board.id)

    @property
    def tests(self):
        """((name, the docs of that test or ""), ...): the tests its boards passed, each name once."""
        names = dict.fromkeys(test for board in self.boards for test in board.tests)
        return tuple((name, check_docs.url(name)) for name in names)

    @property
    def takes_uploads(self):
        """Whether its page has the upload form: not when all it carries is Tiny Tapeout boards whose designs are
        loaded on the Tiny Tapeout site; a file sent to the Pi would go nowhere near the FPGA."""
        return any(kind != "tt" for kind in self.pi.kinds) or not self.pi.kinds or not ttsite_address()

    @property
    def boot_check_docs(self):
        return check_docs.BOOT_CHECK

    @property
    def note(self):
        """What a visitor should know before choosing it: "" or that no design can be loaded."""
        return " ".join(BOARD_PAGES[kind]["note"] for kind in self.pi.kinds if "note" in BOARD_PAGES.get(kind, {}))
