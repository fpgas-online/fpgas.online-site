"""No page loads a script, a style sheet or a font from a host we do not run (site issue 262).

video.js was loaded synchronously from vjs.zencdn.net and the Tiny Tapeout pages' Roboto from fonts.googleapis.com, so
a slow CDN held our pages up while our own servers were fine. Both are served from the site's static files now. This
reads every template and style sheet the site ships and fails on any load from another host: a <script src>, a <link
href> that is not an ordinary link, an <iframe src>, an @import or a url(). A link a visitor follows (<a href>) is not
a load. A URL on the site's own name ({{ domain_name }}) is ours."""

import base64
import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VIDEOJS = ROOT / "pibfpgas/src/pibfpgas/static/videojs/8.4.0"
# A URL with a host: http://x, https://x or //x, then the host.
HOSTED = r"(?:https?:)?//(?P<host>[^/\"'\s)]+)"
LOADS = [
    re.compile(r"<script\b[^>]*\bsrc=[\"']" + HOSTED, re.I),
    re.compile(r"<iframe\b[^>]*\bsrc=[\"']" + HOSTED, re.I),
    re.compile(r"<(?:img|source|video|audio)\b[^>]*\bsrc=[\"']" + HOSTED, re.I),
    re.compile(r"<link\b(?![^>]*\brel=[\"'](?:canonical|alternate)[\"'])[^>]*\bhref=[\"']" + HOSTED, re.I),
    re.compile(r"@import\s+(?:url\()?[\"']?" + HOSTED, re.I),
    re.compile(r"url\(\s*[\"']?" + HOSTED, re.I),
]


def shipped():
    """Every template and style sheet of every app, and the CSS a template carries inline."""
    files = [p for p in ROOT.glob("*/src/*/templates/**/*.html")] + [p for p in ROOT.glob("*/src/*/static/**/*.css")]
    assert len(files) > 20, files  # the globs must find the apps' files, else this test checks nothing
    return files


def outside_loads(text):
    return [m.group(0) for pattern in LOADS for m in pattern.finditer(text) if not m.group("host").startswith("{{")]


def test_no_template_or_style_sheet_loads_from_another_host():
    found = {str(p.relative_to(ROOT)): loads for p in shipped() if (loads := outside_loads(p.read_text()))}
    assert found == {}


def test_the_check_sees_each_kind_of_load():
    for line in ('<script src="https://vjs.zencdn.net/8.4.0/video.min.js"></script>',
                 '<link href="//vjs.zencdn.net/8.4.0/video-js.min.css" rel="stylesheet">',
                 '<link rel="stylesheet" href="https://fonts.googleapis.com/css?family=Roboto">',
                 '<iframe src="https://example.com/x"></iframe>', '<img src="http://example.com/a.png">',
                 '@import url("https://fonts.googleapis.com/css");', 'src: url(https://example.com/f.woff2);'):
        assert outside_loads(line), line
    for line in ('<a href="https://github.com/fpgas-online">GitHub</a>', '<script src="/static/js/a.js"></script>',
                 '<iframe src="https://{{ domain_name }}/wssh/"></iframe>', 'src: url("fonts/r.woff2");',
                 'url(data:application/font-woff;charset=utf-8;base64,AAAA)'):
        assert not outside_loads(line), line


def sri(path):
    return "sha384-" + base64.b64encode(hashlib.sha384(path.read_bytes()).digest()).decode()


def test_our_video_js_is_8_4_0_as_the_cdn_served_it_and_every_page_checks_it():
    """The integrity values are those the Tiny Tapeout pages had pinned for the CDN's files, so our copies are those
    files; each page that loads them carries the same values, so a changed copy fails in the browser, not silently."""
    js, css = sri(VIDEOJS / "video.min.js"), sri(VIDEOJS / "video-js.min.css")
    assert js == "sha384-8xYKfmtsU5lgse5NLwJgMVIc2jwyIq7ktrA0EmhKN23PmmrAyXWp6RKrVDm9I7Zd"
    assert css == "sha384-O1693jhBwPB1XLjzKaEPKj9CE0BvhyJDxjHuSIdJbnnwUdvYJdSpeNirj4SI6ykY"
    assert "Licensed under the Apache License, Version 2.0" in (VIDEOJS / "LICENSE").read_text()
    templates = [p for p in shipped() if "videojs/8.4.0/" in p.read_text()]
    assert len(templates) == 3, templates  # the board page, the board list, the Tiny Tapeout pages' head
    for p in templates:
        text = p.read_text()
        assert f'video.min.js" integrity="{js}"' in text and f'video-js.min.css" rel="stylesheet" integrity="{css}"' in text, p


def test_the_tiny_tapeout_font_is_ours_with_its_licence():
    fonts = ROOT / "ttsite/src/ttsite/static/ttsite/fonts"
    css = (ROOT / "ttsite/src/ttsite/static/ttsite/ttsite.css").read_text()
    for weight in (300, 400, 500, 700):
        assert (fonts / f"roboto-latin-{weight}-normal.woff2").read_bytes()[:4] == b"wOF2"
        assert f'font-weight: {weight};' in css and f'url("fonts/roboto-latin-{weight}-normal.woff2")' in css
    assert "SIL Open Font License, Version 1.1" in (fonts / "LICENSE").read_text()
