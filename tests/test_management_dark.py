"""Dark mode of the management and device pages (#161): one palette in management.css, a light and a dark value for each
colour that depends on the page behind it."""

import pathlib
import re

import pytest
from django.apps import apps
from django.test import Client

CSS = pathlib.Path(apps.get_app_config("management").path) / "static/management/management.css"
NAME = re.compile(r"--m-([\w-]+): (#[0-9a-f]{3,6});")


def palettes():
    css = re.sub(r"/\*.*?\*/", "", CSS.read_text(), flags=re.S)
    light = re.search(r":root \{(.*?)\}", css, re.S)
    dark = re.search(r"@media \(prefers-color-scheme: dark\) \{\s*html\.mgmt-scheme \{(.*?)\}\s*\}", css, re.S)
    rest = css.replace(light[0], "").replace(dark[0], "")
    return dict(NAME.findall(light[1])), dict(NAME.findall(dark[1])), dark[1], rest


def luminance(colour):
    digits = colour[1:] if len(colour) == 7 else "".join(c * 2 for c in colour[1:])
    parts = [int(digits[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_every_colour_has_a_light_and_a_dark_value_and_is_used():
    light, dark, block, rest = palettes()
    assert light.keys() == dark.keys() and "color-scheme: dark" in block  # the browser's own buttons and scroll bars
    base = (pathlib.Path(apps.get_app_config("fleet").path) / "templates/fleet/base.html").read_text()
    assert set(re.findall(r"var\(--m-([\w-]+)\)", rest + base)) == light.keys()
    assert not re.search(r"#[0-9a-f]{3,6}\b(?=[^<>{}]*;)", base)


def test_a_colour_written_out_in_a_rule_is_one_that_is_the_same_on_either_page():
    """A new rule with a light page's grey in it would be a light patch on the dark page."""
    fixed = {".mgmt-poe-button.mgmt-poe-to-off", ".mgmt-badge-fast", ".mgmt-badge-slow", ".mgmt-badge-err",
             ".mgmt-link-up rect.mgmt-led", ".mgmt-link-down rect.mgmt-led", ".mgmt-labels img"}
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", palettes()[3])
    written = {sel.strip() for sel, body in rules if re.search(r"#[0-9a-f]{3,6}\b|\b(white|black)\b(?!-)", body)}
    assert written == fixed


TEXTS = ("text", "text-2", "text-3", "muted", "quiet", "link", "good", "bad", "worst", "warn", "new", "reason", "known")


@pytest.mark.parametrize("text,behind", [
    *((t, b) for t in TEXTS for b in ("page", "stripe")),
    *(("text", b) for b in ("head", "head-group", "head-hover", "head-sorted", "target", "good-bg", "bad-bg", "none-bg",
                            "warn-bg", "new-bg", "infra-bg", "empty-bg")),
    *((t, "pre") for t in ("text", "focus", "json-str", "json-num", "quiet")),
    ("good", "good-bg"), ("bad", "bad-bg"), ("text-3", "none-bg"), ("warn", "warn-bg"), ("new", "new-bg"),
    ("toast-text", "toast"),
    *((f"ev-{k}", f"ev-{k}-bg") for k in ("network", "service", "identify", "check", "test", "other")),
])
def test_dark_text_can_be_read_on_what_is_behind_it(text, behind):
    dark = palettes()[1]
    assert contrast(dark[text], dark[behind]) >= 4.5, f"{contrast(dark[text], dark[behind]):.2f}"


@pytest.mark.django_db
def test_the_pages_follow_the_browser_except_in_the_light_only_look():
    """tinytapeout.fpgas.online's own look has no dark mode: a dark table in its white page would be the fault #161 is
    about the other way round."""
    for path in ("/management/", "/fleet/"):
        html = Client(HTTP_HOST="welland.fpgas.online").get(path, follow=True).content.decode()
        assert '<html lang="en" class="mgmt-scheme">' in html
    assert "mgmt-scheme" not in Client(HTTP_HOST="tinytapeout.fpgas.online").get("/management/", follow=True).content.decode()
