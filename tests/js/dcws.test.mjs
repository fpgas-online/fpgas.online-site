// Behaviour tests for pistat/static/dcws.js, run with `node --test`.
//
// dcws.js is a browser script, so it is loaded into a vm context with just
// enough of a browser around it: elements looked up by id, a WebSocket that
// follows the spec where it matters here (send() throws while CONNECTING and
// silently drops data once CLOSING/CLOSED), and timers that only fire when a
// test advances the clock.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const DCWS = process.env.DCWS_JS || join(here, "..", "..", "pistat", "src", "pistat", "static", "dcws.js");
const PI = 33;
const PI_NAME = `pi-sw2-p${PI}`;

class FakeWebSocket {
    static CONNECTING = 0;
    static OPEN = 1;
    static CLOSING = 2;
    static CLOSED = 3;

    constructor(page, url) {
        this.page = page;
        this.url = url;
        this.readyState = FakeWebSocket.CONNECTING;
        this.sent = [];
        this.dropped = [];
        page.sockets.push(this);
    }

    send(data) {
        if (this.readyState === FakeWebSocket.CONNECTING) {
            throw new Error("InvalidStateError: send() while CONNECTING");
        }
        (this.readyState === FakeWebSocket.OPEN ? this.sent : this.dropped).push(JSON.parse(data).message);
    }

    close() {
        if (this.readyState >= FakeWebSocket.CLOSING) return;
        this.readyState = FakeWebSocket.CLOSING;
        this.page.setTimeout(() => this.#closed(1000), 0);
    }

    // Server side of the connection.
    open() {
        this.readyState = FakeWebSocket.OPEN;
        this.onopen?.({});
    }

    serverClose(code = 1011) {
        this.#closed(code);
    }

    #closed(code) {
        if (this.readyState === FakeWebSocket.CLOSED) return;
        this.readyState = FakeWebSocket.CLOSED;
        this.onclose?.({ code });
    }
}

function loadPage() {
    const page = {
        sockets: [], timers: [], now: 0, nextTimer: 1, elements: new Map(), fetches: [], answers: {}, logged: [],
        asked: [], confirms: true, window: { location: { host: "example.test" } },
    };

    page.setTimeout = (fn, ms = 0) => {
        const id = page.nextTimer++;
        page.timers.push({ id, fn, at: page.now + ms });
        return id;
    };
    page.clearTimeout = (id) => {
        page.timers = page.timers.filter((t) => t.id !== id);
    };
    page.advance = (ms) => {
        const until = page.now + ms;
        for (;;) {
            const due = page.timers.filter((t) => t.at <= until).sort((a, b) => a.at - b.at || a.id - b.id)[0];
            if (!due) break;
            page.timers = page.timers.filter((t) => t !== due);
            page.now = due.at;
            due.fn();
        }
        page.now = until;
    };
    page.el = (id) => {
        if (!page.elements.has(id)) {
            page.elements.set(id, {
                id,
                value: "",
                placeholder: "",
                scrollTop: 0,
                scrollHeight: 0,
                player: { load() {} },
                contentWindow: { wssh: { connect() {} } },
            });
        }
        return page.elements.get(id);
    };
    page.click = (id) => page.el(id).onclick({ preventDefault() {} });
    page.log = () => page.el(`log${PI}`).value;
    page.live = () => page.sockets.filter((s) => s.readyState < FakeWebSocket.CLOSING);

    const WebSocket = class extends FakeWebSocket {
        constructor(url) {
            super(page, url);
        }
    };
    const context = vm.createContext({
        document: { getElementById: page.el },
        window: page.window,
        WebSocket,
        setTimeout: page.setTimeout,
        clearTimeout: page.clearTimeout,
        fetch: (url, init) => {
            page.fetches.push({ url, body: init?.body });
            const answer = page.answers[url] ?? { status: 200, json: { state: "on" } };
            return Promise.resolve({
                ok: answer.status === 200,
                status: answer.status,
                json: () => Promise.resolve(answer.json),
            });
        },
        console: { log: (value) => page.logged.push(value), error() {} },
        confirm: (question) => {
            page.asked.push(question);
            return page.confirms;
        },
        JSON,
        Math,
        Date,
    });
    vm.runInContext(readFileSync(DCWS, "utf8"), context, { filename: DCWS });
    context.PiStatus(PI, 2, PI_NAME);
    return page;
}

