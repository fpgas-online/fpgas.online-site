// Behaviour tests for ttsite's board.js: the Ping button, the status pill, the status log, the power button, the shell's tab, the designs and the upload. Run with `node --test`; the page is a small fake.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const SOURCE = readFileSync(join(here, "..", "..", "ttsite", "src", "ttsite", "static", "ttsite", "board.js"), "utf8");

function page(answer) {
  const elements = {
    "ttsite-board": { dataset: {} },
    "tt-log": { value: "", scrollTop: 0, scrollHeight: 0 },
    "tt-last": { textContent: "" },
    "tt-ping": { dataset: { host: "pi-sw2-p35" }, disabled: false },
    "refresh-tt-video": {},
  };
  const asked = [];
  const document = { readyState: "complete", cookie: "", addEventListener() {}, getElementById: (id) => elements[id] || null };
  const fetch = async (url, options) => {
    asked.push([url, options.method, elements["tt-ping"].disabled]);
    return answer();
  };
  const window = {};
  vm.runInNewContext(SOURCE, { document, fetch, window, location: {}, console, setInterval() {}, setTimeout() {}, confirm: () => true });
  return { asked, elements, window, reset: () => elements["refresh-tt-video"].onclick(), button: elements["tt-ping"], log: () => elements["tt-log"].value, last: () => elements["tt-last"].textContent };
}

test("Ping asks for the board's Pi once at a time and says so in the log", async () => {
  const p = page(() => ({ ok: true, json: async () => ({ stdouts: [] }) }));
  await p.button.onclick();
  assert.deepEqual(p.asked, [["/pistat/ping/pi-sw2-p35", "POST", true]], "the button is off while it runs");
  assert.equal(p.button.disabled, false);
  assert.match(p.log(), /UTC: ping requested\n$/);
});

test("beside the buttons a ping is one sentence: the Pi answered, or it did not", async () => {
  const pinged = async (...stdouts) => {
    const p = page(() => ({ ok: true, json: async () => ({ stdouts }) }));
    const done = p.button.onclick();
    assert.equal(p.last(), "Asking the board's Raspberry Pi…");
    await done;
    return p.last();
  };
  const head = "PING 10.21.2.35 (10.21.2.35) 56(84) bytes of data.";
  assert.equal(await pinged(head, "64 bytes from 10.21.2.35: icmp_seq=1 ttl=64 time=0.4 ms", "", "3 packets transmitted, 3 received, 0% packet loss"),
    "The board's Raspberry Pi answered.");
  assert.equal(await pinged(head, "From 10.21.2.1 icmp_seq=1 Destination Host Unreachable", "3 packets transmitted, 0 received, +3 errors, 100% packet loss"),
    "The board's Raspberry Pi did not answer.");
});

test("a refusal and a dead connection are said in the log, and the button comes back", async () => {
  const refused = page(() => ({ ok: false, status: 404 }));
  await refused.button.onclick();
  assert.match(refused.log(), /ping refused \(HTTP 404\)/);
  assert.match(refused.last(), /^Not asked: the site does not offer this board/);
  const dead = page(() => { throw new Error("no network"); });
  await dead.button.onclick();
  assert.match(dead.log(), /ping: failed: Error: no network/);
  assert.match(dead.last(), /^The ping failed/);
  assert.equal(refused.button.disabled || dead.button.disabled, false);
});

// the page with a status pill and a status log group; the test fires its timers and moves its clock
function livePage(statuses) {
  const elements = {
    "ttsite-board": { dataset: { statusUrl: "/board/tt06/status.json", pistatGroups: "pi-sw1-p6" } },
    "tt-log": { value: "", scrollTop: 0, scrollHeight: 0 },
    "tt-last": { textContent: "" },
    "tt-status": { className: "tt-pill tt-pill--unknown", textContent: "status…", title: "" },
  };
  const timers = [], sockets = [];
  let clock = 1000;
  const document = { readyState: "complete", cookie: "", addEventListener() {}, getElementById: (id) => elements[id] || null };
  class WebSocket { constructor(url) { this.url = url; sockets.push(this); } }
  class FakeDate extends Date { static now() { return clock; } }
  vm.runInNewContext(SOURCE, {
    document, WebSocket, Date: FakeDate, window: {}, location: { protocol: "https:", host: "tt" }, console,
    fetch: async () => ({ json: async () => statuses.shift() }), setInterval() {}, setTimeout: (f, ms) => timers.push([f, ms]),
  });
  return { pill: elements["tt-status"], timers, sockets, pass: (ms) => { clock += ms; } };
}
const settled = () => new Promise((resolve) => setImmediate(resolve));

