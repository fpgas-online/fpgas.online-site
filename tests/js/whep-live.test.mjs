// Behaviour tests for pibfpgas/static/js/whep-live.js, run with `node --test`.
//
// whep-live.js is a browser script, so it is loaded into a vm context with just enough of a browser around it: one
// board's camera (the live view's <div class="whep-live"> and the video.js player beside it), a fake video.js player
// that records what it is told, a fake MediaMTXWebRTCReader whose errors and tracks each test chooses, a frame counter
// on the live view's <video>, and a clock and timers that only move when a test advances them (site issue 333).
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const SCRIPT = join(here, "..", "..", "pibfpgas", "src", "pibfpgas", "static", "js", "whep-live.js");
const ID = "video-player44";
const STREAM = "https://site.example/live/pi-sw2-p44.m3u8";
const SOURCES = [{ src: STREAM, type: "application/x-mpegURL" }];
const T0 = Date.UTC(2026, 11, 24, 19, 1, 2);  // run 51647102565: the page opened about 19:01:02 UTC

class Element {
    constructor(page, tag, attrs = {}) {
        this.page = page;
        this.tagName = tag.toUpperCase();
        this.attrs = { ...attrs };
        this.children = [];
        this.parentNode = null;
        this.style = {};
        this.hidden = false;
        this.listeners = {};
        this.texts = [];  // [text, aria-live when it was written]: what a screen reader was given to say
        this._text = "";
        const el = this;
        this.classList = {
            contains: (name) => (el.attrs.class || "").split(" ").includes(name),
            add: (name) => {
                if (!el.classList.contains(name)) el.attrs.class = `${el.attrs.class || ""} ${name}`.trim();
            },
            remove: (name) => {
                el.attrs.class = (el.attrs.class || "").split(" ").filter((c) => c && c !== name).join(" ");
            },
        };
    }

