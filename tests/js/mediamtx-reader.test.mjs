// Behaviour tests for pibfpgas/static/js/mediamtx-reader.js, run with `node --test`.
//
// The reader is vendored from mediamtx, with local changes named in its header. These tests hold the local changes
// by behaviour, so they fail if the file is replaced by a pristine upstream copy (site issue 343).
//
// The reader is loaded into a vm context with a fake browser: fetch() answers as mediamtx's WHEP endpoint does and
// records each request; RTCPeerConnection never connects unless a test says so; the clock and the timers only move
// when a test advances them.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const SCRIPT = process.env.MEDIAMTX_READER
    || join(here, "..", "..", "pibfpgas", "src", "pibfpgas", "static", "js", "mediamtx-reader.js");
const URL_ = "https://site.example/cam/pi-sw2-p41/whep";
const T0 = Date.UTC(2026, 11, 25, 7, 30, 0);

const OFFER = [
    "v=0", "o=- 1 0 IN IP4 0.0.0.0", "s=-", "t=0 0",
    "m=video 9 UDP/TLS/RTP/SAVPF 96", "a=ice-ufrag:uf", "a=ice-pwd:pw", "a=rtpmap:96 VP8/90000",
    "m=audio 9 UDP/TLS/RTP/SAVPF 111", "a=rtpmap:111 opus/48000/2", "a=fmtp:111 minptime=10", "",
].join("\r\n");
const ANSWER = "v=0\r\no=- 2 0 IN IP4 0.0.0.0\r\ns=-\r\nt=0 0\r\n";

const flush = async () => {
    for (let i = 0; i < 20; i++) await new Promise((resolve) => setImmediate(resolve));
};

function browser({ post = () => 201 } = {}) {
    const b = { now: T0, timers: [], seq: 0, requests: [], pcs: [], errors: [], sessions: 0 };
    b.setTimeout = (fn, ms) => {
        const id = ++b.seq;
        b.timers.push({ id, at: b.now + ms, fn });
        return id;
    };
    b.clearTimeout = (id) => { b.timers = b.timers.filter((t) => t.id !== id); };
    b.advance = async (ms) => {
        const end = b.now + ms;
        await flush();
        for (;;) {
            b.timers.sort((x, y) => x.at - y.at || x.id - y.id);
            const next = b.timers[0];
            if (!next || next.at > end) break;
            b.timers.shift();
            b.now = next.at;
            next.fn();
            await flush();
        }
        b.now = end;
    };
    b.fetch = (url, opts = {}) => {
        const method = opts.method || "GET";
        b.requests.push({ method, url: String(url), at: b.now - T0 });
        const headers = (h) => ({ get: (name) => h[name.toLowerCase()] ?? null });
        if (method === "POST") {
            const status = post(b);
            if (status !== 201) {
                return Promise.resolve({ status, headers: headers({}), json: () => Promise.resolve({ error: "x" }) });
            }
            const n = ++b.sessions;
            return Promise.resolve({
                status, headers: headers({ location: `/cam/pi-sw2-p41/whep/session-${n}` }),
                text: () => Promise.resolve(ANSWER),
            });
        }
        if (method === "PATCH") return Promise.resolve({ status: 204, headers: headers({}) });
        return Promise.resolve({ status: 200, headers: headers({}) });
    };
    class RTCPeerConnection {
        constructor(conf) {
            this.conf = conf;
            this.connectionState = "new";
            this.closed = false;
            this.remote = false;
            b.pcs.push(this);
        }
        addTransceiver() {}
        createDataChannel() {}
        createOffer() { return Promise.resolve({ type: "offer", sdp: OFFER }); }
        setLocalDescription() { return Promise.resolve(); }
        setRemoteDescription() {
            this.remote = true;
            if (!b.holdRemote || !this.onconnectionstatechange) return Promise.resolve();  // not the codec probes
            b.holdRemote = false;
            return new Promise((resolve) => { b.releaseRemote = resolve; });
        }
        close() { this.closed = true; }
    }
    b.connect = () => {
        // the attempt that is waiting for its connection (the codec probes never get an onconnectionstatechange)
        const pc = b.pcs.filter((p) => p.onconnectionstatechange && !p.closed).pop();
        assert.ok(pc, "an attempt is waiting for its connection");
        pc.connectionState = "connected";
        pc.onconnectionstatechange();
    };
    class FakeDate extends Date {
        static now() { return b.now; }
    }
    const window = { setTimeout: b.setTimeout, clearTimeout: b.clearTimeout };
    const context = vm.createContext({
        window, fetch: b.fetch, RTCPeerConnection, RTCSessionDescription: class { constructor(d) { Object.assign(this, d); } },
        setTimeout: b.setTimeout, clearTimeout: b.clearTimeout, Date: FakeDate, btoa: (s) => s, console, URL,
    });
    vm.runInContext(readFileSync(SCRIPT, "utf8"), context, { filename: SCRIPT });
    b.open = () => {
        b.reader = new window.MediaMTXWebRTCReader({ url: URL_, onError: (err) => b.errors.push([b.now - T0, err]) });
        return b.reader;
    };
    b.posts = () => b.requests.filter((r) => r.method === "POST").map((r) => r.at);
    b.deletes = () => b.requests.filter((r) => r.method === "DELETE");
    return b;
}