test("an answer still pending leaves the pill as it is and is asked for again", async () => {
  const p = livePage([{ reachable: false, error: "pending" }, { reachable: true, board: { present: true } }]);
  await settled();
  assert.equal(p.pill.textContent, "status…", "not 'Pi offline'");
  const [again, ms] = p.timers.shift();
  assert.equal(ms, 2000);
  await again();
  assert.equal(p.pill.textContent, "board present");
});

test("a Pi that checks in while its board's service does not answer is not called offline (site issue 329)", async () => {
  const p = livePage([{ reachable: false, error: "the connection failed", pi: { checked_in: true, last_seen: "2026-12-24T08:58:05.123+00:00" } }]);
  await settled();
  assert.equal(p.pill.textContent, "board service not answering");
  assert.equal(p.pill.className, "tt-pill tt-pill--noboard");
  assert.equal(p.pill.title, "the connection failed; its Raspberry Pi still checks in: last at 08:58:05 UTC");
});

test("a Pi that stopped checking in is offline, and the pill says since when", async () => {
  const p = livePage([{ reachable: false, error: "no answer in time", pi: { checked_in: false, last_seen: "2026-12-24T07:10:00+00:00" } }]);
  await settled();
  assert.equal(p.pill.textContent, "Pi offline");
  assert.equal(p.pill.className, "tt-pill tt-pill--offline");
  assert.equal(p.pill.title, "no answer in time; its Raspberry Pi last checked in at 07:10:00 UTC");
});

test("an answer that says nothing of the Pi is offline as before", async () => {
  const p = livePage([{ reachable: false, error: "not connected" }]);
  await settled();
  assert.equal(p.pill.textContent, "Pi offline");
  assert.equal(p.pill.title, "not connected");
});

test("the status log's connection is tried less and less often, and at 5 s again after one that lasted", () => {
  const p = livePage([]);
  const drop = () => {
    p.sockets.at(-1).onclose();
    const [connect, ms] = p.timers.pop();
    connect();
    return ms;
  };
  assert.deepEqual([drop(), drop(), drop(), drop(), drop(), drop()], [5000, 10000, 20000, 40000, 60000, 60000]);
  p.sockets.at(-1).onopen();
  p.pass(1000);
  assert.equal(drop(), 60000, "accepted and dropped at once is not a connection that lasted");
  p.sockets.at(-1).onopen();
  p.pass(30000);
  assert.equal(drop(), 5000);
});

// the page with the Commander's and the shell's tab
function shellPage() {
  const button = () => ({ pressed: null, setAttribute(name, value) { assert.equal(name, "aria-pressed"); this.pressed = value; } });
  const elements = {
    "ttsite-board": { dataset: { pistatGroups: "pi-sw2-p35" } },
    "tt-log": { value: "", scrollTop: 0, scrollHeight: 0 },
    "tt-last": { textContent: "" },
    "tt-commander-panel": { hidden: false },
    "tt-shell-panel": { hidden: true, dataset: { src: "https://site/wssh/?hostname=10.21.2.35" } },
    "tt-shell": { frames: [], replaceChildren(frame) { this.frames.push(frame); } },
    "tt-show-commander": button(), "tt-show-shell": button(), "tt-shell-restart": {},
  };
  const sockets = [];
  class WebSocket { constructor() { sockets.push(this); } }
  const document = {
    readyState: "complete", cookie: "", addEventListener() {}, createElement: (tag) => ({ tag }),
    getElementById: (id) => elements[id] || null,
  };
  const window = {};
  vm.runInNewContext(SOURCE, { document, WebSocket, window, location: { protocol: "https:", host: "tt" }, console, setInterval() {}, setTimeout() {} });
  return { window, elements, frames: elements["tt-shell"].frames, raw: (data) => sockets[0].onmessage({ data }), says: (data) => sockets[0].onmessage({ data: JSON.stringify(data) }) };
}

