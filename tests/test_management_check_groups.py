"""The Pi table's check columns in groups, in dependency order (Tim, 15 Oct 2026, site #127), and the table's looks
that come with #127: Serial and ID in a fixed-width font, no sort arrow beside a header's word."""

import pathlib

import pytest
from django.apps import apps
from management.views.fpgas import _mark

from management import check_groups, fpga


def test_jtag_comes_first_and_groups_keep_their_order():
    names = ["pcie-link", "ddr", "uart", "jtag", "flash", "wiring"]
    assert check_groups.grouped(names, {}) == [("basic", ["jtag", "wiring"]), ("memory", ["flash", "ddr"]),
                                           ("peripherals", ["uart"]),
                                           ("board specific", ["pcie-link"])]


def test_a_check_no_group_names_is_shown_last_under_not_grouped_never_hidden():
    assert check_groups.grouped(["jtag", "new-thing", "ddr", "other-thing"], {}) == [
        ("basic", ["jtag"]), ("memory", ["ddr"]), (check_groups.NOT_GROUPED, ["new-thing", "other-thing"])]


def test_a_check_only_the_reports_know_goes_after_the_known_ones_of_the_group_they_name():
    detail = {"result": "pass", "board0": "fomu evt pass", "board0_tests": "header-load=pass foboot=pass odd=pass",
              "board0_groups": "header-load=board-specific foboot=memory odd=no-such-group broken ="}
    [board] = fpga.report_boards(detail)
    assert board["groups"] == {"header-load": "board specific", "foboot": "memory"}
    # the site's own group of a check it knows stands: one verify older than another must not move a column
    assert check_groups.grouped([n for n, _ in board["tests"]], check_groups.said_groups([board])) == [
        ("board specific", ["foboot", "header-load"]), (check_groups.NOT_GROUPED, ["odd"])]


def test_two_reports_that_differ_on_a_checks_group_give_one_answer_in_any_order():
    boards = [{"groups": {"warp": "peripherals"}}, {"groups": {"warp": "memory"}}, {"groups": {}}]
    assert check_groups.said_groups(boards) == check_groups.said_groups(boards[::-1]) == {"warp": "memory"}


@pytest.mark.parametrize("sent, groups", [
    (None, {}), (["jtag=basic"], {}), (7, {}), ("", {}), ("=basic jtag= jtag", {}),
    ("warp=memory warp=basic", {"warp": "basic"}), ("pin-id=basic", {"wiring": "basic"}),
    ("<b>x</b>=memory", {"<b>x</b>": "memory"}),  # shown through a template, which escapes it
])
def test_odd_groups_from_a_pi_are_left_out(sent, groups):
    assert fpga.test_groups({"board0_groups": sent}, 0) == groups


def test_a_board_gets_a_wiring_mark_or_its_own_reason():
    """Site #165: verify gives an Acorn, a NeTV2 and a Fomu a wiring result from the tests of their wires, and the
    page said that it does not apply to them. A PCIe card that is no Acorn gets no check at all from verify."""
    def mark(board):
        return _mark(fpga.report_boards({"result": "fail", "board0": f"{board} fail"})[0], "wiring")[0]

    for board in ("acorn cle-215+", "netv2 a7-35", "fomu evt"):
        assert mark(board).mark == "⊘", board
    card = mark("xilinx-pcie -")
    assert (card.mark, card.title) == ("–", "wiring not applicable to PCIe card: there is no test design for this card "
                                            "yet (fpgas.online-test-designs#238)")
    assert "PCIe card" not in check_groups.types_running("jtag")


def test_basic_holds_only_checks_more_than_one_board_type_gets_and_header_is_board_specific():
    # Tim, 16 Oct 2026: "Why is `header` in basic when it appears to be fomu only?" (td #361, td PR #363)
    assert check_groups.GROUP_OF["header"] == "board specific"
    for name in dict(check_groups.GROUPS)["basic"]:
        types = [t for t, (planned, _, _) in check_groups.PLANNED.items() if name in planned]
        assert len(types) > 1, (name, types)


def test_every_check_fpgas_verify_runs_at_welland_has_a_group():
    """The checks the fleet reported on 15 Oct 2026 (welland's /fleet/ columns): none may fall into "not grouped"."""
    seen = ["pcie-link", "pcie-bar0", "rp1-pio", "jtag", "flash", "ddr", "p2-uart", "p2-serial", "scratch", "p2-gpio",
            "uart", "spiflash", "ethernet", "pin-id", "header", "foboot", "foboot-after", "sdk", "dip-switches",
            "wiring"]
    assert all(check_groups.name(name) in check_groups.GROUP_OF for name in seen)


def test_the_fomus_load_over_the_header_is_grouped_with_its_other_checks():
    """fpgas.online-test-designs #367: `header-load` loads the Fomu EVT over the Pi's header, after foboot's check."""
    assert check_groups.grouped(["header", "foboot", "header-load", "uart", "foboot-after"]) == [
        ("peripherals", ["uart"]), ("board specific", ["foboot", "header-load", "foboot-after", "header"])]


def _css():
    return (pathlib.Path(apps.get_app_config("management").path) / "static/management/management.css").read_text()


def test_serial_and_id_are_in_a_fixed_width_font():
    css = _css()
    rule = css.split(".mgmt-hosts td.mgmt-c-serial, .mgmt-hosts td.mgmt-c-id { font-family:", 1)[1].split("}", 1)[0]
    assert "monospace" in rule


def test_the_sort_arrow_sits_under_a_header_word_so_it_widens_no_column():
    assert ".mgmt-table th:not(.mgmt-checkhead) .mgmt-sort::after { display: block; }" in _css()


def test_every_board_type_gets_each_common_check_or_says_why_it_does_not_apply():
    """Tim, 15 Oct 2026 (site #129): "*Anything* which has an FPGA should be getting jtag, anything which has wires
    should be getting wiring, etc." Every type in the site's copy of verify's lists gets jtag, wiring, flash, ddr, uart
    and ethernet, or carries verify's reason why one does not apply. A TT board whose variant is not settled is judged
    on jtag, flash, ddr and ethernet only: whether it gets wiring and uart depends on the variant verify could not
    settle."""
    for title, (checks, not_applicable, unwritten) in check_groups.PLANNED.items():
        common = ("jtag", "flash", "ddr", "ethernet") if title == "TT board, not identified" else check_groups.COMMON
        for check in common:
            assert (check in checks) != (check in not_applicable), (title, check)
        assert set(unwritten) <= set(checks), title  # a test not written yet is still planned
        assert all(not_applicable.values()), title  # every "not applicable" has its reason
