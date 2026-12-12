"""Tiny HTTP client for the Pi-side fpgas-tt daemon (port 8765). Never raises into views, except `Unsupported`
from `library_state` when the daemon is too old for the VGA library."""

import json
import logging
import time
from urllib.parse import quote

import requests

log = logging.getLogger(__name__)

DAEMON_PORT = 8765

# Every daemon call goes through this session: no .netrc and no proxy environment, so a proxy set for the gateway's
# outbound traffic never carries a call to a Pi. `Connection: close` on every call: no connection is kept for reuse,
# so a call never meets a socket the Pi dropped (a reboot, a daemon restart) while it sat in the pool.
SESSION = requests.Session()
SESSION.trust_env = False
SESSION.headers["Connection"] = "close"


def _no_answer(exc, level=logging.WARNING):
    """Why a call got no answer, in words for the page. `requests`' own text holds the Pi's internal address and
    Python names: it goes to the log."""
    log.log(level, "the daemon of a Tiny Tapeout board did not answer: %s", exc)
    if isinstance(exc, requests.Timeout):
        return "no answer in time"
    if isinstance(exc, requests.ConnectionError):
        return "the connection failed"
    return "the call failed"


HEALTH_TIMEOUT = 3.0  # for the connect, and again for the answer


def health(board, timeout=HEALTH_TIMEOUT):
    if board.ip is None:
        return {"reachable": False, "error": "no Pi reports this board"}
    url = f"http://{board.ip}:{DAEMON_PORT}/health"
    try:
        resp = SESSION.get(url, timeout=timeout)
    except requests.RequestException as exc:
        return {"reachable": False, "error": _no_answer(exc, logging.DEBUG)}  # polled by every open page: not a line each time
    if resp.status_code != 200:
        return {"reachable": False, "error": f"HTTP {resp.status_code} from the board's service"}
    try:
        data = resp.json()
    except ValueError as exc:
        log.debug("%s did not answer in JSON: %s", url, exc)
        return {"reachable": False, "error": "the board's service gave an answer that is not JSON"}
    if not isinstance(data, dict):
        return {"reachable": False, "error": "unexpected JSON shape"}
    data["reachable"] = True
    return data


DAEMON_API_TIMEOUT = 30.0
DAEMON_UPLOAD_TIMEOUT = 45.0  # nginx's default proxy_read_timeout is 60 s
DAEMON_CONNECT_TIMEOUT = 3.05  # fast-fail on a dead connect; four times the TCP SYN retransmit interval
MAX_BITSTREAM_BYTES = 256 * 1024
# The clock a design may ask for, an upload or one of the library (fpgas.online-tt issue 30: its daemon takes up to
# 200 MHz until it has this limit too). The board's SDK (3.1.0, clock_project_PWM) makes
# no more than half of its 250 MHz limit for the RP2350: above that it logs an error, and the load "works" at 100 Hz.
CLOCK_HZ_MIN, CLOCK_HZ_MAX = 1, 125_000_000


def _base(board):
    return f"http://{board.ip}:{DAEMON_PORT}"


def _pass_through(call):
    """Run a requests call; return (status, json) with transport/shape failures folded into 502s."""
    try:
        resp = call()
    except requests.RequestException as exc:
        return 502, {"error": "Pi unreachable", "detail": _no_answer(exc)}
    try:
        body = resp.json()
    except ValueError:
        return 502, {"error": "bad response from daemon", "detail": (getattr(resp, "text", "") or "")[:200]}
    if not isinstance(body, dict):
        return 502, {"error": "bad response from daemon", "detail": "not a JSON object"}
    return resp.status_code, body


def designs(board):
    return _pass_through(
        lambda: SESSION.get(f"{_base(board)}/designs", timeout=(DAEMON_CONNECT_TIMEOUT, DAEMON_API_TIMEOUT))
    )


def enable(board, name, body: bytes, *, deadline: float | None = None):
    """POST /designs/<name>/enable, forwarding body verbatim.

    An empty body is sent as ``{}`` -- the daemon requires JSON. With a `deadline` (a `now()` value), the read
    timeout is cut to the time left, and nothing is sent once it has passed.
    """
    timeout = _timeout(DAEMON_API_TIMEOUT, deadline)
    if timeout is None:
        return _out_of_time()
    return _pass_through(
        lambda: SESSION.post(
            f"{_base(board)}/designs/{quote(name, safe='')}/enable",
            data=body or b"{}",
            headers={"Content-Type": "application/json"},
            timeout=timeout,
        )
    )


def upload(board, name, fileobj, filename):
    return _pass_through(
        lambda: SESSION.post(
            f"{_base(board)}/bitstream",
            data={"name": name},
            files={"file": (filename, fileobj, "application/octet-stream")},
            timeout=(DAEMON_CONNECT_TIMEOUT, DAEMON_UPLOAD_TIMEOUT),
        )
    )


# --- the VGA library (fpgas.online-tt GET /library, POST /library/{id})

now = time.monotonic  # the clock deadlines are read against; tests replace it


class Unsupported(Exception):
    """The daemon has no VGA library routes: its aiohttp answers GET /library with a plain-text 404."""


def _out_of_time():
    """A fresh answer each time: a caller may add keys to the body."""
    return 504, {"error": "the load ran out of time; try again", "detail": ""}


def _timeout(own: float, deadline: float | None):
    """(connect, read) for a call bound by `deadline`: read is min(own, time left). None once the time is up."""
    if deadline is None:
        return (DAEMON_CONNECT_TIMEOUT, own)
    left = deadline - now()
    if left <= 0:
        return None
    return (DAEMON_CONNECT_TIMEOUT, min(own, left))


def library_state(board, *, deadline: float):
    """GET /library: (status, body). Raises Unsupported when the daemon is too old to have the route."""
    timeout = _timeout(DAEMON_API_TIMEOUT, deadline)
    if timeout is None:
        return _out_of_time()
    try:
        resp = SESSION.get(f"{_base(board)}/library", timeout=timeout)
    except requests.RequestException as exc:
        return 502, {"error": "Pi unreachable", "detail": _no_answer(exc)}
    if resp.status_code == 404:
        try:
            resp.json()
        except ValueError:
            raise Unsupported(f"{_base(board)}/library answered a 404 that is not JSON") from None
    return _pass_through(lambda: resp)


def library_push(board, name, data: bytes, sha256: str, *, deadline: float):
    """POST /library/<name>: multipart `meta` ({"id", "bin_sha256", "bin_bytes"}) and `file` (the bytes)."""
    timeout = _timeout(DAEMON_UPLOAD_TIMEOUT, deadline)
    if timeout is None:
        return _out_of_time()
    meta = json.dumps({"id": name, "bin_sha256": sha256, "bin_bytes": len(data)}, allow_nan=False)
    return _pass_through(
        lambda: SESSION.post(
            f"{_base(board)}/library/{quote(name, safe='')}",
            files={
                "meta": (None, meta.encode(), "application/json"),
                "file": (f"{name}.bin", data, "application/octet-stream"),
            },
            timeout=timeout,
        )
    )