test("the shell starts when its tab is first opened, and the other tab leaves it running", () => {
  const { elements: e, frames } = shellPage();
  assert.equal(frames.length, 0, "a page view opens no ssh session");
  e["tt-show-shell"].onclick();
  assert.deepEqual(frames.map((f) => [f.tag, f.src]), [["iframe", "https://site/wssh/?hostname=10.21.2.35"]]);
  assert.deepEqual([e["tt-shell-panel"].hidden, e["tt-commander-panel"].hidden], [false, true]);
  assert.deepEqual([e["tt-show-shell"].pressed, e["tt-show-commander"].pressed], ["true", "false"]);
  e["tt-show-commander"].onclick();
  assert.deepEqual([e["tt-shell-panel"].hidden, e["tt-commander-panel"].hidden], [true, false]);
  e["tt-show-shell"].onclick();
  assert.equal(frames.length, 1);
  e["tt-shell-restart"].onclick();
  assert.equal(frames.length, 2);
  for (const frame of frames) {
    let focused = false;
    frame.focus = () => { focused = true; };
    frame.onload();
    assert.ok(focused, "who opened it can type at once");
  }
});

test("after a restart of the Pi an open shell connects again, and one never opened stays closed", () => {
  const p = shellPage();
  p.says({ message: "ssh is up", status: "ssh-up" });
  assert.equal(p.frames.length, 0);
  p.elements["tt-show-shell"].onclick();
  p.says({ message: "visitor: ssh-up" });
  assert.equal(p.frames.length, 1, "a visitor's line carries no stage");
  p.says({ message: "ssh is up", status: "ssh-up" });
  assert.equal(p.frames.length, 2);
  assert.equal(p.frames[1].onload, undefined, "a restart of the Pi does not take the focus");
  p.says("not an object, and then not JSON");
  assert.equal(p.elements["tt-last"].textContent, "", "the log's lines are everybody's; beside the buttons are only answers to them");
  p.raw("<html>502</html>");
  assert.match(p.elements["tt-log"].value, /UTC: <html>502<\/html>\n$/);
  assert.match(p.elements["tt-log"].value, /ssh is up\n.*visitor: ssh-up\n/);
});

test("after a restart of the Pi the picture starts again, without a word beside the buttons", () => {
  const p = shellPage();
  const restarted = [];
  p.window.whepLive = { restart: (...what) => restarted.push(what) > 0 };
  p.says({ message: "visitor: cam-streaming" });
  assert.deepEqual(restarted, []);
  p.says({ message: "the camera streams", status: "cam-streaming" });
  assert.deepEqual(restarted, [["tt-video", false]]);
  assert.equal(p.elements["tt-last"].textContent, "");
});

// the page of a board whose Pi is on a switch port, with the power button; `answer` is the site's to /snmp/toggle
async function powerCycled(answer, upload = null, more = {}) {
  const elements = {
    "ttsite-board": { dataset: { port: "35", switch: "2" } },
    "tt-log": { value: "", scrollTop: 0, scrollHeight: 0 },
    "tt-last": { textContent: "" },
    "tt-power": {},
    ...(upload && { "tt-upload": upload }), ...more,
  };
  const timers = [];
  let asked = "", reloads = 0;
  const document = { readyState: "complete", cookie: "", addEventListener() {}, getElementById: (id) => elements[id] || null, createElement: () => ({}) };
  vm.runInNewContext(SOURCE, { document, fetch: async () => answer, window: {}, location: { reload: () => { reloads++; } }, console, setInterval() {}, setTimeout: (f, ms) => timers.push([f, ms]), confirm: (text) => { asked = text; return true; } });
  await elements["tt-power"].onclick();
  return { log: elements["tt-log"].value, last: elements["tt-last"].textContent, timers, asked, reloads: () => reloads, now: () => elements["tt-last"].textContent };
}

test("a power cycle says that the board is away for a while, in the log and beside the button", async () => {
  const p = await powerCycled({ ok: true, json: async () => ({ 35: ["off", "on"] }) });
  // "power-cycle: done" is what the user docs say the log shows (fpgas.online-docs user/boards/reset.md)
  assert.match(p.log, /UTC: power-cycle: done\. The power was cut and restored\. .*takes about five minutes\. This page loads again then\.\n$/);
  assert.match(p.last, /^The power was cut and restored\. .*about five minutes\. This page loads again then\.$/);
  assert.match(p.asked, /Everyone using it will be interrupted.*uploads included, will be lost/);
  assert.deepEqual(p.timers.map(([, ms]) => ms), [300000]);
  p.timers[0][0]();
  assert.equal(p.reloads(), 1);
});

