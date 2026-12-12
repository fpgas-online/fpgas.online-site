"""Text on the Tiny Tapeout pages can be read: a contrast of at least 4.5:1 (WCAG 2.1 AA). Issue #216: text on the cards of
boards that are not connected was 2.1:1, and white on the power button 2.9:1."""

import re
from pathlib import Path

import pytest

CSS = (Path(__file__).parents[1] / "ttsite/src/ttsite/static/ttsite/ttsite.css").read_text()


def rule(selector):
    """{property: value} of the rule with exactly this selector."""
    (body,) = re.findall(rf"^{re.escape(selector)} {{(.*?)}}", CSS, re.M | re.S)
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
    return dict(re.findall(r"([\w-]+): ([^;]+);", body))


def luminance(colour):
    digits = colour.removeprefix("#")
    digits = "".join(d * 2 for d in digits) if len(digits) == 3 else digits
    parts = [int(digits[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    parts = [p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def contrast(one, other):
    light, dark = sorted((luminance(one), luminance(other)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


@pytest.mark.parametrize("text, behind", [
    (rule(".tt-btn")["color"], rule(".tt-btn--warn")["background"]),
    (rule(".tt-soon")["color"], rule(".tt-card--soon")["background"]),
    (rule(".tt-help")["color"], rule(".tt-card--soon")["background"]),
    (rule(":root")["--tt-primary"], rule(".tt-card--soon")["background"]),  # its links
    (rule(".tt-pill--unknown")["color"], rule(".tt-pill--unknown")["background"]),
    (rule(".tt-design--loading")["color"], rule(":root")["--tt-paper"]),
])
def test_text_can_be_read(text, behind):
    assert contrast(text, behind) >= 4.5


def over(text, behind, opacity):
    """The colour that `text` shown with this opacity has on `behind`."""
    def parts(colour):
        digits = colour.removeprefix("#")
        digits = "".join(d * 2 for d in digits) if len(digits) == 3 else digits
        return [int(digits[i:i + 2], 16) for i in (0, 2, 4)]
    return "#" + "".join(f"{round(t * opacity + b * (1 - opacity)):02x}" for t, b in zip(parts(text), parts(behind)))


@pytest.mark.parametrize("selector", [".tt-nav a", ".tt-nav__ext"])
def test_the_menu_can_be_read(selector):
    behind, menu = rule(":root")["--tt-primary"], rule(".tt-nav a")
    opacity = float(rule(selector).get("opacity", menu["opacity"]))
    assert contrast(over(menu["color"], behind, opacity), behind) >= 4.5


def test_no_opacity_takes_the_contrast_away_again():
    assert "opacity" not in rule(".tt-card--soon")