test("an answered attempt that never connects is ended 10 s after the answer, and its session is deleted", async () => {
    const b = browser();
    b.open();
    await b.advance(0);
    assert.deepEqual(b.posts(), [0], "one attempt, answered at once");
    await b.advance(9999);
    assert.deepEqual(b.deletes(), [], "nothing at 9.999 s");
    assert.deepEqual(b.errors, []);
    await b.advance(1);
    assert.deepEqual(b.deletes().map((r) => [r.at, r.url]), [[10000, "https://site.example/cam/pi-sw2-p41/whep/session-1"]]);
    assert.equal(b.errors.length, 1);
    assert.match(b.errors[0][1], /^not connected within 10 s/);
    assert.ok(b.pcs.filter((p) => p.remote).every((p) => p.closed), "the attempt's connection is closed");
});

test("an attempt that connects is never ended by the timeout", async () => {
    const b = browser();
    b.open();
    await b.advance(800);
    b.connect();
    await b.advance(3600 * 1000);
    assert.deepEqual(b.deletes(), []);
    assert.deepEqual(b.errors, []);
    assert.deepEqual(b.posts(), [0]);
});

test("close() stops the timeout: no error and no new attempt after it", async () => {
    const b = browser();
    b.open();
    await b.advance(5000);
    b.reader.close();
    assert.deepEqual(b.timers, [], "no timer left pending: the timeout is cleared, not only ignored");
    await b.advance(600 * 1000);
    assert.deepEqual(b.errors, []);
    assert.deepEqual(b.posts(), [0]);
});

// Attempt starts with every attempt timing out: 10 s each, then the pause.
function gaps(posts) {
    return posts.slice(1).map((at, i) => (at - posts[i]) / 1000);
}

test("timeouts back off: 2, 4, 8, 16 then 30 s pauses, so a restore is found within 40 s for the first 10 minutes", async () => {
    const b = browser();
    b.open();
    await b.advance(10 * 60 * 1000);
    const g = gaps(b.posts());
    assert.deepEqual(g.slice(0, 5), [12, 14, 18, 26, 40]);
    assert.ok(g.every((s) => s <= 40), `every gap within 40 s for the first 10 min: ${g}`);
    // every ended attempt's session is deleted; the newest attempt may still be waiting
    const ended = b.deletes().length;
    assert.ok([b.posts().length - 1, b.posts().length].includes(ended), `${ended} of ${b.posts().length}`);
});

