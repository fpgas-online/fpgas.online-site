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
        this.beats = [];  // the heartbeats sent on this socket while it was open (site issue 308)
        page.sockets.push(this);
    }

    send(data) {
        if (this.readyState === FakeWebSocket.CONNECTING) {
            throw new Error("InvalidStateError: send() while CONNECTING");
        }
        const sent = JSON.parse(data);
        if ("heartbeat" in sent) {
            (this.readyState === FakeWebSocket.OPEN ? this.beats : this.dropped).push(sent.heartbeat);
            return;
        }
        (this.readyState === FakeWebSocket.OPEN ? this.sent : this.dropped).push(sent.message);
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

// webssh's page (webssh 1.6.3 templates/index.html, static/js/main.js) as the board page reads it: "in" a terminal
// (an xterm in #terminal), "failed" its error in #status with its form shown again, "waiting" neither yet
function webDoc(state) {
    return {
        querySelector: (sel) => (sel === "#terminal .xterm" ? (state === "in" ? {} : null)
            : sel === ".form-container" ? { style: { display: state === "failed" ? "block" : "none" } } : null),
        getElementById: (id) => (id === "status"
            ? { textContent: state === "failed" ? "Websocket authentication failed." : "" } : null),
    };
}

function loadPage() {
    const page = {
        sockets: [], timers: [], now: 0, nextTimer: 1, elements: new Map(), fetches: [], answers: {}, logged: [],
        asked: [], confirms: true, random: 0.5, window: { location: { host: "example.test", pathname: `/fpgas/${PI_NAME}.html`, search: "" } },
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
                src: id === "wssh_if" ? "https://example.test/wssh/?hostname=10.0.0.1&title=" + PI_NAME : undefined,
                loads: 0,
                textContent: "",
                innerHTML: "",
            });
            if (id === "wssh_if") {
                // a frame (re)loads each time its src is set, the same value included; a test fires its load event
                // with the document webssh's page then shows (webDoc)
                const frame = page.elements.get(id);
                let src = frame.src;
                Object.defineProperty(frame, "src", { get: () => src, set: (v) => { src = v; frame.loads++; } });
                frame.listeners = [];
                frame.addEventListener = (type, fn) => { if (type === "load") frame.listeners.push(fn); };
                frame.contentDocument = webDoc("in");
                frame.fireLoad = (doc) => {
                    frame.contentDocument = doc;
                    for (const fn of frame.listeners) fn();
                };
            }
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
            page.fetches.push({ url, body: init?.body, cache: init?.cache });
            const answer = page.answers[url] ?? { status: 200, json: { state: "on" } };
            if (answer.reject) return Promise.reject(new TypeError("Failed to fetch"));
            return (answer.gate ?? Promise.resolve()).then(() => ({
                ok: answer.status === 200,
                status: answer.status,
                json: () => Promise.resolve(answer.json),
                text: () => Promise.resolve(answer.text),
            }));
        },
        // just enough of one: the page's own HTML as the server sends it, an element by id
        DOMParser: class {
            parseFromString(html) {
                return { getElementById: (id) => {
                    const m = html.match(new RegExp(`<p id="${id}">([\\s\\S]*?)</p>`));
                    return m ? { innerHTML: m[1] } : null;
                } };
            }
        },
        console: { log: (value) => page.logged.push(value), error() {} },
        confirm: (question) => {
            page.asked.push(question);
            return page.confirms;
        },
        JSON,
        Math: Object.assign(Object.create(Math), { random: () => page.random }),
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

// site issue 302: replacing an open socket on Reset left the board's group for a moment, and the gateway's
// "snmp: set power off" line, sent about half a second after the Reset, reached every page but the one that pressed it
test("reset keeps an open socket, so the gateway's lines after it reach this page too", () => {
    const page = loadPage();
    page.sockets[0].open();
    page.click(`reset${PI}`);
    assert.equal(page.sockets.length, 1, "no new socket");
    assert.equal(page.live()[0], page.sockets[0]);
    assert.deepEqual(page.sockets[0].sent, ["pressed Reset"]);
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 1, "the Reset is sent at once");
    // the gateway's line, as it comes after the toggle
    page.sockets[0].onmessage({ data: JSON.stringify({ message: "snmp: set power off at 20:09:16 UTC; on due at 20:09:26 UTC" }) });
    assert.match(page.log(), /UTC: snmp: set power off at 20:09:16 UTC; on due at 20:09:26 UTC$/m);
});

test("reset with a socket that is not open sends the Reset only once the new socket is open", () => {
    const page = loadPage();
    page.sockets[0].open();
    page.sockets[0].serverClose();
    page.click(`reset${PI}`);
    assert.equal(page.sockets.length, 2);
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 0, "not before the socket is open");
    page.advance(2999);
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 0);
    page.sockets[1].open();
    assert.ok(page.sockets[1].sent.includes("pressed Reset"), JSON.stringify(page.sockets[1].sent));
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 1, "sent as the socket opens");
    page.advance(10000);
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 1, "once, not again at the cap");
});

test("reset with a socket that never opens is sent anyway after 3 s, and only once", () => {
    const page = loadPage();
    page.click(`reset${PI}`);  // the first socket has not opened
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 0);
    page.advance(2999);
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 0);
    page.advance(1);
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 1, "sent at the cap");
    page.live()[0].open();
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 1, "and not again when it opens");
});

test("the reconnect button pressed while a Reset waits sends the Reset once, when the newest socket opens", () => {
    const page = loadPage();
    page.click(`reset${PI}`);  // the first socket has not opened, so the Reset makes a new one
    assert.equal(page.sockets.length, 2);
    page.click(`reconnect${PI}`);
    assert.equal(page.sockets.length, 3);
    page.sockets[1].open();  // a replaced socket opening does nothing
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 0);
    page.sockets[2].open();
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 1);
    page.advance(10000);
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 1);
});

test("a socket that closes before it opens: the Reset goes when the retry opens, once", () => {
    const page = loadPage();
    page.click(`reset${PI}`);  // the first socket has not opened, so the Reset makes a new one
    assert.equal(page.sockets.length, 2);
    page.sockets[1].serverClose();  // the Reset's own socket closes without ever opening
    assert.equal(page.sockets.length, 2, "the retry waits its second");
    page.advance(1000);  // the retry
    assert.equal(page.sockets.length, 3);
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 0);
    page.sockets[2].open();
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 1);
    assert.ok(page.sockets[2].sent.includes("pressed Reset"), JSON.stringify(page.sockets[2].sent));
    page.advance(10000);
    assert.equal(page.fetches.filter((f) => f.url === "/snmp/toggle").length, 1);
});

