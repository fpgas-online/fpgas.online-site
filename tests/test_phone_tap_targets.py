"""On a phone, every control of a board's page and of a host's results page is big enough for a finger
(site issues 349 and 351, measured in Chrome at 390 and 360 px wide: buttons 20 to 21 px high, some touching, and
links of 12 to 16 px on the results page). The sizes live only inside the phone media queries, so a desktop keeps the
browser's own sizes: before and after pictures at 1280 px show the same layout."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FPGA = ROOT / "pibfpgas/src/pibfpgas/templates/fpga.html"
BANNER = ROOT / "pibfpgas/src/pibfpgas/templates/under_construction.html"
WHEP = ROOT / "pibfpgas/src/pibfpgas/static/js/whep-live.js"
MANAGEMENT = ROOT / "management/src/management/static/management/management.css"


def media_blocks(text, query):
    """The bodies of every `@media <query> { ... }` in `text`, braces balanced."""
    bodies = []
    for match in re.finditer(r"@media\s*" + re.escape(query) + r"\s*\{", text):
        depth, i = 1, match.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        bodies.append(text[match.end() : i - 1])
    return bodies


def rules(css):
    """{selector list, whitespace collapsed: declarations} of the plain rules in `css` (no nesting)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return {" ".join(sel.split()): body for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)}


def px(body, prop):
    found = re.search(r"(?:^|;|\s)" + re.escape(prop) + r"\s*:\s*(\d+)px", body)
    return int(found.group(1)) if found else None


def phone(text, query):
    blocks = media_blocks(text, query)
    assert blocks, f"no @media {query}"
    found = {}
    for block in blocks:
        found.update(rules(block))
    return found


def outside(text, query):
    """`text` without its `@media <query>` blocks."""
    for body in media_blocks(text, query):
        text = text.replace(body, "")
    return text


BOARD = "(max-width: 800px)"


def test_board_page_buttons_are_44_px_high_and_8_px_apart_on_a_phone():
    found = phone(FPGA.read_text(), BOARD)
    sel = next(s for s in found if "input[type=submit]" in s)
    for kind in ("input[type=submit]", "input[type=button]", "input[type=text]", "button"):
        assert kind in sel
    assert px(found[sel], "min-height") >= 44 and px(found[sel], "min-width") >= 44
    assert "margin: 4px" in found[sel]  # 4 px around each: 8 px between two
    assert px(found["input[type=file]::file-selector-button"], "min-height") >= 44


def test_the_players_own_controls_are_left_alone():
    """video.js's control bar is laid out by video.js (its buttons are 40 by 30): a margin or a width of ours would
    break it; the rewind button has a rule of its own."""
    sel = next(s for s in phone(FPGA.read_text(), BOARD) if "input[type=submit]" in s)
    assert "button:not(.video-js button):not(.whep-btn)" in sel


def test_standalone_links_on_the_board_page_are_24_px_high():
    found = phone(FPGA.read_text(), BOARD)
    sel = next(s for s in found if "p.load a" in s)
    assert ".top a" in sel
    assert "inline-block" in found[sel] and px(found[sel], "min-height") >= 24
    assert "display: block" in found["body > ul a"] and px(found["body > ul a"], "min-height") >= 24


def test_the_text_field_stays_inside_its_box_on_a_phone():
    """44 px high with 12 px of padding: without border-box and a cap, the field's size=36 ran past the box at
    360 px."""
    field = phone(FPGA.read_text(), BOARD)["input[type=text]"]
    assert "border-box" in field and "max-width: calc(100% - 8px)" in field


def test_rewind_and_banner_buttons_are_44_px_on_a_phone():
    assert px(phone(WHEP.read_text(), BOARD)[".whep-btn"], "min-height") >= 44
    dismiss = phone(BANNER.read_text(), BOARD)["#fo-uc-dismiss"]
    assert px(dismiss, "min-height") >= 44 and px(dismiss, "min-width") >= 44


RESULTS = {
    ".mgmt-goto": ("min-height", "min-width"),
    ".mgmt-table summary": ("min-height",),
    ".mgmt-poe-button": ("min-height",),
    ".mgmt-link-badge": ("height",),
    ".mgmt-nav a, p > a:only-child, .mgmt-table td > a": ("min-height",),
}


@pytest.mark.parametrize("selector", RESULTS)
def test_results_page_targets_are_24_px_on_a_phone(selector):
    found = phone(MANAGEMENT.read_text(), "(max-width: 40rem)")
    for prop in RESULTS[selector]:
        assert (px(found[selector], prop) or 0) >= 24, (selector, prop)


def test_marks_docs_and_sort_buttons_are_hit_over_24_px_without_growing():
    """Inside a table the marks, the "?" and the sort buttons keep their drawn size (a header never widens its column,
    #81): an invisible ::before reaches out to 12 px from each one's middle, so a finger hits it over 24 by 24 px."""
    found = phone(MANAGEMENT.read_text(), "(max-width: 40rem)")
    targets = ".mgmt-table th .mgmt-sort, .mgmt-doc, a.mgmt-test-pass, .mgmt-mark a"
    assert "position: relative" in found[targets]
    marks = found["a.mgmt-test-pass, .mgmt-mark a"]
    # boxes of their own, 24 px high and apart: on a phone a table's cells wrap into lines, 18 px apart before
    assert "inline-block" in marks and px(marks, "min-height") >= 24 and "margin: 2px 0" in marks
    hit = found[", ".join(t + "::before" for t in targets.split(", "))]
    assert "position: absolute" in hit and "inset: min(0px, calc(50% - 12px))" in hit and 'content: ""' in hit


def test_the_fleet_summary_rows_stay_in_line_with_their_24_px_count_links():
    """On a phone each summary row is a flex row of cells; a cell whose count is a 24 px link sat 2 px lower than one
    without (review of PR 352): the cells line up by their text."""
    found = phone(MANAGEMENT.read_text(), "(max-width: 40rem)")
    assert "align-items: baseline" in found[".mgmt-summary tr"]


def test_a_doc_link_after_a_jump_link_has_a_24_px_line_and_stays_a_circle():
    """In the facts table a row header is a 24 px jump link and a "?" that wraps under it; with margins that make its line
    24 px the "?"'s hit area stays on its own line instead of reaching over the jump link's bottom edge (review of PR
    352). The "?" is a circle 1.15em across: a height of its own would draw it as an oval (re-review of PR 352), so only
    its margins grow."""
    doc = phone(MANAGEMENT.read_text(), "(max-width: 40rem)")[".mgmt-goto + .mgmt-doc"]
    assert "margin-block: calc((24px - 1.15em) / 2)" in doc and "vertical-align: middle" in doc
    assert not re.search(r"(?:^|[;\s])(?:min-)?height\s*:|line-height\s*:", doc)


def test_results_dates_stay_on_one_line_on_a_phone():
    found = phone(MANAGEMENT.read_text(), "(max-width: 40rem)")
    assert "nowrap" in found[".mgmt-registrations td[data-sort], .mgmt-history td[data-sort]"]


@pytest.mark.parametrize(
    ("path", "query", "size"),
    [(FPGA, BOARD, "44px"), (BANNER, BOARD, "44px"), (WHEP, BOARD, "44px"), (MANAGEMENT, "(max-width: 40rem)", "24px")],
)
def test_a_desktop_keeps_its_sizes(path, query, size):
    """The finger sizes are only in the phone media queries."""
    assert not re.search(r"min-(?:height|width)\s*:\s*" + size, outside(path.read_text(), query))
