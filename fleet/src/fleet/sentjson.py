"""JSON text that a Pi or the gateway sent.

JSON can name half of a surrogate pair ("\\ud800" alone), which is no character: Python reads it, and no page that
shows it can be written as UTF-8 (issue #236). Anything on a site's network can send one, so it is replaced where the
text is read, by the mark for a character that cannot be shown."""

import json
import re

LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def loads(text):
    """json.loads(text), with U+FFFD for each lone surrogate in a key or a value; ValueError for what is not JSON."""
    return whole(json.loads(text))


def whole(value):
    """What json.loads() gave, with U+FFFD for each lone surrogate in a key or a value."""
    again = json.dumps(value, ensure_ascii=False)
    return json.loads(LONE_SURROGATE.sub("�", again)) if LONE_SURROGATE.search(again) else value