    get textContent() { return this._text; }
    set textContent(value) {
        this._text = String(value);
        this.texts.push([this._text, this.getAttribute("aria-live")]);
    }
    get id() { return this.attrs.id || ""; }
    get className() { return this.attrs.class || ""; }
    set className(value) { this.attrs.class = value; }
    get parentElement() { return this.parentNode; }
    get dataset() {
        const data = {};
        for (const [key, value] of Object.entries(this.attrs)) {
            if (key.startsWith("data-")) data[key.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = value;
        }
        return data;
    }
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
    setAttribute(name, value) { this.attrs[name] = String(value); }
    appendChild(child) {
        child.parentNode = this;
        this.children.push(child);
        return child;
    }
    remove() {
        if (!this.parentNode) return;
        this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
        this.parentNode = null;
    }
    closest() { return null; }
    addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
    click() { (this.listeners.click || []).forEach((fn) => fn({})); }
}

// The live view's <video>: a frame counter the test moves, as Chrome's getVideoPlaybackQuality() does.
function liveVideo(el, page) {
    el.frames = 0;
    el.muted = false;
    el.getVideoPlaybackQuality = () => ({ totalVideoFrames: el.frames });
    el.play = () => { page.livePlays += 1; return Promise.resolve(); };
    return el;
}

// The video.js player beside it. `edge`: the end of its seekable range (the playlist's newest fragment); `at`: where
// it plays; a pause keeps `at` where it was, and a play() resumes there, as a paused live player does. A playing
// player moves `at` on with the clock, shown or hidden (Chrome's did, behind the box), up to `edge`. A seek to the live
// edge takes `seekMs`: until it lands, `at` and the frame shown stay where they were (in real Chrome the old frame
// stood under a spinner for up to 3 s after the box went), while currentTime() already gives the target (as
// Chrome's did: hlsAt equalled hlsEnd at 20:05:40.3 with the old frame shown). A landed seek fires "seeked". A
// player with `noSeek` (video.js's liveTracker when it counts itself at the live edge) does not seek at all.
function fakePlayer(page) {
    const p = {
        calls: [],
        isPaused: false,
        edge: 600,
        at: 597,
        seekMs: 0,
        autoAdvance: true,
        seekTo: null,
        seekingUntil: 0,
        paused: () => p.isPaused,
        seeking: () => p.seekTo !== null,
        currentTime: () => (p.seekTo !== null ? p.seekTo : p.at),
        handlers: {},
        one: (evt, fn) => { (p.handlers[evt] = p.handlers[evt] || []).push(fn); },
        fire: (evt) => { const fns = p.handlers[evt] || []; p.handlers[evt] = []; fns.forEach((fn) => fn()); },
        off: (evt, fn) => { p.handlers[evt] = (p.handlers[evt] || []).filter((f) => f !== fn); },  // video.js removes a one() too
        pause: () => { p.calls.push("pause"); p.isPaused = true; },
        play: () => { p.calls.push(`play@${p.at}`); p.isPaused = false; return Promise.resolve(); },
        src: (sources) => { p.calls.push(["src", sources]); p.at = p.edge - 3; p.seekTo = null; },  // a new source ends a seek
        currentSources: () => SOURCES,
        seekable: () => ({ length: 1, start: () => p.edge - 600, end: () => p.edge }),
        liveTracker: { seekToLiveEdge: () => {
            p.calls.push("live-edge");
            if (p.noSeek) return;
            p.seekTo = p.edge;
            p.seekingUntil = page.now + p.seekMs;  // lands at the next turn of the clock at the soonest
        } },
    };
    page.player = p;
    return p;
}

function loadPage({ withPlayer = true } = {}) {
    const page = { now: T0, timers: [], readers: [], livePlays: 0, player: null };
    const doc = {
        readyState: "complete",
        visibilityState: "visible",
        head: new Element(page, "head"),
        body: new Element(page, "body"),
        byId: new Map(),
        createElement: (tag) => {
            const el = new Element(page, tag);
            return tag === "video" ? liveVideo(el, page) : el;
        },
        getElementById: (id) => doc.byId.get(id) || null,
        querySelectorAll: (selector) => (selector === ".whep-live[data-whep-url]" ? [page.wrap] : []),
        addEventListener: () => {},
    };
    const camera = doc.body.appendChild(new Element(page, "div", { class: "camera" }));
    page.wrap = camera.appendChild(new Element(page, "div",
        { class: "whep-live", "data-whep-url": "/cam/pi-sw2-p44/whep", "data-hls-id": ID }));
    page.hls = camera.appendChild(new Element(page, "div", { id: ID, class: "video-js",
        "data-setup": JSON.stringify({ liveui: true, sources: SOURCES }) }));
    doc.byId.set(ID, page.hls);
    if (withPlayer) fakePlayer(page);

    class Reader {
        constructor(conf) {
            this.conf = conf;
            this.closed = false;
            page.readers.push(this);
        }
        close() { this.closed = true; }
    }
    class FakeDate extends Date {
        constructor(...args) {
            if (args.length) super(...args);
            else super(page.now);
        }
        static now() { return page.now; }
    }
    let nextTimer = 1;
    const later = (fn, ms, every) => {
        const id = nextTimer++;
        page.timers.push({ id, fn, at: page.now + Math.max(0, ms || 0), every: every ? Math.max(1, ms) : 0 });
        return id;
    };
    const cancel = (id) => { page.timers = page.timers.filter((t) => t.id !== id); };
    const window = {
        location: { href: "https://site.example/fpgas/pi-sw2-p44.html" },
        addEventListener: () => {},
        videojs: { getPlayer: (id) => (id === ID && !page.playerLate ? page.player : null) },
    };
    const context = vm.createContext({
        window, document: doc, console, URL, JSON, Math, Promise, Array, Object, Number, String, Map, Set,
        Date: FakeDate,
        MediaMTXWebRTCReader: Reader,
        getComputedStyle: () => ({ position: "relative" }),
        setTimeout: (fn, ms) => later(fn, ms, false),
        clearTimeout: cancel,
        setInterval: (fn, ms) => later(fn, ms, true),
        clearInterval: cancel,
    });
    window.window = window;
    vm.runInContext(readFileSync(SCRIPT, "utf8"), context, { filename: SCRIPT });

    page.window = window;
    page.doc = doc;
    page.video = page.wrap.children.find((c) => c.tagName === "VIDEO");
    page.reader = () => page.readers[page.readers.length - 1];
    // The live view gets its track: a picture that moves from then on, one frame per 1/6 s (the camera's 6 fps).
    // `stats`: the receiver answers getStats() with its inbound video's framesDecoded (the picture) and framesReceived
    // (what arrived, `page.undecoded` more when the decoder is stuck), which count whether the view is shown or not;
    // without it whep-live.js falls back to the <video>'s own counter. As a real promise does, the answer holds the
    // counts at the moment of asking and arrives after the asking code has returned (at the next turn of the clock).
    // `stats: "rejects"`: every request fails; `stats: "no-count"`: answers without a frame count.
    page.undecoded = 0;
    page.statsDelay = 0;          // how late an answer comes, in ms after the next turn of the clock
    page.statsOffset = 1000;      // the receiver's count is not the <video>'s: another scale
    page.statsEmptyUntil = 0;     // before this time the report has no inbound-rtp entry (no packet yet)
    page.statsEmptyFrom = Infinity;  // from this time on the entry is gone again
    // `stats: "never"`: requests that never settle. An audio track's receiver reports audio only, in its own stream.
    page.track = ({ stats = true, kind = "video" } = {}) => {
        const answer = () => (page.now < page.statsEmptyUntil || page.now >= page.statsEmptyFrom ? new Map()
            : new Map([["in", kind === "audio" ? { type: "inbound-rtp", kind: "audio", packetsReceived: 9 }
                : stats === "no-count" ? { type: "inbound-rtp", kind: "video" }
                : { type: "inbound-rtp", kind: "video", framesDecoded: page.video.frames + page.statsOffset,
                    framesReceived: page.video.frames + page.statsOffset + page.undecoded }]]));
        const receiver = stats ? {
            getStats: () => {
                const report = answer();
                return { then: (ok, fail) => {
                    if (stats === "never") return;
                    page.timers.push({ id: -1, at: page.now + page.statsDelay, every: 0,
                                       fn: () => (stats === "rejects" ? fail(new Error("no stats")) : ok(report)) });
                } };
            },
        } : {};
        page.reader().conf.onTrack({ receiver, track: { kind }, streams: [{ id: kind === "audio" ? "sound" : "stream" }] });
        page.moving = true;
    };
    page.moving = false;
    page.erroring = false;  // the reader's own cadence while the stream is down: an error every 2 s (RETRY_PAUSE)
    page.inFlight = [];     // frames decoded at a time to come: [when, how many]
    // Moves the clock on, firing timers in order; while the picture moves its frame counter moves with the clock.
    page.advance = (ms) => {
        const end = page.now + ms;
        for (;;) {
            page.timers.sort((a, b) => a.at - b.at || a.id - b.id);
            const next = page.timers[0];
            const step = next && next.at <= end ? next.at : end;
            if (page.moving) page.video.frames += Math.floor((step - page.now) * 6 / 1000);
            const pl = page.player;
            if (pl && pl.seekTo !== null && step >= pl.seekingUntil && step > page.now) {
                pl.at = pl.seekTo;
                pl.seekTo = null;
                pl.fire("seeked");
            } else if (pl && pl.seekTo === null && !pl.isPaused && pl.autoAdvance) {
                pl.at = Math.min(pl.at + (step - page.now) / 1000, pl.edge);
            }
            if (page.erroring && Math.floor(step / 2000) > Math.floor(page.now / 2000)) {
                page.reader().conf.onError("peer connection closed, retrying in some seconds");
            }
            page.inFlight = page.inFlight.filter(([when, count]) => {
                if (when > step) return true;
                page.video.frames += count;
                return false;
            });
            page.now = step;
            if (!next || next.at > end) break;
            if (next.every) next.at += next.every;
            else page.timers.shift();
            next.fn();
        }
    };
    page.error = () => page.reader().conf.onError("peer connection closed, retrying in some seconds");
    page.box = () => page.wrap.children.find((c) => c.classList.contains("whep-gone")) || null;
    page.liveShown = () => page.wrap.classList.contains("whep-active");
    page.secondShown = () => page.hls.style.display !== "none";
    return page;
}

// The live view has been showing since the page opened: the second player was playing, then paused behind it.
function watching(ms = 1000, opts) {
    const page = loadPage(opts);
    page.track();
    page.advance(ms);
    assert.ok(page.liveShown() && !page.secondShown(), "the live view is the picture");
    assert.ok(page.player.isPaused, "the second player waits, paused, behind it");
    return page;
}

// Every play() of the second player came after a src() that put it at its live edge: none resumed where it paused.
function neverResumed(p) {
    let fresh = false;
    for (const call of p.calls) {
        if (Array.isArray(call) && call[0] === "src") fresh = true;
        else if (call === "pause") fresh = false;
        else if (typeof call === "string" && call.startsWith("play@")) {
            assert.ok(fresh, `the second player resumed where it was paused: ${JSON.stringify(p.calls)}`);
        }
    }
}

test("a camera that is fine changes nothing: the live view shows, the second player waits and is never touched", () => {
    const page = watching();
    const before = page.player.calls.length;
    page.advance(10 * 60 * 1000);
    assert.ok(page.liveShown() && !page.secondShown());
    assert.equal(page.box(), null, "no box over a moving picture");
    assert.equal(page.player.calls.length, before, "the paused second player is not told anything");
    assert.equal(page.readers.length, 1, "one reader, never restarted");
});

test("a live view that delivers no new frame for 3 s shows camera reconnecting over the frozen frame", () => {
    const page = watching(38000);
    page.moving = false;  // 19:01:40: the camera stops
    page.advance(2000);
    assert.equal(page.box(), null, "two seconds without a frame is not yet a loss");
    page.advance(1500);
    const box = page.box();
    assert.ok(box, "the frozen frame is covered");
    assert.equal(box.textContent, "Camera reconnecting: no picture since 19:01:40 UTC");
    assert.ok(box.classList.contains("no-picture"), "the same element as no-picture.js's box, to a reader of the page");
    assert.ok(page.liveShown() && !page.secondShown(), "the second player is not shown in its place");
});

test("a lost live view shows camera reconnecting, not the second player's paused picture", () => {
    const page = watching(38000);
    page.moving = false;
    page.advance(24000);  // about 19:02:05: WebRTC says failed
    page.error();
    assert.ok(page.box(), "the box stays");
    assert.ok(!page.secondShown(), "the second player is not shown");
    neverResumed(page.player);
});

test("the second player is given its source again, never resumed where it was paused", () => {
    const page = watching(38000);
    page.moving = false;
    page.advance(4000);
    page.error();
    page.advance(60000);
    neverResumed(page.player);
    assert.ok(page.player.calls.some((c) => Array.isArray(c) && c[0] === "src" && c[1][0].src === STREAM),
        "it is given the page's own source, video.js's set-source path");
});

test("a page open for nine minutes still shows no video from before the cut: the rewind buffer is far behind", () => {
    const page = watching(9 * 60 * 1000);
    page.player.at = 60;  // paused nine minutes ago, 540 s behind the edge of a 600 s window
    page.moving = false;
    page.advance(4000);
    page.error();
    page.advance(90000);
    neverResumed(page.player);
    assert.ok(!page.secondShown(), "a playlist that does not grow is never shown");
    assert.ok(page.box());
});

test("the second player replaces the box only once its playlist grows, and at its live edge", () => {
    const page = watching(38000);
    page.moving = false;
    page.advance(4000);
    page.error();
    page.advance(30000);
    assert.ok(!page.secondShown(), "the gateway's playlist ends at the cut: nothing new to show");
    for (let i = 0; i < 5; i++) {  // the first new fragments, a second each; shown once it plays at its live edge
        page.player.edge += 1;
        page.advance(1000);
    }
    assert.ok(page.secondShown(), "its playlist grows: it is live");
    assert.equal(page.box(), null);
    assert.ok(page.player.calls.includes("live-edge"));
    assert.ok(page.player.edge - page.player.at <= 1, `shown at its live edge (${page.player.at} of ${page.player.edge})`);
});

test("the live view comes back with the stream and the box goes once its picture moves", () => {
    const page = watching(38000);
    page.moving = false;
    page.advance(4000);
    page.error();
    page.advance(20000);
    page.track();
    page.moving = false;
    page.advance(500);
    assert.ok(page.box(), "a track with no frame yet is not a picture");
    page.moving = true;
    page.advance(4000);  // moving at two checks in a row (one stray frame is not a picture), by stats a check late
    assert.equal(page.box(), null);
    assert.ok(page.liveShown() && !page.secondShown());
    assert.ok(page.player.isPaused, "the second player waits again");
});

test("a live view that worked keeps retrying after ten errors and comes back with the stream", () => {
    const page = watching(38000);
    page.moving = false;
    page.advance(4000);
    for (let i = 0; i < 12; i++) {
        page.error();
        page.advance(12000);
    }
    assert.equal(page.reader().closed, false, "it keeps trying");
    page.track();
    page.advance(4000);
    assert.equal(page.box(), null);
    assert.ok(page.liveShown());
});

test("a host that never delivered a track still stops retrying after ten errors and keeps the second player", () => {
    const page = loadPage();
    for (let i = 0; i < 9; i++) page.error();
    assert.equal(page.reader().closed, false);
    page.error();
    assert.equal(page.reader().closed, true);
    assert.ok(page.secondShown() && !page.liveShown());
    assert.equal(page.box(), null, "a host with no live view has no reconnecting box");
});

test("a host that never had a live view keeps its second player as it is when the live view fails", () => {
    for (const paused of [false, true]) {  // playing; or autoplay refused, or paused by a visitor
        const page = loadPage();
        page.player.isPaused = paused;
        page.player.at = 12;
        page.error();
        assert.ok(page.secondShown());
        assert.deepEqual(page.player.calls, [], `nothing is done to it (paused: ${paused})`);
    }
});

test("a power cut on the status socket shows camera reconnecting at once and says so", () => {
    const page = watching(38000);
    page.window.whepLive.cut(ID, "19:01:41");
    const box = page.box();
    assert.ok(box, "at once, before the frame counter could notice");
    assert.equal(box.textContent,
        "Camera reconnecting: no picture since 19:01:40 UTC; the board's power was cut at 19:01:41 UTC");
});

test("the box names no cause it was not told: without the status socket's word it says only since when", () => {
    const page = watching(38000);
    page.moving = false;
    page.advance(4000);
    page.error();
    page.advance(60000);
    assert.doesNotMatch(page.box().textContent, /power|cut|restart/i);
});

test("the box is announced to a screen reader once, not on every check", () => {
    const page = watching(38000);
    page.moving = false;
    page.advance(4000);
    const box = page.box();
    assert.equal(box.getAttribute("role"), "status");
    page.advance(60000);
    page.error();
    page.advance(60000);
    page.window.whepLive.cut(ID, "19:01:41");  // a cause learned later
    page.advance(60000);
    const announced = box.texts.filter(([, live]) => live !== "off");
    assert.equal(announced.length, 1, `said once: ${JSON.stringify(box.texts)}`);
    assert.match(box.textContent, /power was cut at 19:01:41 UTC/, "the cause is still written, silently");
});

test("a visitor's rewind is kept across a lost view, a power cut and a restart", () => {
    const page = watching(38000);
    page.wrap.children.find((c) => c.className === "whep-btn").click();  // "rewind"
    assert.ok(page.secondShown() && !page.liveShown());
    neverResumed(page.player);  // the rewind starts at the live edge, with the whole window to seek back in
    const calls = page.player.calls.length;
    page.moving = false;
    page.advance(4000);
    page.window.whepLive.cut(ID, "19:01:41");
    page.error();
    page.window.whepLive.restart(ID, false);  // cam-streaming
    page.advance(60000);
    assert.ok(page.secondShown() && !page.liveShown(), "still the rewind the visitor chose");
    assert.equal(page.box(), null, "the visitor's own rewind is never covered by the fault's box");
    assert.equal(page.player.calls.length, calls, "and the restart does not move its playhead");
});

test("cam-streaming with the camera not yet sending keeps the box, not the second player's old picture", () => {
    const page = watching(38000);
    page.moving = false;
    page.advance(4000);
    page.error();
    page.advance(37000);
    assert.equal(page.window.whepLive.restart(ID, false), true, "it had a picture before");
    assert.ok(page.box() && !page.secondShown());
    page.advance(26000);  // reading 20: 19:03:08, the gateway still has no new video
    assert.ok(page.box() && !page.secondShown());
    neverResumed(page.player);
});

test("the run 51647102565 sequence never shows a clock older than the one before it", () => {
    // The camera films a clock: what the page shows is the clock of the frame it shows. The live view shows the
    // camera's clock while it moves and its last frame when frozen; the second player shows the clock of the fragment
    // at its playhead. The gateway's playlist grows a 1 s fragment a second while the camera sends, holding the clock
    // of that second; it stops at the cut and grows again with the camera's new video (19:03:17 in the run).
    const page = watching(1000);
    const p = page.player;
    const fragments = new Map();
    for (let i = 0; i <= 600; i++) fragments.set(i, page.now - (600 - i) * 1000);
    p.edge = 600;
    p.at = 600 - 38;  // paused when the live view took over, at the page's open
    let sending = true;
    const shown = [];
    const clock = () => {
        if (page.box()) return null;  // the box: no clock at all
        if (page.liveShown()) return page.lastLive;
        return fragments.get(Math.floor(p.at));
    };
    const step = (ms) => {
        for (let i = 0; i < ms; i += 500) {
            if (page.moving) page.lastLive = page.now;
            if (sending && page.now % 1000 === 0) {
                p.edge += 1;
                fragments.set(p.edge, page.now);
            }
            if (!p.isPaused && page.secondShown()) p.at = Math.min(p.at + 0.5, p.edge);
            page.advance(500);
            const c = clock();
            if (c !== null) shown.push(c);
        }
    };
    step(37000);                     // 19:01:40: the camera stops
    page.moving = false;
    sending = false;
    if (page.window.whepLive.cut) page.window.whepLive.cut(ID, "19:01:41");  // the status socket's power line
    step(24000);                     // about 19:02:05: WebRTC says failed
    page.error();
    step(37000);                     // 19:02:42: cam-streaming, the gateway has no new video yet
    page.window.whepLive.restart(ID, false);
    step(35000);                     // 19:03:17: the first new fragment
    sending = true;
    step(6000);
    page.track();                    // and the live view's track
    step(5000);
    for (let i = 1; i < shown.length; i++) {
        assert.ok(shown[i] >= shown[i - 1],
            `clock went back from ${new Date(shown[i - 1]).toISOString()} to ${new Date(shown[i]).toISOString()}`);
    }
    assert.ok(shown.length > 0 && shown[shown.length - 1] > T0 + 120000, "and it is live again at the end");
    neverResumed(p);
});

const srcCalls = (p) => p.calls.filter((c) => Array.isArray(c) && c[0] === "src").length;

test("a power cut between two frame checks keeps its box and its cause, and is announced once", () => {
    for (const late of [0, 300]) {  // the line half-way between checks; and a frame still decoding after it
        const page = watching(38500);
        page.moving = false;
        if (late) page.inFlight.push([page.now + late, 1]);
        page.window.whepLive.cut(ID, "19:01:41");
        const box = page.box();
        for (let i = 0; i < 20; i++) {
            page.advance(500);
            assert.equal(page.box(), box, `the box stays at +${(i + 1) * 0.5} s (in-flight frame at ${late} ms)`);
        }
        assert.match(box.textContent, /power was cut at 19:01:41 UTC$/);
        assert.equal(box.texts.filter(([, live]) => live !== "off").length, 1);
    }
});

test("once the second player is live it stays the picture while the live view keeps failing", () => {
    const page = watching(38000);
    page.moving = false;
    page.erroring = true;
    page.advance(10000);
    for (let i = 0; i < 30; i++) {  // the playlist grows a fragment a second from here
        page.player.edge += 1;
        page.advance(1000);
    }
    assert.ok(page.secondShown() && !page.box(), "the second player is the picture");
    const shownAt = srcCalls(page.player);
    const states = [];
    for (let i = 0; i < 60; i++) {
        page.player.edge += 1;
        page.advance(1000);
        states.push(page.box() ? "B" : page.secondShown() ? "H" : "L");
    }
    assert.equal(states.join(""), "H".repeat(60), "no flapping back to the box");
    assert.equal(srcCalls(page.player), shownAt, "and it is not restarted");
});

test("once the second player is live a stalled live view's track does not bring the box back", () => {
    const page = watching(38000);
    page.moving = false;  // no error: WebRTC has not noticed
    for (let i = 0; i < 40; i++) {
        page.player.edge += 1;
        page.advance(1000);
    }
    assert.ok(page.secondShown() && !page.box());
    const shownAt = srcCalls(page.player);
    for (let i = 0; i < 30; i++) {
        page.player.edge += 1;
        page.advance(1000);
        assert.ok(page.secondShown() && !page.box(), `still the second player at +${i + 1} s`);
    }
    assert.equal(srcCalls(page.player), shownAt);
});

test("a new track gets the full 3 s before it counts as stalled", () => {
    const page = watching(38000);
    page.moving = false;
    page.erroring = true;
    for (let i = 0; i < 30; i++) {
        page.player.edge += 1;
        page.advance(1000);
    }
    assert.ok(page.secondShown());
    page.erroring = false;
    page.track();
    page.moving = false;  // its first frame not counted yet
    page.advance(2500);
    assert.equal(page.box(), null, "2.5 s into a new track is not a stall");
    page.moving = true;
    page.advance(3000);
    assert.ok(page.liveShown() && !page.secondShown() && !page.box(), "the live view is back");
});

test("a hidden tab is not a lost picture: without receiver stats, a counter that stops while hidden raises no box", () => {
    const page = loadPage();
    page.track({ stats: false });  // the <video>'s own counter, which a browser may stop in a hidden tab
    page.advance(38000);
    page.doc.visibilityState = "hidden";
    page.moving = false;
    page.advance(20000);
    assert.equal(page.box(), null);
    page.doc.visibilityState = "visible";
    page.moving = true;
    page.advance(5000);
    assert.equal(page.box(), null);
    assert.ok(page.liveShown());
});

test("a host that never had a live view leaves a paused player paused: errors do not reload it", () => {
    const page = loadPage();
    page.player.isPaused = true;  // a visitor paused it, or autoplay was refused
    for (let i = 0; i < 10; i++) page.error();
    assert.equal(srcCalls(page.player), 0, "its source is not set again on each error");
    assert.ok(page.secondShown());
});

test("a player that video.js sets up after the picture was lost is still tried behind the box", () => {
    const page = watching(38000);
    page.playerLate = true;
    page.moving = false;
    page.advance(4000);
    assert.ok(page.box());
    page.playerLate = false;
    page.advance(4000);
    assert.equal(srcCalls(page.player), 1, "started at its live edge once it exists");
    for (let i = 0; i < 6; i++) {
        page.player.edge += 1;
        page.advance(1000);
    }
    assert.ok(page.secondShown() && !page.box());
});

// The second player has become the picture after a loss (the live view's stream still down).
function onSecond() {
    const page = watching(38000);
    page.moving = false;
    page.erroring = true;
    for (let i = 0; i < 20; i++) {
        page.player.edge += 1;
        page.advance(1000);
    }
    assert.ok(page.secondShown() && !page.box(), "the second player is the picture");
    page.erroring = false;
    return page;
}
const liveBtn = (page) => page.hls.parentNode.children.find((c) => c.className === "whep-btn whep-goto-live");

test("a new track while the second player is the picture is shown only once it moves", () => {
    const page = onSecond();
    const before = srcCalls(page.player);
    page.track();
    page.moving = false;  // ICE not yet connected: no frame
    for (let i = 0; i < 10; i++) {
        page.player.edge += 0.5;
        page.advance(500);
        assert.ok(page.secondShown() && !page.liveShown(), `the second player stays until the track moves (+${(i + 1) / 2} s)`);
    }
    page.moving = true;
    for (let i = 0; i < 8; i++) {
        page.player.edge += 0.5;
        page.advance(500);
    }
    assert.ok(page.liveShown() && !page.secondShown() && !page.box(), "then the live view");
    assert.equal(srcCalls(page.player), before, "the second player was never reloaded");
});

test("failed trial tracks leave the second player playing, never reloaded", () => {
    const page = onSecond();
    const before = srcCalls(page.player);
    const states = [];
    for (let trial = 0; trial < 4; trial++) {
        page.track();  // a track that never moves, then ICE fails
        page.moving = false;
        for (let i = 0; i < 10; i++) {
            page.player.edge += 1;
            page.advance(1000);
            states.push(page.secondShown() && !page.box() ? "H" : "x");
        }
        page.error();
    }
    assert.equal(states.join(""), "H".repeat(40));
    assert.equal(srcCalls(page.player), before);
});

test("a second player that stops growing brings the box back, since its last new video", () => {
    const page = onSecond();
    page.erroring = true;
    page.player.edge += 1;
    page.advance(1000);
    const last = page.now;  // its last new fragment, seen at or before here
    for (let i = 0; i < 12; i++) page.advance(1000);  // the camera goes again: no growth
    const box = page.box();
    assert.ok(box, "the frozen second player is covered");
    const since = box.textContent.match(/since (\d\d:\d\d:\d\d) UTC/)[1];
    const ms = Date.parse(`2026-12-24T${since}Z`);
    assert.ok(ms <= last && ms >= last - 3000, `since ${since}: when its playlist last grew, not the live view's 19:01:40`);
    assert.doesNotMatch(box.textContent, /power|cut/);
});

test("a cut while the second player is the picture says since the second player's last new video", () => {
    const page = onSecond();
    page.player.edge += 1;
    page.advance(1000);
    page.window.whepLive.cut(ID, "19:01:41");
    const box = page.box();
    assert.ok(box);
    assert.doesNotMatch(box.textContent, /since 19:01:40/, "not the dead live track's last frame");
    assert.match(box.textContent, /power was cut at 19:01:41 UTC$/);
});

test("with receiver stats a hidden tab is judged too: frames that keep coming raise no box, a loss says its time", () => {
    const page = watching(38000);
    page.doc.visibilityState = "hidden";
    page.advance(20000);
    assert.equal(page.box(), null, "frames keep arriving while hidden");
    page.moving = false;  // 19:02:00: the camera stops while the tab is hidden
    const stopped = page.now;
    page.advance(20000);
    page.doc.visibilityState = "visible";
    page.advance(1000);
    const box = page.box();
    assert.ok(box, "the loss was noticed while hidden");
    const since = box.textContent.match(/since (\d\d:\d\d:\d\d) UTC/)[1];
    const ms = Date.parse(`2026-12-24T${since}Z`);
    assert.ok(ms <= stopped && ms >= stopped - 1500, `since ${since}: when the frames stopped`);
});

test("live is offered only for a live view whose picture moves", () => {
    const page = onSecond();  // the live view's track is attached but stalled
    assert.equal(liveBtn(page).hidden, true, "a stalled track is not offered");
    page.track();
    page.moving = true;
    page.advance(4000);
    assert.ok(page.liveShown(), "a moving track is shown at once, where the visitor wanted live");
    page.wrap.children.find((c) => c.className === "whep-btn").click();  // rewind
    assert.equal(liveBtn(page).hidden, false, "and offered beside the rewind while it moves");
    page.moving = false;
    page.advance(5000);
    assert.equal(liveBtn(page).hidden, true, "no longer once it stalls");
});

test("with stats that answer a check later, a power cut between checks keeps its box and its cause", () => {
    for (const late of [null, 300]) {
        const page = watching(38500);
        page.moving = false;
        if (late !== null) page.inFlight.push([page.now + late, 1]);
        page.window.whepLive.cut(ID, "19:01:41");
        const box = page.box();
        for (let i = 0; i < 20; i++) {
            page.advance(500);
            assert.equal(page.box(), box, `the box stays at +${(i + 1) * 0.5} s (frame at ${late} ms)`);
        }
        assert.match(box.textContent, /power was cut at 19:01:41 UTC$/);
        assert.equal(box.texts.filter(([, live]) => live !== "off").length, 1);
    }
});

test("an audio track does not take the place of the video's receiver, nor its picture", () => {
    const page = watching(38000);
    page.track({ kind: "audio" });  // a stream with sound: its audio track comes second
    assert.equal(page.video.srcObject.id, "stream", "the <video> keeps the video's stream");
    page.advance(3000);
    page.moving = false;
    page.advance(6000);
    assert.ok(page.box(), "a stopped camera is still noticed");
});

for (const stats of ["rejects", "no-count", "never"]) {
    test(`stats that give no frame count (${stats}) fall back to the video's own counter`, () => {
        const page = loadPage();
        page.track({ stats });
        page.advance(38000);
        page.moving = false;
        page.advance(8000);
        assert.ok(page.box(), "a stopped camera is still noticed");
    });
}

test("a stuck decoder is a lost picture though frames still arrive", () => {
    const page = watching(38000);
    page.moving = false;  // the picture stops: no frame decoded
    for (let i = 0; i < 16; i++) {
        page.undecoded += 1;  // but frames keep arriving
        page.advance(500);
    }
    assert.ok(page.box());
});

test("the box's time is when the count last changed, not the check that heard of it", () => {
    const page = watching(38000);
    page.moving = false;
    const stopped = page.now;
    page.advance(8000);
    const since = page.box().textContent.match(/since (\d\d:\d\d:\d\d) UTC/)[1];
    const ms = Date.parse(`2026-12-24T${since}Z`);
    assert.ok(ms <= stopped && ms > stopped - 1500, `since ${since}, the camera stopped at ${new Date(stopped).toISOString()}`);
});

test("answers that come after stats were given up do not set the box's time", () => {
    const page = loadPage();
    page.statsDelay = 8000;  // getStats stalls early in the track: stats are given up for the <video>'s counter
    page.track();
    page.advance(7000);
    page.statsDelay = 0;
    page.advance(10 * 60 * 1000);  // the late answers arrive; the camera runs fine for ten minutes
    page.window.whepLive.cut(ID, "19:11:30");
    const since = page.box().textContent.match(/since (\d\d:\d\d:\d\d) UTC/)[1];
    const ms = Date.parse(`2026-12-24T${since}Z`);
    assert.ok(page.now - ms <= 2000, `since ${since}: the picture moved until ${new Date(page.now).toISOString()}`);
});

test("a report with no video entry before the first packet does not give stats up", () => {
    const page = loadPage();
    page.statsEmptyUntil = page.now + 6000;  // the connection takes 6 s
    page.track();
    page.advance(38000);
    page.doc.visibilityState = "hidden";
    page.moving = false;
    page.advance(8000);
    assert.ok(page.box(), "a camera that stops in a hidden tab is noticed there: stats are still in use");
});

test("after an audio track the video's receiver still judges a hidden tab", () => {
    const page = watching(38000);
    page.track({ kind: "audio" });
    page.advance(3000);
    page.doc.visibilityState = "hidden";
    page.moving = false;
    page.advance(8000);
    assert.ok(page.box(), "only the video's receiver counts frames in a hidden tab");
});

test("a track whose picture never moved was never a picture: its failure shows the second player, with no box", () => {
    const page = loadPage();
    page.track();
    page.moving = false;  // ICE never connects: a black view
    page.advance(5000);
    page.error();
    assert.equal(page.box(), null, "no \"no picture since\": there never was one");
    assert.ok(page.secondShown() && !page.liveShown());
});

test("a counting track whose report loses its video entry is judged within seconds, not after twenty answers", () => {
    const page = watching(38000);
    page.statsEmptyFrom = page.now;
    page.moving = false;
    page.advance(8000);
    assert.ok(page.box());
    assert.match(page.box().textContent, /since 19:01:40 UTC$/);
});

test("after the gap the second player replaces the box only once it plays at its live edge, never on its old frame", () => {
    // Real Chrome, 25 Dec 2026 (scratch data/visitor/2026-12-25/whep-334, run-B1): the box went at 20:05:40.2 and the
    // second player showed its frozen 20:04:48 frame under a spinner until its seek to the live edge landed.
    const page = watching(38000);
    const p = page.player;
    p.seekMs = 2500;
    page.moving = false;
    page.advance(4000);
    page.error();
    page.advance(30000);  // behind the box it played to the end of the frozen playlist: its old last frame
    const old = p.at;
    assert.ok(!page.secondShown());
    for (let i = 0; i < 40; i++) {  // the gateway's playlist grows again, a fragment a second
        if (page.now % 1000 === 0) p.edge += 1;
        page.advance(250);
        if (page.secondShown()) {
            assert.ok(!p.seeking(), `shown while its seek is still on its way, at ${p.at}`);
            assert.ok(p.at > old + 1, `shown on its old frame (${p.at}; old ${old})`);
        }
    }
    assert.ok(page.secondShown() && page.box() === null, "it does replace the box");
});

test("a second player that stays paused after its seek (autoplay refused) still replaces the box, on the seeked frame", () => {
    const page = watching(38000);
    const p = page.player;
    p.seekMs = 1000;
    // the second player's fresh start is refused: it stays paused on the frame src() loaded
    p.play = () => { p.calls.push(`play@${p.at}`); p.isPaused = true; return Promise.reject(new Error("NotAllowedError")); };
    page.moving = false;
    page.advance(4000);
    page.error();
    page.advance(30000);
    assert.ok(p.paused());
    for (let i = 0; i < 40; i++) {
        if (page.now % 1000 === 0) p.edge += 1;
        page.advance(250);
    }
    assert.ok(page.secondShown() && page.box() === null, "a refused play() does not keep the box up while video exists");
    assert.ok(!p.seeking());
});

test("a paused second player whose live tracker does not seek keeps the box: never the frame src() loaded", () => {
    const page = watching(38000);
    const p = page.player;
    p.noSeek = true;
    p.play = () => { p.calls.push(`play@${p.at}`); p.isPaused = true; return Promise.reject(new Error("NotAllowedError")); };
    page.moving = false;
    page.advance(4000);
    page.error();
    page.advance(30000);
    for (let i = 0; i < 40; i++) {
        if (page.now % 1000 === 0) p.edge += 1;
        page.advance(250);
        assert.ok(!page.secondShown(), "no seek, no seeked: its frame is the old one");
    }
    assert.ok(page.box());
});

test("a second player whose seek never lands is started afresh, then replaces the box once it plays", () => {
    const page = watching(38000);
    const p = page.player;
    p.seekMs = 1e9;  // the seek never lands (VHS wedged)
    page.moving = false;
    page.advance(4000);
    page.error();
    page.advance(30000);
    const before = srcCalls(p);
    for (let i = 0; i < 120; i++) {
        if (page.now % 1000 === 0) p.edge += 1;
        if (srcCalls(p) > before) p.seekMs = 1000;  // the new source's seeks land
        page.advance(250);
        if (page.secondShown()) assert.ok(!p.seeking(), "never shown mid-seek");
    }
    assert.ok(srcCalls(p) > before, "given its source again");
    assert.ok(page.secondShown() && page.box() === null);
});


test("a second player with no currentTime whose seek lands is still started afresh (site PR 342 review, N2)", () => {
    const page = watching(38000);
    const p = page.player;
    delete p.currentTime;  // where its seek landed cannot be read: it can never be shown, so it must not be left
    page.moving = false;
    page.advance(4000);
    page.error();
    page.advance(10000);
    const before = srcCalls(p);
    for (let i = 0; i < 120; i++) {
        if (page.now % 1000 === 0) p.edge += 1;
        page.advance(250);
    }
    assert.ok(srcCalls(p) > before, "given its source again, as before the landing had its own budget");
    assert.ok(!page.secondShown(), "and never shown: where it landed is unknown");
});

// Site issue 335, note 1: a first track that connects but never sends a frame (and never fails) was shown, black, for
// good: lose() does nothing before the view has had a picture. After FIRST_FRAME_MS it gives way to the second player,
// with no box (there never was a picture), and comes back by itself once its picture moves.
test("a first track that never sends a frame gives way to the second player after 10 s, with no box", () => {
    const page = loadPage();
    page.track();
    page.moving = false;  // connected, but no frame ever comes
    page.advance(9500);
    assert.ok(page.liveShown(), "a start slower than this is not yet given up");
    page.advance(1500);
    assert.ok(page.secondShown() && !page.liveShown(), "the second player, not a black view for good");
    assert.equal(page.box(), null, "no \"no picture since\": there never was one");
    neverResumed(page.player);
});

test("a first track that never gets a packet gives way after 10 s too (site PR 342 review, S1)", () => {
    const page = loadPage();
    page.statsEmptyUntil = Infinity;  // ICE never connects: the receiver's report never has a video entry
    page.track();
    page.moving = false;
    page.advance(9500);
    assert.ok(page.liveShown(), "a start slower than this is not yet given up");
    page.advance(1500);
    assert.ok(page.secondShown() && !page.liveShown(), "the second player after 10 s, not after the stats give up");
    assert.equal(page.box(), null);
    neverResumed(page.player);
});

test("a first track whose packets come late, after the fallback, is shown by itself", () => {
    const page = loadPage();
    page.statsEmptyUntil = page.now + 12000;  // the connection takes 12 s
    page.track();
    page.moving = false;
    page.advance(11000);
    assert.ok(page.secondShown(), "given way at 10 s");
    page.moving = true;
    page.advance(5000);
    assert.ok(page.liveShown() && !page.secondShown(), "the live view again once its picture moves");
});

test("a first track whose picture moves after the fallback is shown by itself", () => {
    const page = loadPage();
    page.track();
    page.moving = false;
    page.advance(11000);
    assert.ok(page.secondShown());
    page.moving = true;  // a start slower than FIRST_FRAME_MS: its picture moves after all
    page.advance(3000);
    assert.ok(page.liveShown() && !page.secondShown(), "the live view again, with no click");
});

test("once a first track has given way, the reader's next black track stays behind the second player (site PR 342 review, N1)", () => {
    const page = loadPage();
    page.track();
    page.moving = false;
    page.advance(11000);
    assert.ok(page.secondShown(), "given way at 10 s");
    const sources = srcCalls(page.player);
    for (let round = 0; round < 3; round++) {
        page.error();
        page.advance(2000);
        page.track();  // the reader's retry: another track, as black
        page.moving = false;
        for (let i = 0; i < 20; i++) {
            page.advance(1000);
            assert.ok(page.secondShown() && !page.liveShown(), `round ${round}: black again ${i + 1} s after the new track`);
        }
    }
    assert.equal(srcCalls(page.player), sources, "the second player is not started afresh on each retry");
    page.moving = true;
    page.advance(3000);
    assert.ok(page.liveShown() && !page.secondShown(), "and the live view once a track's picture moves");
});

test("a first track that starts within 10 s is never hidden", () => {
    const page = loadPage();
    page.track();
    page.moving = false;
    for (let i = 0; i < 16; i++) {
        if (i === 8) page.moving = true;  // its first frame after 8 s
        page.advance(500);
        assert.ok(page.liveShown() && !page.secondShown(), `hidden at ${i * 500 + 500} ms`);
    }
});

// Site issue 335, Z1: SEEK_RETRY_MS counted from the start of the seek, and covered the seek, a check, 0.5 s of play
// and another check: a seek that landed after about 8 s was never shown, and was started afresh every 10 to 15 s.
// The budget counts from the seek's start only until it lands, then from its landing.
test("a second player whose seek lands after 9 s replaces the box, and is not started afresh", () => {
    const page = watching(38000);
    const p = page.player;
    p.seekMs = 9000;
    page.moving = false;
    page.advance(4000);
    page.error();
    page.advance(30000);
    const before = srcCalls(p);
    for (let i = 0; i < 120 && !page.secondShown(); i++) {
        if (page.now % 1000 === 0) p.edge += 1;
        page.advance(250);
        if (page.secondShown()) assert.ok(!p.seeking(), "never shown mid-seek");
    }
    assert.ok(page.secondShown() && page.box() === null, "a slow seek is shown once it plays on");
    assert.equal(srcCalls(p), before, "not given its source again while its seek was on its way");
});

// Site issue 335, Z3: each retry left its one("seeked") listener behind.
test("a second player started afresh again and again keeps at most one seeked listener", () => {
    const page = watching(38000);
    const p = page.player;
    p.seekMs = 1e9;
    page.moving = false;
    page.advance(4000);
    page.error();
    page.advance(30000);
    const before = srcCalls(p);
    for (let i = 0; i < 400; i++) {
        if (page.now % 1000 === 0) p.edge += 1;
        page.advance(250);
    }
    assert.ok(srcCalls(p) >= before + 3, "it was started afresh several times");
    assert.ok((p.handlers.seeked || []).length <= 1, `${(p.handlers.seeked || []).length} seeked listeners`);
});

// Site issue 343: the reader now ends an attempt that has not connected 10 s after its answer. In Chrome an attempt's
// track comes at the answer, before the connection (scratch data/visitor/2026-12-25/whep-335/README.md), so each such
// attempt brings a track before its error. The give-up rule (ten errors with no track) therefore never closes the
// reader of a visitor whose media path is blocked from page load, and the live view still comes back when it opens.
test("attempts that time out after their track, as Chrome orders them, never close the reader (site issue 343)", () => {
    const page = loadPage();
    for (let attempt = 0; attempt < 30; attempt++) {
        page.track();
        page.moving = false;  // no packet reaches it
        page.advance(10000);
        page.reader().conf.onError("not connected within 10 s, retrying in some seconds");
        page.advance(30000);
        assert.ok(page.secondShown() && !page.liveShown() && !page.box(), `the second player at attempt ${attempt}`);
    }
    assert.equal(page.reader().closed, false, "it keeps trying");
    page.track();
    page.advance(4000);
    assert.ok(page.liveShown() && !page.secondShown(), "the live view comes back once the path opens");
});

// Site issue 343, found in real Chrome (ice3 after, scratch whep-335/ice3-after.out): the reader's timeout ends an
// attempt 10 s after its answer, and Chrome gives the track at the answer, so the error came just before
// FIRST_FRAME_MS: its show(false) hid the live view before the first track could give way, and every retry's black
// track was then shown for about 10 s. A first track that ends in an error without ever moving has given way too.
test("a first track whose attempt fails before it gives way still keeps the retries' black tracks behind the second player", () => {
    const page = loadPage();
    page.track();
    page.moving = false;  // no packet reaches it
    page.advance(9900);   // the reader's timeout, just before FIRST_FRAME_MS
    assert.ok(page.liveShown(), "the first track is shown for up to 10 s, as site PR 342 allows");
    page.reader().conf.onError("not connected within 10 s, retrying in some seconds");
    assert.ok(page.secondShown() && !page.liveShown());
    for (let attempt = 0; attempt < 5; attempt++) {
        page.advance(2000);
        page.track();  // the retry's track, at its answer: black
        page.moving = false;
        for (let i = 0; i < 20; i++) {
            page.advance(500);
            assert.ok(page.secondShown() && !page.liveShown(), `black live view at attempt ${attempt}, ${i * 500} ms`);
        }
        page.reader().conf.onError("not connected within 10 s, retrying in some seconds");
    }
    page.track();
    page.advance(4000);  // the path opens: this track moves
    assert.ok(page.liveShown() && !page.secondShown(), "the retry's track is shown once it moves");
});