test("a Reset said no to sends nothing later either, when the socket opens or at the cap", () => {
    const page = loadPage();
    page.confirms = false;
    page.click(`reset${PI}`);
    page.advance(5000);
    page.live()[0].open();
    assert.ok(!page.fetches.some((f) => f.url === "/snmp/toggle"));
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
    assert.match(page.log(), /UTC: reset: the power was cut and restored\. The board starts again and is checked before it can be used, which takes one and a half to three minutes, by board/);
    assert.doesNotMatch(page.log(), /off then on/);
    assert.ok(page.logged.includes(answer));
    assert.match(page.el("reset-answer").textContent, /^The power was cut and restored\. The board starts again and is checked before it can be used, which takes one and a half to three minutes, by board\.$/);
});

// fpgas.online-poe's finisher: the answer comes once the power is off, and the gateway switches it on by itself
test("a reset whose power comes back by itself says the power is cut, not restored", async () => {
    const page = loadPage();
    page.sockets[0].open();
    page.answers["/snmp/toggle"] = { status: 200, json: { [PI]: ["off", "pending"] } };
    page.click(`reset${PI}`);
    await new Promise((resolve) => setImmediate(resolve));
    assert.match(page.log(), /UTC: reset: the power is cut, and comes back on by itself in a few seconds; this log says when\. The board then starts again and is checked before it can be used/);
    assert.doesNotMatch(page.log(), /restored/);
    assert.match(page.el("reset-answer").textContent, /^The power is cut, and comes back on by itself in a few seconds\. The board then starts again and is checked before it can be used, which takes one and a half to three minutes, by board\.$/);
});