test("after 10 minutes of timeouts the pause keeps doubling to 5 minutes: about 12 attempts an hour per tab", async () => {
    const b = browser();
    b.open();
    await b.advance(6 * 3600 * 1000);
    const posts = b.posts();
    const late = gaps(posts.filter((at) => at >= 10 * 60 * 1000));
    assert.deepEqual(late.slice(0, 4), [70, 130, 250, 310]);
    assert.ok(late.slice(3).every((s) => s === 310), `then one attempt every 310 s: ${late}`);
    const lastHour = posts.filter((at) => at >= 5 * 3600 * 1000).length;
    assert.ok(lastHour <= 12, `attempts in the sixth hour: ${lastHour}`);
    const requests = b.requests.filter((r) => r.at >= 5 * 3600 * 1000 && r.url.startsWith("https://site.example"));
    assert.ok(requests.length <= 36, `requests to mediamtx in the sixth hour: ${requests.length}`);
});

test("a connection resets the back-off: the next timeout after it pauses 2 s again", async () => {
    const b = browser();
    b.open();
    await b.advance(10 * 60 * 1000);  // a long run of timeouts
    const before = b.posts().length;
    for (let s = 0; s < 40 && b.posts().length === before; s++) await b.advance(1000);
    assert.ok(b.posts().length > before, "the next attempt starts within 40 s");
    b.connect();
    // the connection then fails, as a lost path does: the reader retries 2 s later, as upstream does
    const pc = b.pcs.filter((p) => p.onconnectionstatechange && !p.closed).pop();
    pc.connectionState = "failed";
    pc.onconnectionstatechange();
    const failedAt = b.now - T0;
    await b.advance(2000 + 10000 + 2000 + 1);
    const after = b.posts().filter((at) => at > failedAt);  // the connected attempt itself started at failedAt
    assert.deepEqual(gaps(after), [12], `a retry 2 s after the failure, then 2 s after its timeout: ${after}`);
});

test("a stream that is not found keeps upstream's 2 s pause, and is not a timeout", async () => {
    const b = browser({ post: () => 404 });
    b.open();
    await b.advance(60 * 1000);
    const g = gaps(b.posts());
    assert.ok(g.length >= 25, `about one attempt every 2 s: ${g.length + 1} in a minute`);
    assert.ok(g.every((s) => s === 2), `${g}`);
    assert.ok(b.errors.every(([, err]) => !err.startsWith("not connected")));
});

test("a connection that drops to disconnected inside the 10 s is not ended by the timeout", async () => {
    // Chrome's "disconnected" is transient: the connection may come back by itself, and the reader leaves it to Chrome
    const b = browser();
    b.open();
    await b.advance(800);
    b.connect();
    const pc = b.pcs.filter((p) => p.onconnectionstatechange && !p.closed).pop();
    await b.advance(4200);
    pc.connectionState = "disconnected";
    pc.onconnectionstatechange();
    await b.advance(60 * 1000);
    assert.deepEqual(b.deletes(), []);
    assert.deepEqual(b.errors, []);
});

test("an old attempt's late answer does not move the new attempt's timeout (site PR 346 review)", async () => {
    const b = browser();
    b.holdRemote = true;  // the first attempt's answer is set only later
    b.open();
    await b.advance(1000);
    const first = b.pcs.filter((p) => p.onconnectionstatechange && !p.closed).pop();
    first.connectionState = "failed";  // it fails while its answer is still being set
    first.onconnectionstatechange();
    await b.advance(2000);  // the retry, upstream's 2 s later: its answer is set at once
    const second = b.posts()[1];
    assert.equal(second, 3000);
    await b.advance(5000);
    b.releaseRemote();  // the first attempt's answer, 5 s into the second's wait
    await b.advance(5000 - 1);
    const ends = () => b.deletes().filter((r) => r.url.endsWith("/session-2")).map((r) => r.at);
    assert.deepEqual(ends(), [], "nothing before 10 s");
    await b.advance(1);
    assert.deepEqual(ends(), [second + 10000], "the second attempt ends 10 s after its own answer");
});