test("connects on load and asks for the PoE status", () => {
    const page = loadPage();
    assert.equal(page.sockets.length, 1);
    // the status log's group is the Pi's hostname: what the fleet bridge sends to
    assert.equal(page.sockets[0].url, `WSS://example.test/ws/pistat/${PI_NAME}/`);
    page.sockets[0].open();
    assert.match(page.log(), /^\d\d:\d\d:\d\d UTC: .*socket connected/m);
    assert.match(page.log(), new RegExp(`checking status: ${PI}`));
    assert.deepEqual(page.sockets[0].sent, [], "loading a page writes nothing into other people's logs");
});

test("reconnects by itself after the server drops the socket", () => {
    const page = loadPage();
    page.sockets[0].open();
    page.sockets[0].serverClose(1011);
    assert.match(page.log(), /socket closed/);
    page.advance(999);
    assert.equal(page.sockets.length, 1, "waits before reconnecting");
    page.advance(1);
    assert.equal(page.sockets.length, 2);
    page.sockets[1].open();
    assert.equal(page.live().length, 1);
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/status").length, 2, "status refreshed after reconnect");
});

// Waits, in ms, between each close and the reconnect it triggers, for
// `drops` drops in a row. `openFor` is how long each socket stays open before
// the server drops it (null: it never opens at all).
function retryDelays(page, drops, openFor) {
    const delays = [];
    for (let i = 0; i < drops; i++) {
        const socket = page.sockets.at(-1);
        if (openFor !== null) {
            socket.open();
            page.advance(openFor);
        }
        socket.serverClose();
        const before = page.sockets.length;
        let waited = 0;
        while (page.sockets.length === before) {
            page.advance(500);
            waited += 500;
            assert.ok(waited <= 60000, "never reconnected");
        }
        delays.push(waited);
    }
    return delays;
}

test("backs off 1 s doubling to 30 s while the server is unreachable", () => {
    const page = loadPage();
    assert.deepEqual(retryDelays(page, 7, null), [1000, 2000, 4000, 8000, 16000, 30000, 30000]);
});

test("a server that accepts and then drops each connection still gets the backoff, not a reconnect storm", () => {
    // Found in a real browser: resetting the backoff as soon as a socket
    // opened meant one reconnect (and one SNMP status query) per second.
    // redis-py 8 did exactly this, killing every socket 5 s after it opened.
    const page = loadPage();
    // 8 drops, not 6: a stale "stayed up" timer from a dropped socket would
    // reset the delay during the 30 s wait, which only shows on the drop after.
    assert.deepEqual(retryDelays(page, 8, 5000), [1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000]);
});

test("a connection dropped just short of 30 s up does not reset the backoff", () => {
    const page = loadPage();
    retryDelays(page, 5, null); // delay is now 30 s
    assert.deepEqual(retryDelays(page, 2, 29000), [30000, 30000]);
});

test("after a connection that stayed up, the next drop retries after 1 s again", () => {
    const page = loadPage();
    retryDelays(page, 5, null);
    assert.deepEqual(retryDelays(page, 1, 30000), [1000]);
});

test("the reconnect button leaves exactly one socket, even after the old one's close event", () => {
    const page = loadPage();
    page.sockets[0].open();
    page.click(`reconnect${PI}`);
    page.advance(60000);
    assert.equal(page.sockets.length, 2, "no extra reconnect from the replaced socket");
    assert.equal(page.live().length, 1);
    assert.equal(page.live()[0], page.sockets[1]);
});

