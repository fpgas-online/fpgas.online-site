"""No page loads a script, a style sheet or a font from a host we do not run (site issue 262).

video.js was loaded synchronously from vjs.zencdn.net and the Tiny Tapeout pages' Roboto from fonts.googleapis.com, so
a slow CDN held our pages up while our own servers were fine. Both are served from the site's static files now. This
reads every template and style sheet the site ships and fails on any load from another host: a <script src>, a <link
href> that is not an ordinary link, an <iframe src>, an image's or a media element's src, srcset or poster, an <object
data>, an @import or a url(), quoted or not; and an address a data attribute gives one of our scripts to load. It
reads our own scripts too, for an outside address written into an import(), a fetch(), a WebSocket or the like, or set
as an element's src, in a script file or a template's inline <script> (site issue 265). A link a visitor follows (<a href>) is not a load. A URL on the site's own name
({{ domain_name }}) is ours. What a script builds while it runs (an address it reads from a reply) is not seen here."""

import base64
import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VIDEOJS = ROOT / "pibfpgas/src/pibfpgas/static/videojs/8.4.0"
# A URL with a host: http://x, https://x or //x, then the host. A host ends at a quote, a space, ")" or ">".
HOSTED = r"(?:https?:)?//(?P<host>[^/\"'\s)>]+)"
EQ = r"\s*=\s*"  # an attribute's "=", with or without spaces (the review of site PR 373)
Q = r"[\"']?"  # an attribute's value, quoted or not (site issue 265)
# The URL a srcset names, among the candidates "url width, url width": any of them.
IN_SRCSET = r"[\"']?(?:[^\"'>]*?[\s,])?"
LOADS = [
    re.compile(r"<script\b[^>]*\bsrc" + EQ + Q + HOSTED, re.I),
    re.compile(r"<iframe\b[^>]*\bsrc" + EQ + Q + HOSTED, re.I),
    re.compile(r"<(?:img|source|video|audio|embed|track|input)\b[^>]*\bsrc" + EQ + Q + HOSTED, re.I),
    re.compile(r"<(?:img|source)\b[^>]*\bsrcset" + EQ + IN_SRCSET + HOSTED, re.I),
    re.compile(r"<video\b[^>]*\bposter" + EQ + Q + HOSTED, re.I),
    re.compile(r"<object\b[^>]*\bdata" + EQ + Q + HOSTED, re.I),
    re.compile(r"<link\b(?![^>]*\brel\s*=\s*[\"']?(?:canonical|alternate)\b)[^>]*\bhref" + EQ + Q + HOSTED, re.I),
    re.compile(r"@import\s+(?:url\()?[\"']?" + HOSTED, re.I),
    re.compile(r"url\(\s*[\"']?" + HOSTED, re.I),
    # an address the page gives one of our scripts, which fetches, imports or frames it (board.js, whep-live.js ...)
    re.compile(r"\bdata-[\w-]*(?:js|src|url|base)" + EQ + Q + HOSTED, re.I),
]
# Our scripts: an outside address written where it loads something. An address the script is given (a data
# attribute, a variable) is checked where the page writes it. The vendored video.js is pinned by its hash
# instead; videojs-contrib-media-sources.js, vendored and loaded by no page, is read like ours.
JS_HOSTED = r"(?:https?:|wss?:)?//(?P<host>[^/\"'`\s)>]+)"
JS_Q = r"[\"'`]"
SCRIPT_LOADS = [
    re.compile(r"\b(?:import|fetch|WebSocket|EventSource|Worker|SharedWorker|sendBeacon)\s*\(\s*" + JS_Q + JS_HOSTED, re.I),
    re.compile(r"\.(?:src|srcset|poster|data)\s*=\s*" + JS_Q + JS_HOSTED, re.I),
    re.compile(r"\bsetAttribute\(\s*" + JS_Q + r"(?:src|srcset|poster|data|href)" + JS_Q + r"\s*,\s*" + JS_Q + JS_HOSTED, re.I),
]

def shipped():
    """Every template and style sheet of every app, and the CSS a template carries inline."""
    files = [p for p in ROOT.glob("*/src/*/templates/**/*.html")] + [p for p in ROOT.glob("*/src/*/static/**/*.css")]
    assert len(files) > 20, files  # the globs must find the apps' files, else this test checks nothing
    return files


def scripts():
    """Every script file of every app but the vendored video.js. A template's inline scripts: inline_scripts()."""
    files = [p for p in ROOT.glob("*/src/*/static/**/*.js") if VIDEOJS not in p.parents]
    assert len(files) > 10, files  # the glob must find the apps' scripts, else this test checks nothing
    return files


