"""On a phone a board's camera comes right after its heading and boot-check line, before the upload form and the buttons
(site issue 350: at 360 px only 76 to 83 px of the camera showed on the first screen). The order is CSS only, under
800 px wide: the template's order, which a keyboard and a screen reader follow, is today's at every width, and a desktop
keeps its table. Why not the template order: the desktop is a table whose rows fix the order (heading and upload, then
the buttons, then the camera beside the terminal); moving the camera up in the source would need a grid to keep the
desktop's look and would then put the camera before the upload form in the desktop's reading order, where a keyboard is
common, while it is drawn after it."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FPGA = ROOT / "pibfpgas/src/pibfpgas/templates/fpga.html"
PHONE = "(max-width: 800px)"


def style():
    blocks = re.findall(r"<style>(.*?)</style>", FPGA.read_text(), flags=re.S)
    assert len(blocks) == 1
    return re.sub(r"/\*.*?\*/", "", blocks[0], flags=re.S)


def media_blocks(css, query):
    bodies = []
    for match in re.finditer(r"@media\s*" + re.escape(query) + r"\s*\{", css):
        depth, i = 1, match.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        bodies.append(css[match.end() : i - 1])
    return bodies


def phone_rules():
    found = {}
    for block in media_blocks(style(), PHONE):
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", block):
            found.setdefault(" ".join(sel.split()), []).append(body)
    return {sel: " ".join(bodies) for sel, bodies in found.items()}


def test_on_a_phone_the_cells_are_one_column_in_an_order_of_their_own():
    rules = phone_rules()
    assert "flex-direction: column" in rules["body > table > tbody"]
    assert "display: contents" in rules["body > table > tbody > tr"]
    assert "order: 2" in rules["body > table > tbody > tr > td"]


def test_the_heading_comes_first_then_the_camera():
    rules = phone_rules()
    assert "order: 0" in rules["body > table > tbody > tr > td:has(> h1[data-hostname])"]
    assert "order: 1" in rules["body > table > tbody > tr > td:has(> .camera)"]


def test_a_desktop_keeps_its_table():
    """No order and no flex on the board table outside the phone media query."""
    css = style()
    for body in media_blocks(css, PHONE):
        css = css.replace(body, "")
    assert not re.search(r"\border\s*:", css)
    assert "display: contents" not in css


def test_the_source_order_a_keyboard_and_a_screen_reader_follow_is_unchanged():
    """Heading, then the upload form (or the Tiny Tapeout load link), then the buttons, then the camera, then the
    terminal, then the status log: today's order, which the CSS order on a phone does not change."""
    html = FPGA.read_text()
    body = html[html.index("<body>") :]
    marks = ['<h1 data-hostname=', 'include "upload_form.html"', '<div class="controls">', '<div class="camera">',
             '<iframe id="wssh_if"', '<textarea id="log']  # fmt: skip
    places = [body.index(mark) for mark in marks]
    assert places == sorted(places)