test("the reconnect button cancels a pending automatic retry", () => {
    const page = loadPage();
    page.sockets[0].open();
    page.sockets[0].serverClose();
    page.click(`reconnect${PI}`);
    page.advance(60000);
    assert.equal(page.sockets.length, 2);
    assert.equal(page.live().length, 1);
});

test("reset reconnects at once and its log line goes out on the new socket", () => {
    const page = loadPage();
    page.sockets[0].open();
    page.sockets[0].serverClose();
    page.click(`reset${PI}`); // must not wait out the backoff, nor throw
    assert.equal(page.sockets.length, 2);
    page.sockets[1].open();
    assert.ok(page.sockets[1].sent.includes("pressed Reset"), JSON.stringify(page.sockets[1].sent));
    page.advance(60000);
    assert.equal(page.live().length, 1);
});

test("reset asks first, and a visitor who says no changes nothing for anybody", () => {
    const page = loadPage();
    page.sockets[0].open();
    page.confirms = false;
    page.click(`reset${PI}`);
    assert.match(page.asked[0], /Everyone using it will be interrupted.*uploads included, will be lost/);
    assert.equal(page.sockets.length, 1);
    assert.deepEqual(page.sockets[0].sent, []);
    assert.ok(!page.fetches.some((f) => f.url === "/snmp/toggle"));
});

test("a finished reset says in words what happens next, and the switch's answer goes to the console", async () => {
    const page = loadPage();
    page.sockets[0].open();
    const answer = { [PI]: ["off", "on"] };
    page.answers["/snmp/toggle"] = { status: 200, json: answer };
    page.click(`reset${PI}`);
    await new Promise((resolve) => setImmediate(resolve));
    assert.match(page.log(), /UTC: reset: the power was cut and restored\. The board is back in about two minutes/);
    assert.doesNotMatch(page.log(), /off then on/);
    assert.ok(page.logged.includes(answer));
    assert.match(page.el("reset-answer").textContent, /^The power was cut and restored\. The board is back in about two minutes/);
});

test("an empty box sends nothing to anybody", () => {
    const page = loadPage();
    page.sockets[0].open();
    page.el(`log-text${PI}`).placeholder = "say something to everyone on this page";
    for (const typed of ["", "  "]) {
        page.el(`log-text${PI}`).value = typed;
        page.click(`log-submit${PI}`);
    }
    assert.deepEqual(page.sockets[0].sent, []);
});

test("a ping's answer stands beside its button", async () => {
    for (const [answer, says] of [
        [{ status: 200, json: { stdouts: ["PING x", "64 bytes from x: icmp_seq=1"] } }, "Its Raspberry Pi answered."],
        [{ status: 200, json: { stdouts: ["PING x", "1 packets transmitted, 0 received"] } }, "Its Raspberry Pi did not answer."],
        [{ status: 404 }, "Not asked: the board is not offered just now."],
        [{ status: 500 }, "The site did not ask: HTTP 500."],
        [{ status: 200, json: null }, "The ping failed: the site gave no answer that can be read."],
    ]) {
        const page = loadPage();
        page.answers[`/pistat/ping/${PI_NAME}`] = answer;
        page.click("pi-ping");
        assert.equal(page.el("ping-answer").textContent, "Asking its Raspberry Pi…");
        await new Promise((resolve) => setImmediate(resolve));
        assert.equal(page.el("ping-answer").textContent, says);
    }
});

test("a message typed while disconnected is sent once the socket is back", () => {
    const page = loadPage();
    page.sockets[0].open();
    page.sockets[0].serverClose();
    page.el(`log-text${PI}`).value = "hello";
    page.click(`log-submit${PI}`);
    page.advance(1000);
    page.sockets[1].open();
    assert.ok(page.sockets[1].sent.includes("hello"), JSON.stringify(page.sockets[1].sent));
    assert.deepEqual(page.sockets[0].dropped, []);
});