test("a power cycle whose power comes back by itself says the power is cut, not restored", async () => {
  const p = await powerCycled({ ok: true, json: async () => ({ 35: ["off", "pending"] }) });
  assert.match(p.log, /UTC: power-cycle: the power is cut\. The power is cut, and comes back on by itself in a few seconds\. .*about five minutes\. This page loads again then\.\n$/);
  assert.doesNotMatch(p.log, /restored/);
  assert.match(p.last, /^The power is cut, and comes back on by itself in a few seconds\. /);
  assert.deepEqual(p.timers.map(([, ms]) => ms), [300000]);
});

test("a power cycle answered as before still says done", async () => {
  const p = await powerCycled({ ok: true, json: async () => ({ 35: ["off", "on"] }) });
  assert.match(p.log, /UTC: power-cycle: done\. The power was cut and restored\./);
});

for (const [name, answer] of [
  ["not JSON", { ok: true, json: async () => { throw new SyntaxError("not JSON"); } }],
  ["JSON null", { ok: true, json: async () => null }],
  ["no entry for this port", { ok: true, json: async () => ({ 36: ["off", "on"] }) }],
  ["an empty object", { ok: true, json: async () => ({}) }],
  ["a first field that is not off", { ok: true, json: async () => ({ 35: [null, "pending"] }) }],
  ["a second field that is neither", { ok: true, json: async () => ({ 35: ["off", null] }) }],
  ["a third field", { ok: true, json: async () => ({ 35: ["off", "pending", "x"] }) }],
]) {
  test(`a power cycle answered with ${name} says it is not known whether the power was cut, and does not reload`, async () => {
    const p = await powerCycled(answer);
    assert.match(p.last, /^Not known whether the power was cut: the site's answer was .*\. Press the button again only if the board has not come back in five minutes\.$/);
    assert.match(p.log, /UTC: power-cycle: the site's answer was .*, which says neither that the power was cut nor that it was restored\.\n$/);
    assert.doesNotMatch(p.log, /power-cycle: done|power-cycle: the power is cut/);
    assert.deepEqual(p.timers, []);
  });
}

test("a power cycle the switch answered on says it did not cut the power, and does not reload", async () => {
  const p = await powerCycled({ ok: true, json: async () => ({ 35: ["on", "on"] }) });
  assert.equal(p.last, "The power-cycle did not work: the switch did not cut the power.");
  assert.deepEqual(p.timers, []);
});

for (const [reason, said] of [
  ["held", /^Not done: this board's power was switched a moment ago\. Press the button again only if the board has not come back in five minutes\.$/],
  ["locked", /^Not done: this board's power is being switched at this moment\. Press the button again only if the board has not come back in five minutes\.$/],
]) {
  test(`a power cycle refused as ${reason} says that the power was or is being switched, and the log keeps the reason`, async () => {
    const p = await powerCycled({ ok: false, status: 429, json: async () => ({ error: "switched a moment ago", reason }) });
    assert.match(p.last, said);
    assert.match(p.log, /UTC: power-cycle refused \(HTTP 429\): switched a moment ago\n$/);
    assert.deepEqual(p.timers, []);
  });
}

test("five minutes after a power cycle the page stays when a file was chosen meanwhile", async () => {
  const files = [];
  const p = await powerCycled({ ok: true, json: async () => ({ 35: ["off", "on"] }) }, { elements: { file: { files } } });
  files.push({});
  p.timers[0][0]();
  assert.equal(p.reloads(), 0);
  assert.match(p.now(), /^The board should be ready\. Load this page again when you have finished here\.$/);
});

test("five minutes after a power cycle the page stays when a shell was opened, whichever tab is shown", async () => {
  const tab = () => ({ setAttribute() {} });
  const tabs = {
    "tt-shell-panel": { hidden: true, dataset: { src: "/wssh/" } }, "tt-shell": { replaceChildren() {} }, "tt-commander-panel": {},
    "tt-show-commander": tab(), "tt-show-shell": tab(), "tt-shell-restart": {},
  };
  const p = await powerCycled({ ok: true, json: async () => ({ 35: ["off", "on"] }) }, null, tabs);
  tabs["tt-show-shell"].onclick();
  tabs["tt-show-commander"].onclick();
  p.timers[0][0]();
  assert.equal(p.reloads(), 0);
});

// the page of a board whose Pi restarts; `pages` are what the site answers to the looks at it: {waiting, words}, null
// for a page with the board's controls, or a function that throws
async function waitingPage(pages) {
  const nodes = [];
  const elements = {
    "ttsite-board": { dataset: { port: "35", switch: "2" } }, "tt-log": { value: "" }, "tt-last": {}, "tt-power": {},
    "tt-no-controls": { dataset: { waiting: "restarting", again: "30" }, replaceChildren: (...now) => nodes.push(...now) },
  };
  const looks = [], asked = [];
  let reloads = 0, cut;
  vm.runInNewContext(SOURCE, {
    document: { readyState: "complete", cookie: "", addEventListener() {}, getElementById: (id) => elements[id] || null },
    fetch: (url) => {
      asked.push(url);
      if (url === "/snmp/toggle") return new Promise((resolve) => { cut = resolve; });
      const page = pages.shift();
      return Promise.resolve(typeof page === "function" ? page() : { ok: true, text: async () => page });
    },
    DOMParser: class { parseFromString(page) { return { getElementById: () => page && { dataset: { waiting: page.waiting }, childNodes: [page.words] } }; } },
    window: {}, location: { pathname: "/board/fpga-1/", reload: () => { reloads++; } }, console, confirm: () => true,
    setInterval: (f, ms) => { if (ms === 30000) looks.push(f); }, setTimeout() {},
  });
  return { look: looks[0], asked, nodes, reloads: () => reloads, press: () => elements["tt-power"].onclick(), cut: () => cut({ ok: true }) };
}

test("the page of a restarting board looks again, and loads itself only when something has changed", async () => {
  const p = await waitingPage([
    { waiting: "restarting", words: "3 minutes ago" }, () => { throw new Error("no network"); }, () => ({ ok: false }),
    { waiting: "checking", words: "" }, null,
  ]);
  await p.look();
  assert.deepEqual([p.nodes, p.reloads()], [["3 minutes ago"], 0]);
  await p.look();
  await p.look();
  assert.equal(p.reloads(), 0, "a site that does not answer changes nothing");
  await p.look();
  assert.equal(p.reloads(), 1);
  await p.look();
  assert.equal(p.reloads(), 2, "the board's controls are there");
});

test("the page of a board that is gone is loaded again, which says so", async () => {
  const p = await waitingPage([() => ({ ok: false, status: 404 })]);
  await p.look();
  assert.equal(p.reloads(), 1);
});

test("the page does not load itself while a power cycle is being asked for", async () => {
  const p = await waitingPage([null]);
  const pressed = p.press();
  await p.look();
  assert.deepEqual([p.asked, p.reloads()], [["/snmp/toggle"], 0]);
  p.cut();
  await pressed;
  await p.look();
  assert.equal(p.reloads(), 1);
});

test("a refused power cycle says why beside the button", async () => {
  const p = await powerCycled({ ok: false, status: 429, json: async () => ({ error: "switched a moment ago" }) });
  assert.equal(p.last, "The power-cycle did not work: switched a moment ago");
  assert.deepEqual(p.timers, [], "nothing was cut, so the page stays");
  assert.match(p.log, /UTC: power-cycle refused \(HTTP 429\): switched a moment ago\n$/);
  const page502 = await powerCycled({ ok: false, status: 502, json: async () => { throw new Error("not JSON"); } });
  assert.equal(page502.last, "The power-cycle did not work: HTTP 502");
});

// --- the designs and the upload

const WATCH = " Watch the camera";

// as much of an element as board.js uses for the designs
class El {
  constructor(tag) { Object.assign(this, { tag, children: [], className: "", hidden: false, disabled: false, text: "" }); }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.children.push(node); }
  set innerHTML(html) { assert.equal(html, "", "the page builds its lists from elements"); this.children = []; }
  set textContent(text) { this.text = text; this.children = []; }
  get textContent() { return this.text + this.children.map((child) => child.textContent).join(" "); }
  all(tag) { return this.children.flatMap((child) => [...(child.tag === tag ? [child] : []), ...child.all(tag)]); }
  querySelectorAll(tag) { return this.all(tag); }
}

// an FPGA board's page; `designs` is the site's answer to /designs, `fields` what stands in the upload form,
// `refusal` the site's answer to a load, if it refuses it, and `noUpload` the one to an upload
async function designsPage(designs, fields = {}, refusal = null, window = {}, status = null, noUpload = null) {
  const elements = Object.fromEntries(
    ["tt-gallery-list", "tt-upload-list", "tt-gallery-msg", "tt-running"].map((id) => [id, new El(id)]));
  const form = { elements: { name: { value: "mine" }, file: { files: [{ size: 104090 }] }, clock_hz: { value: "" }, ...fields }, resets: 0, reset() { this.resets++; } };
  Object.assign(elements, {
    "ttsite-board": { dataset: status ? { statusUrl: "/status.json" } : {} }, "tt-status": {}, "tt-log": { value: "" }, "tt-last": {},
    "tt-gallery": { dataset: { apiBase: "/api/board/fpga-1" } }, "tt-upload": form,
  });
  const sent = [];
  const document = {
    readyState: "complete", cookie: "", addEventListener() {}, createElement: (tag) => new El(tag), getElementById: (id) => elements[id] || null,
  };
  class FormData {
    constructor(from) { this.keys = ["csrfmiddlewaretoken", ...Object.keys(from.elements)]; }
    delete(key) { this.keys = this.keys.filter((k) => k !== key); }
  }
  const fetch = async (url, options) => {
    if (url === "/status.json") return { json: async () => status };
    if (url.endsWith("/designs")) {
      sent.push("designs");
      const gone = { ok: false, status: 502, json: async () => ({ error: "Pi unreachable", detail: "" }) };
      return designs.goneAfter && sent.length > 1 ? gone : { ok: true, json: async () => designs };
    }
    sent.push([url, options.body instanceof FormData ? options.body.keys : JSON.parse(options.body)]);
    if (refusal && url.endsWith("/enable")) return refusal();
    if (noUpload && url.endsWith("/bitstream")) return noUpload();
    return { ok: true, json: async () => ({ name: "mine", size: 104090, evicted: [] }) };
  };
  vm.runInNewContext(SOURCE, { document, fetch, FormData, window, location: {}, console, setInterval() {}, setTimeout() {} });
  await settled();
  sent.length = 0;
  return { sent, form, el: (id) => elements[id], submit: () => form.onsubmit({ preventDefault() {} }) };
}

const ONE = { enabled: null, designs: [{ name: "tt_um_a", title: "Counter", source: "demo", clock_hz: 10 }] };

test("the clock of an upload goes with its load, and only when one was given", async () => {
  const p = await designsPage(ONE, { clock_hz: { value: "12000000" } });
  await p.submit();
  assert.deepEqual(p.sent, [
    ["/api/board/fpga-1/bitstream", ["name", "file"]],
    ["/api/board/fpga-1/designs/mine/enable", { clock_hz: 12000000 }],
    "designs",
  ]);
  assert.equal(p.form.resets, 1);
  assert.equal(p.el("tt-gallery-msg").textContent, "mine is running, with a clock of 12000000 Hz" + WATCH);
  assert.equal(p.el("tt-gallery-msg").all("a")[0].href, "#tt-camera", "the camera is far above the designs");
  const none = await designsPage(ONE);
  await none.submit();
  assert.deepEqual(none.sent[1], ["/api/board/fpga-1/designs/mine/enable", {}], "the board clocks it at 100 Hz, as the page says");
  assert.equal(none.el("tt-gallery-msg").textContent, "mine is running" + WATCH);
});

const LISTED = [
  { name: "tt_um_a", title: "Counter", source: "demo", author: "us", description: "counts", clock_hz: 10 },
  { name: "tt_um_crc32", title: "", source: "upload", author: "", description: "", clock_hz: null },
  { name: "ttsky26a_x", title: "", source: "library", author: "", description: "", clock_hz: null },
];
const titles = (list) => list.children.map((li) => li.all("h4").map((h) => h.text)[0] || li.text);

test("visitors' uploads stand apart from the ready-made designs", async () => {
  const p = await designsPage({ enabled: "tt_um_crc32", designs: LISTED });
  assert.deepEqual(titles(p.el("tt-gallery-list")), ["Counter"]);
  assert.deepEqual(titles(p.el("tt-upload-list")), ["tt_um_crc32"]);
  const [upload] = p.el("tt-upload-list").children;
  assert.equal(upload.all("button")[0].text, "Running");
  assert.equal(upload.all("p")[0].hidden, true, "an upload has no description");
  assert.equal(p.el("tt-running").hidden, true, "the list itself shows what runs");
  const none = await designsPage({ enabled: "tt_um_a", designs: LISTED.slice(0, 1) });
  assert.deepEqual(titles(none.el("tt-upload-list")), ["No uploads on this board now."]);
});

test("a card says what the camera will show, when the Pi says it", async () => {
  const camera = "A digit counts <b>0 to 9</b>.";
  const p = await designsPage({ enabled: null, designs: [
    { ...LISTED[0], camera }, { ...LISTED[0], name: "older" }, { ...LISTED[1], camera: "" }] });
  const lines = (id) => p.el(id).children.map((li) => { const [, line] = li.all("p"); return [line.text, line.hidden]; });
  assert.deepEqual(lines("tt-gallery-list"), [["On the camera: " + camera, false], ["", true]], "as text; none from an older Pi");
  assert.deepEqual(lines("tt-upload-list"), [["", true]]);
});

test("what runs and is in no list is said", async () => {
  const shown = async (enabled) => {
    const { hidden, text } = (await designsPage({ enabled, designs: LISTED })).el("tt-running");
    return [hidden, text];
  };
  const [hidden, idle] = await shown("idle_display");
  assert.equal(hidden, false);
  assert.match(idle, /^Running now: the idle display, a moving pattern/);
  assert.deepEqual(await shown("tt_um_gone"), [false, "Running now: tt_um_gone, which is not in the lists below."]);
  assert.deepEqual(await shown(null), [false, "Press Run on a design to start it."]);
  assert.equal((await shown("ttsky26a_x"))[0], true, "a running library design has its card");
});

test("after a restart the boot check's pattern runs under no design's name, and the Pi's status says so", async () => {
  const line = async (enabled, status) => (await designsPage({ enabled, designs: LISTED }, {}, null, {}, status)).el("tt-running").text;
  const idle = (state) => ({ reachable: true, board: { present: true }, idle_display: { state } });
  assert.match(await line(null, idle("loaded")), /^Running now: the idle display/);
  for (const status of [idle("in use"), idle("left: the SDK is not running"), { reachable: true }, { reachable: false }]) {
    assert.equal(await line(null, status), "Press Run on a design to start it.");
  }
  assert.match(await line("tt_um_gone", idle("loaded")), /tt_um_gone/, "a name the Pi gives is the newer word");
});

test("Reset video says what it did", () => {
  const p = page(() => null);
  // the player is given its source again, video.js's set-source path, which starts a live stream at its live edge;
  // load() is not that path and left a paused player's old playhead (site issue 333)
  const sources = [{ src: "https://site.example/live/pi-sw2-p35.m3u8", type: "application/x-mpegURL" }];
  const calls = [];
  const player = { load() { calls.push("load"); }, src(given) { calls.push(given === sources ? "src" : "src, other"); },
                   currentSources: () => sources };
  const reset = (video) => { p.elements["tt-video"] = video; p.reset(); return p.last(); };
  assert.equal(reset({ player }), "The video starts again: the picture is back in a few seconds if the camera sends one.");
  assert.deepEqual(calls, ["src"]);
  assert.match(reset(null), /has not started/);
  const restarted = [];
  p.window.whepLive = { restart: (...what) => restarted.push(what) > 0 };
  assert.match(reset(null), /^The video starts again/, "the live view is the picture a visitor sees");
  assert.deepEqual(restarted, [["tt-video", true]]);
  calls.length = 0;
  reset({ player });
  assert.deepEqual(calls, [], "a live view that had a picture brings it back itself: the player is left to it");
});

test("a load holds the Run buttons of both lists", async () => {
  const p = await designsPage({ enabled: null, designs: LISTED });
  const buttons = ["tt-gallery-list", "tt-upload-list"].map((id) => p.el(id).all("button")[0]);
  const load = buttons[0].onclick();
  assert.deepEqual(buttons.map((button) => button.disabled), [true, true]);
  await load;
  assert.deepEqual(p.sent, [["/api/board/fpga-1/designs/tt_um_a/enable", { clock_hz: 10 }], "designs"]);
});

test("an upload the Pi keeps and the board does not load is listed, and the form keeps what was typed", async () => {
  const refused = () => ({ ok: false, status: 409, json: async () => ({ error: "another task is running", detail: "" }) });
  const dead = () => { throw new Error("no network"); };
  const late = () => ({ ok: false, status: 504, json: async () => ({ error: "the load ran out of time; try again", detail: "" }) });
  for (const [refusal, why] of [
    [refused, "another task is running"],
    [dead, "Could not reach the Pi: Error: no network"],
    [late, "the load ran out of time; try again. It may be loaded all the same: the list shows what runs."],
  ]) {
    const p = await designsPage(ONE, {}, refusal);
    await p.submit();
    assert.equal(p.sent.at(-1), "designs", "the lists are read again");
    assert.equal(p.el("tt-gallery-msg").textContent, "Uploaded mine, but it could not be loaded: " + why);
    assert.match(p.el("tt-gallery-msg").className, /error/);
    assert.equal(p.form.resets, 0);
  }
  const run = await designsPage(ONE, {}, refused);
  await run.el("tt-gallery-list").all("button")[0].onclick();
  assert.equal(run.el("tt-gallery-msg").textContent, "another task is running", "a Run is no upload");
});

test("no list is named as the place to look when it cannot be read either, or when it cannot tell", async () => {
  const late = () => ({ ok: false, status: 502, json: async () => ({ error: "Pi unreachable", detail: "" }) });
  const unreadable = ", and the list of designs could not be read either. Load this page again to see what the board has.";
  const gone = { designs: [], enabled: null, goneAfter: true };
  const upload = await designsPage(gone, {}, null, {}, null, late);
  await upload.submit();
  assert.equal(upload.el("tt-gallery-msg").textContent, "Pi unreachable" + unreadable);
  const run = await designsPage(gone, {}, late);
  await run.submit();
  assert.equal(run.el("tt-gallery-msg").textContent, "Uploaded mine, but it could not be loaded: Pi unreachable" + unreadable);
  const twice = await designsPage({ designs: [{ name: "mine", source: "upload" }], enabled: null }, {}, null, {}, null, late);
  await twice.submit();
  assert.equal(twice.el("tt-gallery-msg").textContent,
    "Pi unreachable. The board may have this file or the older one of the same name: upload it again to be sure.");
});

test("after an upload that failed the lists are read again: the file may be on the Pi", async () => {
  const perhaps = ". The file may have arrived all the same: it is in the list of uploads then.";
  for (const [answer, says] of [
    [() => ({ ok: false, status: 400, json: async () => ({ error: "bad name", detail: "" }) }), "bad name"],
    [() => ({ ok: false, status: 502, json: async () => ({ error: "Pi unreachable", detail: "timed out" }) }), "Pi unreachable — timed out" + perhaps],
    [() => { throw new Error("no network"); }, "Upload failed: Error: no network" + perhaps],
  ]) {
    const p = await designsPage(ONE, {}, null, {}, null, answer);
    await p.submit();
    assert.deepEqual(p.sent, [["/api/board/fpga-1/bitstream", ["name", "file"]], "designs"], "read again, and nothing is run");
    assert.equal(p.el("tt-gallery-msg").textContent, says);
    assert.match(p.el("tt-gallery-msg").className, /error/);
    assert.equal(p.form.resets, 0);
  }
});

test("an upload that runs is not called a failure when the Commander cannot read its list again", async () => {
  const ttCommander = { refreshDesigns: async () => { throw new Error("HTTP 504"); } };
  const p = await designsPage(ONE, {}, null, { ttCommander });
  await p.submit();
  assert.equal(p.el("tt-gallery-msg").textContent, "mine is running" + WATCH);
  assert.equal(p.form.resets, 1);
  assert.match(p.el("tt-log").value, /HTTP 504/);
});