for (const answer of [null, 7, ["off", "on"]]) {
    test(`a reset answered ${JSON.stringify(answer)}, not an object, says it is not known whether the power was cut, as it came`, async () => {
        const page = loadPage();
        page.sockets[0].open();
        page.answers["/snmp/toggle"] = { status: 200, json: answer };
        page.click(`reset${PI}`);
        await new Promise((resolve) => setImmediate(resolve));
        assert.equal(page.el("reset-answer").textContent, `Not known whether the power was cut: the switch's answer was ${JSON.stringify(answer)}. Press Reset again only if the board has not come back in three minutes.`);
        assert.match(page.log(), /UTC: reset: the switch's answer was .*, which says neither that the power was cut nor that it was restored\.$/m);
    });

    test(`a status check answered ${JSON.stringify(answer)} writes no Reset words and does not throw`, async () => {
        const page = loadPage();
        page.sockets[0].open();
        page.answers["/snmp/status"] = { status: 200, json: answer };
        page.click(`status${PI}`);
        await new Promise((resolve) => setImmediate(resolve));
        assert.doesNotMatch(page.log(), /Not known whether the power was cut|which says neither|undefined/);
    });
}

test("a refused reset whose body has no error says what came, not undefined", async () => {
    const page = loadPage();
    page.sockets[0].open();
    page.answers["/snmp/toggle"] = { status: 500, json: {} };
    page.click(`reset${PI}`);
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(page.el("reset-answer").textContent, "The reset did not work: {}");
});

test("a refused reset whose body is not an object says what came, not undefined", async () => {
    const page = loadPage();
    page.sockets[0].open();
    page.answers["/snmp/toggle"] = { status: 500, json: null };
    page.click(`reset${PI}`);
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(page.el("reset-answer").textContent, "The reset did not work: null");
    assert.match(page.log(), /UTC: reset failed \(500\): null$/m);
});

for (const answer of [{}, { 99: ["off", "on"] }, { other: 1 }]) {
    test(`a reset answered ${JSON.stringify(answer)}, with no entry for this board's port, says it is not known whether the power was cut`, async () => {
        const page = loadPage();
        page.sockets[0].open();
        page.answers["/snmp/toggle"] = { status: 200, json: answer };
        page.click(`reset${PI}`);
        await new Promise((resolve) => setImmediate(resolve));
        assert.match(page.el("reset-answer").textContent, /^Not known whether the power was cut: the switch's answer was /);
        assert.match(page.log(), /UTC: reset: the switch's answer was .*, which says neither that the power was cut nor that it was restored\.$/m);
        assert.equal(page.el("boot-check").textContent, "", "the state line does not say restarting");
    });
}

test("a status check whose answer has neither a state nor this port's entry writes no Reset words", async () => {
    const page = loadPage();
    page.sockets[0].open();
    page.answers["/snmp/status"] = { status: 200, json: {} };
    page.click(`status${PI}`);
    await new Promise((resolve) => setImmediate(resolve));
    assert.doesNotMatch(page.log(), /Not known whether the power was cut|which says neither/);
});

for (const answer of [["on", "pending"], [null, "pending"], ["off", null], ["off", "off"], ["on", "on"], ["off"], ["off", "pending", "x"], ["off", "on", "x"], "off"]) {
    test(`a reset answered ${JSON.stringify(answer)} says neither a cut nor a restore`, async () => {
        const page = loadPage();
        page.sockets[0].open();
        page.answers["/snmp/toggle"] = { status: 200, json: { [PI]: answer } };
        page.click(`reset${PI}`);
        await new Promise((resolve) => setImmediate(resolve));
        assert.doesNotMatch(page.log(), /reset: the power (is|was) cut|cut and restored/);
        assert.match(page.log(), /UTC: reset: the switch's answer was .*, which says neither that the power was cut nor that it was restored\.$/m);
        assert.match(page.el("reset-answer").textContent, /^Not known whether the power was cut: /);
        assert.equal(page.el("boot-check").textContent, "", "the state line does not say restarting");
    });
}

for (const [reason, said] of [
    ["held", /^Not done: this board's power was switched a moment ago, by a Reset or from the management pages\. .*press Reset again only if the board has not come back in three minutes\.$/],
    ["locked", /^Not done: this board's power is being switched at this moment\. .*press Reset again only if the board has not come back in three minutes\.$/],
]) {
    test(`a reset refused as ${reason} says that the power was or is being switched, and the log keeps the reason`, async () => {
        const page = loadPage();
        page.sockets[0].open();
        const error = "switch 2 port 33 was switched a moment ago";
        page.answers["/snmp/toggle"] = { status: 429, json: { error, reason } };
        page.click(`reset${PI}`);
        await new Promise((resolve) => setImmediate(resolve));
        assert.ok(page.log().includes(`reset failed (429): ${error}`), page.log());
        assert.match(page.el("reset-answer").textContent, said);
    });
}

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
    const frame = page.el("wssh_if");
    frame.contentWindow.wssh.connect = () => calls.push("terminal");
    // the player is given its source again, video.js's set-source path, which starts a live stream at its live edge;
    // load() is not that path and left the old playhead (site issue 333)
    const player = page.el(`video-player${PI}`).player;
    const sources = [{ src: "https://site.example/live/" + PI_NAME + ".m3u8", type: "application/x-mpegURL" }];
    player.currentSources = () => sources;
    player.src = (given) => calls.push(given === sources ? "camera" : "camera, other sources");
    player.load = () => calls.push("camera by load()");
    const says = (data) => page.sockets[0].onmessage({ data: JSON.stringify(data) });
    says({ message: "visitor: piview: ssh-up" });
    says({ message: "piview: fpga-verifying", status: "fpga-verifying" });
    assert.deepEqual(calls, []);
    assert.equal(frame.loads, 0);
    says({ message: "piview: ssh-up", status: "ssh-up" });
    says({ message: "piview: cam-streaming", status: "cam-streaming" });
    assert.deepEqual(calls, ["terminal", "camera"]);
    assert.equal(frame.loads, 0, "a board this page did not see restart: its live terminal is left alone");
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
    page.elements.set("wssh_if", null);  // the page has no terminal
    page.click("wssh-connect");
    assert.match(said(), /^The terminal has not loaded/);
    page.click(`reconnect${PI}`);
    assert.equal(said(), "The status log is connecting again.");
});

test("a power line tells the camera's live view that the power was cut, at the switch's time", () => {
    const page = pageWithLine();
    const cuts = [];
    page.window.whepLive = { restart: () => true, cut: (...what) => cuts.push(what) };
    line(page, "snmp: set power off at 20:09:16 UTC; on due at 20:09:26 UTC",
        { event: "off", at: at(20, 9, 16), due: at(20, 9, 26) });
    assert.deepEqual(cuts, [[`video-player${PI}`, "20:09:16"]]);
    line(page, "snmp: set power on at 20:09:26 UTC, by the Reset", { event: "on", at: at(20, 9, 26), by: "reset" });
    assert.equal(cuts.length, 1, "an on is not a cut");
    delete page.window.whepLive;
    line(page, "snmp: set power off at 20:19:16 UTC", { event: "off", at: at(20, 19, 16) });  // a page with no live view
});

test("a live view that had a picture brings the camera back itself: the second player is left to it", () => {
    const page = loadPage();
    page.sockets[0].open();
    const calls = [];
    const player = page.el(`video-player${PI}`).player;
    player.currentSources = () => [];
    player.src = () => calls.push("src");
    player.load = () => calls.push("load");
    page.window.whepLive = { restart: () => true };
    page.sockets[0].onmessage({ data: JSON.stringify({ message: "piview: cam-streaming", status: "cam-streaming" }) });
    assert.deepEqual(calls, []);
    delete page.window.whepLive;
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

// site issue 282 point 1. webssh 1.6.3's wssh.connect() does nothing unless its socket has closed (static/js/main.js:
// 756, "This client is already connnected."), and a power cut closes nothing: the gateway's ssh connection to the old
// boot waits on TCP. So the page loads the terminal's frame again, which closes the old socket and logs in anew from
// the frame's own address (main.js:850-853).
test("when ssh is back after a restart, the open terminal logs in again, though its old session never closed", () => {
    const page = loadPage();
    page.sockets[0].open();
    const frame = page.el("wssh_if");
    const before = frame.src;
    let connects = 0;
    frame.contentWindow.wssh.connect = () => { connects++; };  // webssh while CONNECTED: a no-op
    page.sockets[0].onmessage({ data: JSON.stringify({ message: "piview: network-online", status: "network-online" }) });
    page.sockets[0].onmessage({ data: JSON.stringify({ message: "piview: ssh-up", status: "ssh-up" }) });
    page.advance(5000);  // after a random part of 5 s (site issue 284)
    assert.equal(frame.loads, 1, "the frame is loaded again");
    assert.equal(frame.src, before, "from the same address: the same host, user and title");
    assert.equal(connects, 0, "not left to wssh.connect(), which ignores a terminal it thinks is connected");
});

test("the reconnect button loads the terminal again even when its old session never closed", () => {
    const page = loadPage();
    page.click("wssh-connect");
    assert.equal(page.el("wssh_if").loads, 1);
    assert.equal(page.el("page-answer").textContent, "The terminal is connecting again.");
});

// site issue 282 point 2: the line under the title follows the board, from the power cut to the new check's result,
// without a reload.
const SERVER_LINE = 'Passed its <a href="/docs/check">boot check</a> just now, and has been running since.';
const OLD_LINE = 'Passed its <a href="/docs/check">boot check</a> 1 h ago, and has been running since.';
const PAGE = `/fpgas/${PI_NAME}.html`;
const settle = () => new Promise((resolve) => setImmediate(resolve));

function pageWithLine() {
    const page = loadPage();
    page.sockets[0].open();
    page.el("boot-check").innerHTML = OLD_LINE;
    page.el("boot-check").textContent = "";
    page.says = (status, message = `piview: ${status}`) =>
        page.sockets[0].onmessage({ data: JSON.stringify({ message, status }) });
    page.line = () => page.el("boot-check").textContent;
    page.answers[PAGE] = { status: 200, text: `<html><body><p id="boot-check">${SERVER_LINE}</p></body></html>` };
    return page;
}

test("after a Reset the state line says the board is restarting, follows its boot, and then shows the new result",
    async () => {
    const page = pageWithLine();
    page.answers["/snmp/toggle"] = { status: 200, json: { [PI]: ["off", "on"] } };
    page.click(`reset${PI}`);
    assert.equal(page.sockets.length, 1, "the open socket is kept (site issue 302)");
    await settle();
    assert.match(page.line(), /^Restarting: its power was cut at \d\d:\d\d:\d\d UTC\. This line says when it is ready/);
    page.says("port", "switch: link up");
    page.says("offline (connection-lost)");
    page.says("ssh-up");
    assert.match(page.line(), /^Restarting: its power was cut at \d\d:\d\d:\d\d UTC; last step: ssh-up, heard at \d\d:\d\d:\d\d UTC\./);
    page.says("fpga-verifying");
    assert.match(page.line(), /last step: fpga-verifying, heard at/);
    assert.ok(!page.fetches.some((f) => f.url === PAGE), "the server's line is not asked for before the result");
    page.says("fpga-verified");
    await settle();
    const asked = page.fetches.filter((f) => f.url === PAGE);
    assert.equal(asked.length, 1);
    assert.equal(asked[0].cache, "no-store");
    assert.equal(page.el("boot-check").innerHTML, SERVER_LINE, "the line is the server's again, as a reload shows it");
});

test("a restart this page did not ask for (a root wave, the watchdog) also turns the line to restarting", () => {
    const page = pageWithLine();
    page.says("offline (connection-lost)");
    assert.equal(page.line(), "", "not at once: it may be the broker's restart");
    page.advance(60000);
    assert.match(page.line(), /^Offline: its Raspberry Pi stopped answering; noticed at \d\d:\d\d:\d\d UTC\./);
    page.says("network-online");
    assert.match(page.line(), /^Restarting: its Raspberry Pi was first heard from again at \d\d:\d\d:\d\d UTC\./);
    const fresh = pageWithLine();
    fresh.says("pi-identified");
    assert.match(fresh.line(), /^Restarting: its Raspberry Pi was first heard from again at/);
});

for (const [heard, said] of [
    ["2026-12-24T01:02:03.456789+00:00", /^Offline: its Raspberry Pi was last heard from at 01:02:03 UTC\./],
    ["2026-12-24T11:32:03+10:30", /^Offline: its Raspberry Pi was last heard from at 01:02:03 UTC\./],
    ["not a time", /^Offline: its Raspberry Pi stopped answering; noticed at \d\d:\d\d:\d\d UTC\./],
    [12345, /^Offline: its Raspberry Pi stopped answering; noticed at \d\d:\d\d:\d\d UTC\./],
]) {
    test(`an offline that carries when the Pi was last heard from (${JSON.stringify(heard)}) says that time, in UTC`, () => {
        const page = pageWithLine();
        page.sockets[0].onmessage({ data: JSON.stringify({
            message: "piview: offline (connection-lost); last heard from at 01:02:03 UTC",
            status: "offline (connection-lost)", heard }) });
        assert.equal(page.line(), "", "not at once: it may be the broker's restart");
        page.advance(60000);
        assert.match(page.line(), said);
    });
}

test("an offline soon after the Pi came back says its own time, not the one before's", () => {
    const page = pageWithLine();
    const offline = (heard) => page.sockets[0].onmessage({ data: JSON.stringify({
        message: "piview: offline (connection-lost)", status: "offline (connection-lost)", heard }) });
    offline("2026-12-24T01:02:03+00:00");
    page.advance(60000);
    assert.match(page.line(), /^Offline: its Raspberry Pi was last heard from at 01:02:03 UTC\./);
    page.says("online");
    offline("2026-12-24T01:05:09+00:00");
    assert.match(page.line(), /^Offline: its Raspberry Pi was last heard from at 01:05:09 UTC; last step: offline/);
    offline(undefined);
    assert.match(page.line(), /^Offline: its Raspberry Pi was last heard from at 01:05:09 UTC; /, "without a time the line stands");
});

test("lines of a running board leave the state line as it is", () => {
    const page = pageWithLine();
    for (const [status, message] of [["lease", "dhcp: renew 10.0.0.1"], ["port", "switch: link up"], ["online", "piview: online"],
        ["cam-streaming", "piview: cam-streaming"], ["ssh-up", "piview: ssh-up"], [undefined, "visitor: piview: network-online"]]) {
        page.says(status, message);
    }
    assert.equal(page.line(), "");
    assert.equal(page.el("boot-check").innerHTML, OLD_LINE);
    page.advance(3600000);
    assert.ok(!page.fetches.some((f) => f.url === PAGE));
});

test("when the Pi is back online without a restart, the line is the server's again a minute later", async () => {
    // a deploy restarts the broker: every Pi goes offline and online again without a restart
    const page = pageWithLine();
    page.says("offline (connection-lost)");
    page.advance(60000);
    assert.match(page.line(), /^Offline: /);
    page.says("online");
    assert.match(page.line(), /last step: online, heard at/);
    page.advance(59999);
    assert.ok(!page.fetches.some((f) => f.url === PAGE));
    page.advance(1);
    await settle();
    assert.equal(page.el("boot-check").innerHTML, SERVER_LINE);
});

test("a result the page cannot show says to load the page again", async () => {
    for (const [answer, says] of [
        // away.py answers a board that is not offered with its own page, as a 404
        [{ status: 404, text: "<html><body><p>Restarting: back in about two minutes</p></body></html>" },
            /^The board is not offered just now \(\d\d:\d\d:\d\d UTC\): load this page again to see why\.$/],
        [{ status: 200, text: "<html><body><p>something else</p></body></html>" },
            /^Could not read the board's state \(\d\d:\d\d:\d\d UTC\): load this page again\.$/],
        [{ status: 503, text: "busy" }, /^Could not read the board's state \(\d\d:\d\d:\d\d UTC\): load this page again\.$/],
        [{ reject: true }, /^Could not read the board's state \(\d\d:\d\d:\d\d UTC\): load this page again\.$/],
    ]) {
        const page = pageWithLine();
        page.answers[PAGE] = answer;
        page.says("fpga-verifying");
        page.says("fpga-verified");
        await settle();
        await settle();
        for (let i = 0; i < 24; i++) {  // asked again for two minutes first (site issue 286)
            page.advance(5000);
            await settle();
            await settle();
        }
        assert.match(page.line(), says);
    }
});

// site issue 286: right after the check reports, the site may not offer the board for up to a minute
test("a 'not offered' answer right after the check reports is asked again, and the line says what the page knows",
    async () => {
    const page = pageWithLine();
    page.answers[PAGE] = { status: 404, text: "<html><body><p>not offered</p></body></html>" };
    page.says("fpga-verifying");
    page.says("fpga-verified");
    await settle();
    await settle();
    assert.match(page.line(), /^Its boot check finished at \d\d:\d\d:\d\d UTC; this line shows the board's state within two minutes\.$/);
    assert.doesNotMatch(page.line(), /passed|not offered/);
    page.advance(5000);
    await settle();
    await settle();
    assert.equal(page.fetches.filter((f) => f.url === PAGE).length, 2, "asked again after 5 s");
    page.answers[PAGE] = { status: 200, text: `<html><body><p id="boot-check">${SERVER_LINE}</p></body></html>` };
    page.advance(5000);
    await settle();
    await settle();
    assert.equal(page.el("boot-check").innerHTML, SERVER_LINE, "the site's own line when it comes");
    page.advance(600000);
    await settle();
    assert.equal(page.fetches.filter((f) => f.url === PAGE).length, 3, "and no more asking");
});

test("after two minutes of 'not offered' the line says what the site says", async () => {
    const page = pageWithLine();
    page.answers[PAGE] = { status: 404, text: "<html><body><p>not offered</p></body></html>" };
    page.says("fpga-verified");
    await settle();
    await settle();
    for (let i = 0; i < 23; i++) {
        page.advance(5000);
        await settle();
        await settle();
    }
    assert.match(page.line(), /^Its boot check finished at/, "still asking at 115 s");
    page.advance(5000);
    await settle();
    await settle();
    assert.match(page.line(), /^The board is not offered just now \(\d\d:\d\d:\d\d UTC\): load this page again to see why\.$/);
    assert.equal(page.fetches.filter((f) => f.url === PAGE).length, 25);
    page.advance(600000);
    await settle();
    assert.equal(page.fetches.filter((f) => f.url === PAGE).length, 25);
});

test("a 'not offered' answer that is not right after a report is said at once", async () => {
    const page = pageWithLine();
    page.answers[PAGE] = { status: 404, text: "<html><body><p>not offered</p></body></html>" };
    page.says("offline (connection-lost)");
    page.advance(60000);
    page.says("online");
    page.advance(60000);  // the line settles back to the server's
    await settle();
    await settle();
    assert.match(page.line(), /^The board is not offered just now/);
});

test("a restart while it asks again stops the asking", async () => {
    const page = pageWithLine();
    page.answers[PAGE] = { status: 404, text: "<html><body><p>not offered</p></body></html>" };
    page.says("fpga-verified");
    await settle();
    await settle();
    page.sockets[0].onmessage({ data: JSON.stringify({ message: "dhcp: released 10.0.0.1 m (power-cycle)",
        status: "lease", cause: "power-cycle" }) });
    assert.match(page.line(), /^Restarting: its power was cut/);
    page.advance(60000);  // twelve re-asks' worth, and less than the line's own settling (5 min)
    await settle();
    assert.equal(page.fetches.filter((f) => f.url === PAGE).length, 1);
    assert.match(page.line(), /^Restarting: /);
});

test("a page without a terminal still follows the board when ssh is back", () => {
    const page = pageWithLine();
    page.elements.set("wssh_if", null);
    page.says("network-online");
    page.says("ssh-up");
    assert.match(page.line(), /last step: ssh-up, heard at/);
});

test("ssh-up from a restart of sshd on a running board leaves the visitors' terminals as they are", () => {
    const page = pageWithLine();
    let connects = 0;
    page.el("wssh_if").contentWindow.wssh.connect = () => { connects++; };
    page.says("ssh-up");
    assert.equal(page.el("wssh_if").loads, 0);
    assert.equal(connects, 1, "wssh.connect(): logs in a frame whose login failed, a no-op for a live one");
    assert.equal(page.line(), "");
});

test("the Pi offline and online again within a minute (the broker's restart) changes nothing", () => {
    const page = pageWithLine();
    page.says("offline (connection-lost)");
    page.advance(5000);
    page.says("online");
    page.advance(3600000);
    assert.equal(page.line(), "");
    assert.equal(page.el("boot-check").innerHTML, OLD_LINE);
    assert.ok(!page.fetches.some((f) => f.url === PAGE));
});

test("the server's answer is dropped when a new restart began while it was on its way", async () => {
    const page = pageWithLine();
    let release;
    page.answers[PAGE].gate = new Promise((resolve) => { release = resolve; });
    page.says("network-online");
    page.says("fpga-verified");
    page.says("offline (connection-lost)");
    page.says("pi-identified");  // the board restarts again before the answer comes
    release();
    await settle();
    await settle();
    assert.match(page.line(), /^Restarting: its Raspberry Pi was first heard from again at/);
    assert.equal(page.el("boot-check").innerHTML, OLD_LINE, "the old answer did not write the line");
});

test("of two answers on their way, the older one is dropped even when it comes last", async () => {
    const page = pageWithLine();
    let release;
    page.answers[PAGE] = { status: 200, text: '<p id="boot-check">older</p>',
        gate: new Promise((resolve) => { release = resolve; }) };
    page.says("fpga-verified");
    page.answers[PAGE] = { status: 200, text: '<p id="boot-check">newer</p>' };
    page.says("fpga-verified");
    await settle();
    release();
    await settle();
    await settle();
    assert.equal(page.el("boot-check").innerHTML, "newer");
});

test("a page that only saw the board go offline (another visitor's Reset) logs its terminal in again", () => {
    for (const between of [[], ["online"], ["online", "port"]]) {
        const page = pageWithLine();
        page.says("offline (connection-lost)");
        page.advance(20000);
        for (const status of between) page.says(status);  // the Pi's agent may be back before sshd
        page.says("ssh-up");
        page.advance(5000);
        assert.equal(page.el("wssh_if").loads, 1, JSON.stringify(between));
        page.says("ssh-up");  // once for one restart
        page.advance(5000);
        assert.equal(page.el("wssh_if").loads, 1);
    }
});

test("an ssh-up long after the board was last seen going down leaves the terminal alone", () => {
    const page = pageWithLine();
    page.says("offline (connection-lost)");
    page.says("online");  // the broker's restart
    page.advance(600000);
    page.says("ssh-up");  // sshd restarted on the running board
    assert.equal(page.el("wssh_if").loads, 0);
});

test("after the broker's restart, an sshd restart two minutes on leaves the terminal alone", () => {
    const page = pageWithLine();
    page.says("offline (connection-lost)");
    page.advance(3000);
    page.says("online");
    page.advance(120000);
    page.says("ssh-up");
    assert.equal(page.el("wssh_if").loads, 0);
});

test("a boot slower than ten minutes still logs the terminal in again: each step renews the window", () => {
    const page = pageWithLine();
    page.says("network-online");
    for (let i = 0; i < 4; i++) {
        page.advance(240000);
        page.says("fpga-test-started");
    }
    page.says("ssh-up");
    page.advance(5000);
    assert.equal(page.el("wssh_if").loads, 1);
});

// site issue 284: pages from one address whose terminals log in at the same moment race in webssh's per-address table
// (webssh/handler.py:499-557), and all but one show the form and "Websocket authentication failed."
function restartedPage(random) {
    const page = pageWithLine();
    page.random = random;
    page.says("network-online");
    page.says("ssh-up");
    return page;
}

test("after a restart each page loads its terminal after its own random part of 5 s, not all at once", () => {
    for (const [random, at] of [[0, 0], [0.2, 1000], [0.999, 4995]]) {
        const page = restartedPage(random);
        const frame = page.el("wssh_if");
        if (at > 0) {
            page.advance(at - 1);
            assert.equal(frame.loads, 0, `not before ${at} ms`);
        }
        page.advance(1);
        assert.equal(frame.loads, 1, `at ${at} ms`);
    }
});

test("a terminal that logs in is left alone", () => {
    const page = restartedPage(0);
    const frame = page.el("wssh_if");
    page.advance(0);
    frame.fireLoad(webDoc("waiting"));
    page.advance(2000);
    frame.contentDocument = webDoc("in");
    page.advance(60000);
    assert.equal(frame.loads, 1);
    assert.doesNotMatch(page.log(), /terminal: /);
    assert.equal(page.el("page-answer").textContent ?? "", "");
});

test("a terminal that shows webssh's error is loaded again twice, then the visitor is told what to press", () => {
    const page = restartedPage(0.5);  // the spread: 2.5 s
    const frame = page.el("wssh_if");
    page.advance(2500);
    assert.equal(frame.loads, 1);
    frame.fireLoad(webDoc("failed"));
    assert.match(page.log(), /terminal: it did not log in again; trying again \(1 of 2\)/);
    page.advance(4000 + 2500 - 1);
    assert.equal(frame.loads, 1, "after 4 s and a random part of 5 s");
    page.advance(1);
    assert.equal(frame.loads, 2);
    frame.fireLoad(webDoc("failed"));
    page.advance(6500);
    assert.equal(frame.loads, 3);
    assert.match(page.log(), /trying again \(2 of 2\)/);
    frame.fireLoad(webDoc("failed"));
    page.advance(600000);
    assert.equal(frame.loads, 3, "no more than two retries");
    assert.match(page.log(), /UTC: terminal: it did not log in again\n/);
    assert.equal(page.el("page-answer").textContent, 'The terminal did not log in again: press "Reconnect the terminal".');
});

test("a retry that logs in stops there", () => {
    const page = restartedPage(0);
    const frame = page.el("wssh_if");
    page.advance(0);
    frame.fireLoad(webDoc("failed"));
    page.advance(4000);
    assert.equal(frame.loads, 2);
    frame.fireLoad(webDoc("in"));
    page.advance(600000);
    assert.equal(frame.loads, 2);
    assert.equal(page.el("page-answer").textContent ?? "", "");
});

test("a login still waiting after 30 s, or a frame that cannot be read, is not loaded again", () => {
    const page = restartedPage(0);
    const frame = page.el("wssh_if");
    page.advance(0);
    frame.fireLoad(webDoc("waiting"));
    page.advance(600000);
    assert.equal(frame.loads, 1);
    const other = restartedPage(0);
    const f2 = other.el("wssh_if");
    other.advance(0);
    Object.defineProperty(f2, "contentDocument", { get() { throw new Error("SecurityError"); }, configurable: true });
    f2.listeners.forEach((fn) => fn());
    other.advance(600000);
    assert.equal(f2.loads, 1);
});

test("the reconnect button loads the terminal at once, with the same retries", () => {
    const page = loadPage();
    const frame = page.el("wssh_if");
    page.click("wssh-connect");
    assert.equal(frame.loads, 1, "no random wait for a button");
    frame.fireLoad(webDoc("failed"));
    page.advance(4000 + 2500);
    assert.equal(frame.loads, 2);
    page.click("wssh-connect");  // pressed again: a fresh count of retries
    assert.equal(frame.loads, 3);
    for (let i = 0; i < 2; i++) {
        frame.fireLoad(webDoc("failed"));
        page.advance(6500);
    }
    assert.equal(frame.loads, 5);
});

test("the gateway's power-cycle lease record says Restarting on a page that did not press Reset", () => {
    const page = pageWithLine();
    page.sockets[0].onmessage({ data: JSON.stringify({ message: "dhcp: released 10.0.0.1 m (power-cycle)",
        status: "lease", cause: "power-cycle" }) });
    assert.match(page.line(), /^Restarting: its power was cut at \d\d:\d\d:\d\d UTC\./);
    page.says("ssh-up");
    page.advance(5000);
    assert.equal(page.el("wssh_if").loads, 1, "and the terminal comes back");
});

test("other lease records, and a visitor's line that looks like one, leave the line as it is", () => {
    const page = pageWithLine();
    for (const data of [
        { message: "dhcp: released 10.0.0.1 m (link-down)", status: "lease", cause: "link-down" },
        { message: "dhcp: add 10.0.0.1 m", status: "lease" },
        { message: "visitor: dhcp: released 10.0.0.1 m (power-cycle)" },
        { message: "visitor: x", cause: "power-cycle" },
    ]) {
        page.sockets[0].onmessage({ data: JSON.stringify(data) });
    }
    assert.equal(page.line(), "");
    assert.equal(page.el("boot-check").innerHTML, OLD_LINE);
});

test("two presses before the frame loads are watched once: two retries, one hint", () => {
    const page = loadPage();
    const frame = page.el("wssh_if");
    page.click("wssh-connect");
    page.click("wssh-connect");
    assert.equal(frame.listeners.length, 1, "one listener for the frame's loads");
    assert.equal(frame.loads, 2);
    frame.fireLoad(webDoc("failed"));  // the browser fires one load for the last navigation
    page.advance(6500);
    assert.equal(frame.loads, 3);
    frame.fireLoad(webDoc("failed"));
    page.advance(6500);
    assert.equal(frame.loads, 4);
    frame.fireLoad(webDoc("failed"));
    page.advance(600000);
    assert.equal(frame.loads, 4, "two retries after the last press, no more");
    assert.equal(page.log().match(/trying again \(1 of 2\)/g).length, 1);
    assert.equal(page.log().match(/terminal: it did not log in again\n/g).length, 1);
});

test("a load the page did not start is not watched", () => {
    const page = loadPage();
    const frame = page.el("wssh_if");
    page.click("wssh-connect");
    frame.fireLoad(webDoc("in"));
    page.advance(2000);
    frame.fireLoad(webDoc("failed"));  // e.g. webssh's own page navigating the frame later
    page.advance(600000);
    assert.equal(frame.loads, 1);
    assert.doesNotMatch(page.log(), /terminal: /);
});

test("a terminal shown for a moment before webssh's error is not taken as logged in", () => {
    const page = restartedPage(0);
    const frame = page.el("wssh_if");
    page.advance(0);
    frame.fireLoad(webDoc("in"));  // sock.onopen made the terminal; onclose is about to remove it
    frame.contentDocument = webDoc("failed");
    page.advance(1000);
    assert.match(page.log(), /trying again \(1 of 2\)/);
    page.advance(6500);
    assert.equal(frame.loads, 2);
});

test("a fetch error or an unreadable answer while it asks again is asked again too", async () => {
    const page = pageWithLine();
    page.answers[PAGE] = { status: 404, text: "<html><body><p>not offered</p></body></html>" };
    page.says("fpga-verified");
    await settle();
    await settle();
    for (const answer of [{ reject: true }, { status: 503, text: "busy" },
        { status: 200, text: "<html><body><p>something else</p></body></html>" }]) {
        page.answers[PAGE] = answer;
        page.advance(5000);
        await settle();
        await settle();
        assert.match(page.line(), /^Its boot check finished at/, JSON.stringify(answer));
    }
    page.answers[PAGE] = { status: 200, text: `<html><body><p id="boot-check">${SERVER_LINE}</p></body></html>` };
    page.advance(5000);
    await settle();
    await settle();
    assert.equal(page.el("boot-check").innerHTML, SERVER_LINE);
});

// site issue 308: a socket that dies without closing is noticed by the page's heartbeat, which the site answers
const HEARTBEAT = 25000;
const ANSWER = 10000;
const NO_ANSWER = /UTC: status log: no answer from the site since \d\d:\d\d:\d\d UTC; connecting again in 1 s\. Lines sent in between may be missing\.$/m;

function answer(socket, n) {
    socket.onmessage({ data: JSON.stringify({ heartbeat: n }) });
}

test("a socket that answers each heartbeat is kept, and its answers are not lines of the log", () => {
    const page = loadPage();
    page.sockets[0].open();
    const before = page.log();
    for (let i = 1; i <= 12; i++) {  // five minutes
        page.advance(HEARTBEAT);
        assert.equal(page.sockets[0].beats.length, i, "one heartbeat each 25 s");
        page.advance(ANSWER - 1);
        answer(page.sockets[0], page.sockets[0].beats.at(-1));
    }
    assert.equal(page.sockets.length, 1);
    assert.equal(page.live()[0], page.sockets[0]);
    assert.equal(page.log(), before, "nothing written: neither the heartbeats nor their answers");
    assert.deepEqual(page.sockets[0].sent, [], "and nothing goes to other people's logs");
});

test("a socket that stops answering is replaced within 35 s, and the page says lines may be missing", () => {
    const page = loadPage();
    page.sockets[0].open();
    page.advance(HEARTBEAT);
    assert.equal(page.sockets[0].beats.length, 1);
    page.advance(ANSWER - 1);
    assert.doesNotMatch(page.log(), NO_ANSWER);
    page.advance(1);  // 35 s after the socket was last heard from
    assert.match(page.log(), NO_ANSWER);
    assert.equal(page.log().match(new RegExp(NO_ANSWER.source, "gm")).length, 1, "said once");
    assert.ok(page.sockets[0].readyState >= 2, "the dead socket is closed");
    page.advance(999);
    assert.equal(page.sockets.length, 1, "it connects again after the backoff");
    page.advance(1);
    assert.equal(page.sockets.length, 2);
    page.sockets[1].open();
    assert.match(page.log(), /socket connected[\s\S]*no answer from the site[\s\S]*socket connected/);
    page.advance(HEARTBEAT);
    assert.equal(page.sockets[1].beats.length, 1, "the new socket has its heartbeat too");
    page.advance(60000);
    assert.equal(page.live().length, 1, "one socket, not one per missed answer");
});

test("an answer with another number, or from a replaced socket, does not keep a dead socket", () => {
    const page = loadPage();
    page.sockets[0].open();
    page.advance(HEARTBEAT);
    answer(page.sockets[0], page.sockets[0].beats[0] + 1);  // not this heartbeat's
    page.advance(ANSWER);
    assert.match(page.log(), NO_ANSWER);
    answer(page.sockets[0], page.sockets[0].beats[0]);  // too late, from the socket given up
    page.advance(1000);
    assert.equal(page.sockets.length, 2);
    assert.equal(page.log().match(new RegExp(NO_ANSWER.source, "gm")).length, 1);
});

test("a socket that closes is connected again once: the heartbeat adds no second reconnect", () => {
    const page = loadPage();
    page.sockets[0].open();
    page.advance(HEARTBEAT);  // a heartbeat waits for its answer
    page.sockets[0].serverClose();
    page.advance(ANSWER + 60000);
    assert.doesNotMatch(page.log(), /no answer from the site/);
    assert.equal(page.sockets.length, 2, "the backoff's one new socket");
});

test("a socket that closes while its heartbeat waits, with a backoff longer than the wait, is connected again once", () => {
    const page = loadPage();
    for (let i = 0; i < 4; i++) {  // four sockets that never open: the backoff grows to 16 s
        page.live()[0].serverClose();
        page.advance(2 ** i * 1000);
    }
    const socket = page.live()[0];
    socket.open();
    page.advance(HEARTBEAT);  // its heartbeat waits for an answer
    const sockets = page.sockets.length;
    socket.serverClose();  // reconnecting in 16 s, after the answer's 10 s
    assert.match(page.log(), /socket closed, reconnecting in 16 s\.$/m);
    page.advance(ANSWER + 1000);
    assert.doesNotMatch(page.log(), /no answer from the site/, "a closed socket's heartbeat is not taken as a dead one");
    page.advance(10000);
    assert.equal(page.sockets.length, sockets + 1, "the backoff's one new socket");
});

test("the reconnect button stops the old socket's heartbeat", () => {
    const page = loadPage();
    page.sockets[0].open();
    page.advance(HEARTBEAT);
    page.click(`reconnect${PI}`);
    page.sockets[1].open();
    page.advance(ANSWER);
    assert.doesNotMatch(page.log(), /no answer from the site/, "the old socket's unanswered heartbeat is forgotten");
    assert.equal(page.live().length, 1);
});

// site issues 304 and 305: fpgas.online-poe's power cycle lines carry what happened to the power, as data
const at = (h, m, s) => Date.UTC(2026, 11, 23, h, m, s) / 1000 + 0.25;

function line(page, message, power, extra = {}) {
    page.sockets[0].onmessage({ data: JSON.stringify({ message, power, ...extra }) });
}

test("every open page says when the power was cut, by the switch's answer, and that it comes back by itself", () => {
    const page = pageWithLine();  // a page that did not press Reset
    line(page, "snmp: set power off at 20:09:16 UTC; on due at 20:09:26 UTC",
        { event: "off", at: at(20, 9, 16), due: at(20, 9, 26) });
    assert.equal(page.line(), "Restarting: its power was cut at 20:09:16 UTC, and comes back on by itself at "
        + "20:09:26 UTC. This line says when it is ready again.");
    assert.match(page.log(), /UTC: snmp: set power off at 20:09:16 UTC; on due at 20:09:26 UTC$/m);
    // the lease record comes about a second later: it does not move the cut (site issue 304)
    page.sockets[0].onmessage({ data: JSON.stringify({ message: "dhcp: released", status: "lease", cause: "power-cycle" }) });
    assert.match(page.line(), /^Restarting: its power was cut at 20:09:16 UTC, and comes back/);
    line(page, "snmp: set power on at 20:09:26 UTC, by the Reset", { event: "on", at: at(20, 9, 26), by: "reset" });
    assert.equal(page.line(), "Restarting: its power was cut at 20:09:16 UTC and switched on again at 20:09:26 UTC. "
        + "This line says when it is ready again.");
    page.says("online");
    page.says("network-online");
    assert.match(page.line(), /^Restarting: its power was cut at 20:09:16 UTC and switched on again at 20:09:26 UTC; last step: network-online, heard at/);
});

test("on the pressing page the cut's time is the switch's, whichever of the answer and the line comes first", async () => {
    for (const lineFirst of [true, false]) {
        const page = pageWithLine();
        page.answers["/snmp/toggle"] = { status: 200, json: { [PI]: ["off", "pending"] } };
        const off = () => line(page, "snmp: set power off at 20:09:16 UTC; on due at 20:09:26 UTC",
            { event: "off", at: at(20, 9, 16), due: at(20, 9, 26) });
        if (lineFirst) off();
        page.click(`reset${PI}`);
        await settle();
        if (!lineFirst) off();
        assert.match(page.line(), /^Restarting: its power was cut at 20:09:16 UTC, and comes back on by itself at 20:09:26 UTC\./,
            `line first: ${lineFirst}`);
    }
});

test("where the on comes in the same request (no due time), the line says the cut and then the on", () => {
    const page = pageWithLine();
    line(page, "snmp: set power off", { event: "off", at: at(20, 9, 16) });
    assert.equal(page.line(), "Restarting: its power was cut at 20:09:16 UTC. This line says when it is ready again.");
    line(page, "snmp: set power on, by the Reset", { event: "on", at: at(20, 9, 17), by: "reset" });
    assert.match(page.line(), /^Restarting: its power was cut at 20:09:16 UTC and switched on again at 20:09:17 UTC\./);
});

test("an on the switch did not confirm is said, and nothing says the power is on", () => {
    const page = pageWithLine();
    line(page, "snmp: set power off at 20:09:16 UTC; on due at 20:09:26 UTC",
        { event: "off", at: at(20, 9, 16), due: at(20, 9, 26) });
    line(page, "snmp: the switch did not confirm switching the power back on at 20:09:31 UTC; the switch poller tries again",
        { event: "on-failed", at: at(20, 9, 31) });
    assert.match(page.line(), /^Restarting: its power was cut at 20:09:16 UTC; the switch did not confirm switching it back on at 20:09:31 UTC, and the site tries again\./);
    assert.doesNotMatch(page.line(), /switched on again|comes back on/);
    line(page, "snmp: set power on at 20:09:46 UTC, by the switch poller: the power cycle's own on did not come",
        { event: "on", at: at(20, 9, 46), by: "poller" });
    assert.match(page.line(), /^Restarting: its power was cut at 20:09:16 UTC and switched on again at 20:09:46 UTC\./);
});

test("an on this page did not see the cut of leaves the line alone, and so do times that are not times", () => {
    const page = pageWithLine();
    line(page, "snmp: set power on at 20:09:26 UTC, by the Reset", { event: "on", at: at(20, 9, 26), by: "reset" });
    assert.equal(page.line(), "", "the server's line stays: this page did not see the cut");
    for (const bad of ["20:09:16", null, -1, NaN, undefined]) {
        line(page, "snmp: set power off", { event: "off", at: bad });
        assert.equal(page.line(), "", JSON.stringify(bad));
    }
    // a line without the data (an older gateway) still turns the line by the lease record, as before
    page.sockets[0].onmessage({ data: JSON.stringify({ message: "dhcp: released", status: "lease", cause: "power-cycle" }) });
    assert.match(page.line(), /^Restarting: its power was cut at \d\d:\d\d:\d\d UTC\. This line says/);
    line(page, "snmp: set power on, by the Reset", { event: "on", at: at(20, 9, 26), by: "reset" });
    assert.doesNotMatch(page.line(), /switched on again/, "an on is not joined to a cut the gateway did not time");
});

test("an on after the line went back to the server's is not said, whatever came between", async () => {
    const page = pageWithLine();
    line(page, "snmp: set power off at 20:09:16 UTC; on due at 20:09:26 UTC",
        { event: "off", at: at(20, 9, 16), due: at(20, 9, 26) });
    page.says("offline (connection-lost)");  // steps of the restart do not replace the cut's line
    page.sockets[0].onmessage({ data: JSON.stringify({ message: "dhcp: released", status: "lease", cause: "power-cycle" }) });
    assert.match(page.line(), /^Restarting: its power was cut at 20:09:16 UTC, and comes back on by itself/);
    page.says("fpga-verified");  // the check reported: the line is the server's again, and the cut is forgotten
    await settle();
    assert.equal(page.el("boot-check").innerHTML, SERVER_LINE);
    const text = page.line();
    line(page, "snmp: set power on at 20:09:26 UTC, by the Reset", { event: "on", at: at(20, 9, 26), by: "reset" });
    assert.equal(page.el("boot-check").innerHTML, SERVER_LINE, "the server's line stands");
    assert.equal(page.line(), text);
});

test("a second answer to a heartbeat already answered does not restart the wait", () => {
    const page = loadPage();
    page.sockets[0].open();
    page.advance(HEARTBEAT);
    const n = page.sockets[0].beats[0];
    answer(page.sockets[0], n);  // the next heartbeat is due 25 s from now
    page.advance(HEARTBEAT - 5000);
    answer(page.sockets[0], n);  // a repeat of that answer, 20 s later
    page.advance(5000);
    assert.equal(page.sockets[0].beats.length, 2, "the next heartbeat still goes 25 s after the first answer");
});