test("the terminal and the camera come back when the Pi reports the boot stage, not when a visitor writes it", () => {
    const page = loadPage();
    page.sockets[0].open();
    const calls = [];
    page.el("wssh_if").contentWindow.wssh.connect = () => calls.push("terminal");
    page.el(`video-player${PI}`).player.load = () => calls.push("camera");
    const says = (data) => page.sockets[0].onmessage({ data: JSON.stringify(data) });
    says({ message: "visitor: piview: ssh-up" });
    says({ message: "piview: fpga-verifying", status: "fpga-verifying" });
    assert.deepEqual(calls, []);
    says({ message: "piview: ssh-up", status: "ssh-up" });
    says({ message: "piview: cam-streaming", status: "cam-streaming" });
    assert.deepEqual(calls, ["terminal", "camera"]);
    assert.match(page.log(), /UTC: visitor: piview: ssh-up/);
});

test("the buttons for only this page say what they did, and the video's starts the live view again", () => {
    const page = loadPage();
    const said = () => page.el("page-answer").textContent;
    const restarted = [];
    page.window.whepLive = { restart: (...what) => restarted.push(what) > 0 };
    page.click(`refresh-video-player${PI}`);
    assert.deepEqual(restarted, [[`video-player${PI}`, true]]);
    assert.match(said(), /^The video starts again: the picture is back in a few seconds/);
    page.sockets[0].open();
    page.sockets[0].onmessage({ data: JSON.stringify({ message: "x", status: "cam-streaming" }) });
    assert.deepEqual(restarted[1], [`video-player${PI}`, false], "the board is back: its live view may have given up");
    delete page.window.whepLive;
    page.el(`video-player${PI}`).player = undefined;
    page.click(`refresh-video-player${PI}`);
    assert.match(said(), /has not started yet/);
    page.click("wssh-connect");
    assert.equal(said(), "The terminal is connecting again.");
    page.el("wssh_if").contentWindow = {};
    page.click("wssh-connect");
    assert.match(said(), /^The terminal has not loaded/);
    page.click(`reconnect${PI}`);
    assert.equal(said(), "The status log is connecting again.");
});

test("ping asks for the Pi by its hostname", () => {
    const page = loadPage();
    page.click("pi-ping");
    assert.deepEqual(page.fetches.map((f) => f.url), [`/pistat/ping/${PI_NAME}`]);
});

test("a ping that is refused says so in the status log", async () => {
    const page = loadPage();
    page.answers[`/pistat/ping/${PI_NAME}`] = { status: 404 };
    page.click("pi-ping");
    await new Promise((resolve) => setImmediate(resolve));
    assert.match(page.log(), /ping: asking the Raspberry Pi\n.*ping failed \(404\): the board is not offered just now/);
});

// The PoE endpoints refuse with JSON {"error": ...}: 403 for a port that is
// not a board the site offers, 429 for a second power cycle too soon. The
// reason must reach the status box, or a refused Reset looks like a dead one.
for (const [status, error] of [
    [403, "switch 2 port 33 is not a board this site offers; nothing was sent to the switch"],
    [429, "switch 2 port 33 was power-cycled a moment ago; try again in 42 seconds. Nothing was sent to the switch"],
    [503, "PoE control is refused: the power-cycle rate limit store is not answering"],
]) {
    test(`a reset refused with ${status} prints the reason in the status box`, async () => {
        const page = loadPage();
        page.sockets[0].open();
        page.answers["/snmp/toggle"] = { status, json: { error } };
        page.click(`reset${PI}`);
        await new Promise((resolve) => setImmediate(resolve));
        const sent = page.fetches.find((f) => f.url === "/snmp/toggle");
        assert.deepEqual(JSON.parse(sent.body), { port: PI, switch: 2 });
        assert.ok(page.log().includes(`reset failed (${status}): ${error}`), page.log());
        assert.equal(page.el("reset-answer").textContent, `The reset did not work: ${error}`);
    });
}