def inline_scripts(html):
    """The text of every <script> block a template carries in itself (not one it names with src)."""
    return re.findall(r"<script\b(?![^>]*\bsrc\s*=)[^>]*>(.*?)</script>", html, re.I | re.S)


def script_loads(text):
    return [m.group(0) for pattern in SCRIPT_LOADS for m in pattern.finditer(text)
            if not m.group("host").startswith(("{{", "${"))]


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
                 '@import url("https://fonts.googleapis.com/css");', 'src: url(https://example.com/f.woff2);',
                 # site issue 265: unquoted attributes, and the attributes and elements the first patterns missed
                 '<script src=https://x.example/a.js></script>', "<link rel=stylesheet href=//x.example/a.css>",
                 '<iframe src=https://x.example/></iframe>', '<img src=//x.example/a.png>',
                 '<img srcset="/a.png 1x, https://x.example/a2.png 2x">', '<source srcset=https://x.example/a.webp>',
                 '<video poster="https://x.example/p.jpg">', '<object data="https://x.example/a.svg"></object>',
                 '<embed src="//x.example/a.swf">', '<track src="https://x.example/c.vtt">',
                 '<input type="image" src="https://x.example/b.png">',
                 # the addresses our scripts load from, given them by the page
                 '<div data-commander-js="https://x.example/c.js">', '<div data-whep-url=//x.example/whep>',
                 '<div data-api-base="https://x.example/api">', '<div data-src="https://x.example/shell">',
                 # spaces around "=" (the review of site PR 373)
                 '<img src = "https://x.example/a.png">', '<script src ="https://x.example/a.js"></script>',
                 '<link rel="stylesheet" href= "//x.example/a.css">', '<img srcset = "https://x.example/a.png 2x">'):
        assert outside_loads(line), line
    for line in ('<a href="https://github.com/fpgas-online">GitHub</a>', '<script src="/static/js/a.js"></script>',
                 '<iframe src="https://{{ domain_name }}/wssh/"></iframe>', 'src: url("fonts/r.woff2");',
                 'url(data:application/font-woff;charset=utf-8;base64,AAAA)',
                 '<img srcset="/a.png 1x, /a2.png 2x">', '<video poster="{{ STATIC_URL }}p.jpg">',
                 '<link rel=canonical href=https://fpgas.online/>', '<div data-whep-url="{{pi.whep_url}}">',
                 '<div data-commander-js="{% static \'x.js\' %}">', '<a href=https://github.com/fpgas-online>x</a>'):
        assert not outside_loads(line), line


def test_the_check_sees_each_load_our_javascript_makes():
    """An outside address written into our own JavaScript, where it loads something (site issue 265)."""
    for line in ('import("https://x.example/c.js")', "fetch('https://x.example/api', {})", 'fetch(`//x.example/a`)',
                 'new WebSocket("wss://x.example/ws")', 'new EventSource("https://x.example/e")',
                 'new Worker("https://x.example/w.js")', 'navigator.sendBeacon("https://x.example/b", d)',
                 's.src = "https://x.example/a.js"', "img.src='//x.example/a.png'",
                 'el.setAttribute("src", "https://x.example/a.js")', 'el.src="HTTPS://x.example/a.js"'):
        assert script_loads(line), line
    for line in ('import(d.commanderJs)', "fetch('/snmp/toggle', {})", 'fetch(api + "/designs")',
                 'new WebSocket(url)', 'frame.src = shellPanel.dataset.src', 'img.src = poster',
                 'location.href = "https://github.com/fpgas-online"', 'fetch(`/pistat/ping/${host}`)'):
        assert not script_loads(line), line


def test_no_script_of_ours_loads_from_another_host():
    found = {str(p.relative_to(ROOT)): loads for p in scripts() if (loads := script_loads(p.read_text()))}
    assert found == {}


def test_no_inline_script_in_a_template_loads_from_another_host():
    """The <script> blocks a template carries are our scripts too (the review of site PR 373)."""
    found = {str(p.relative_to(ROOT)): loads for p in shipped() if p.suffix == ".html"
             if (loads := [x for block in inline_scripts(p.read_text()) for x in script_loads(block)])}
    assert found == {}


def test_the_check_reads_a_templates_inline_scripts():
    page = '<p>x</p><script>\n  fetch("https://x.example/y")\n</script><script src="/static/a.js"></script>'
    assert [x for block in inline_scripts(page) for x in script_loads(block)]
    assert not [x for block in inline_scripts('<script>fetch("/y")</script>') for x in script_loads(block)]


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
