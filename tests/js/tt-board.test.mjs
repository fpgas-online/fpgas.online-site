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
  };
  const asked = [];
  const document = { readyState: "complete", cookie: "", addEventListener() {}, getElementById: (id) => elements[id] || null };
  const fetch = async (url, options) => {
    asked.push([url, options.method, elements["tt-ping"].disabled]);
    return answer();
  };
  vm.runInNewContext(SOURCE, { document, fetch, window: {}, location: {}, console, setInterval() {}, setTimeout() {}, confirm: () => true });
  return { asked, button: elements["tt-ping"], log: () => elements["tt-log"].value, last: () => elements["tt-last"].textContent };
}

test("Ping asks for the board's Pi once at a time and says so in the log", async () => {
  const p = page(() => ({ ok: true }));
  await p.button.onclick();
  assert.deepEqual(p.asked, [["/pistat/ping/pi-sw2-p35", "POST", true]], "the button is off while it runs");
  assert.equal(p.button.disabled, false);
  assert.match(p.log(), /UTC: ping requested\n$/);
  assert.equal(p.last() + "\n", p.log(), "the log's last line stands beside the buttons too");
});

test("a refusal and a dead connection are said in the log, and the button comes back", async () => {
  const refused = page(() => ({ ok: false, status: 404 }));
  await refused.button.onclick();
  assert.match(refused.log(), /ping refused \(HTTP 404\)/);
  const dead = page(() => { throw new Error("no network"); });
  await dead.button.onclick();
  assert.match(dead.log(), /ping: failed: Error: no network/);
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
  vm.runInNewContext(SOURCE, { document, WebSocket, window: {}, location: { protocol: "https:", host: "tt" }, console, setInterval() {}, setTimeout() {} });
  return { elements, frames: elements["tt-shell"].frames, raw: (data) => sockets[0].onmessage({ data }), says: (data) => sockets[0].onmessage({ data: JSON.stringify(data) }) };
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
  p.raw("<html>502</html>");
  assert.match(p.elements["tt-log"].value, /UTC: <html>502<\/html>\n$/);
  assert.match(p.elements["tt-log"].value, /ssh is up\n.*visitor: ssh-up\n/);
});

// the page of a board whose Pi is on a switch port, with the power button; `answer` is the site's to /snmp/toggle
async function powerCycled(answer) {
  const elements = {
    "ttsite-board": { dataset: { port: "35", switch: "2" } },
    "tt-log": { value: "", scrollTop: 0, scrollHeight: 0 },
    "tt-last": { textContent: "" },
    "tt-power": {},
  };
  const document = { readyState: "complete", cookie: "", addEventListener() {}, getElementById: (id) => elements[id] || null };
  vm.runInNewContext(SOURCE, { document, fetch: async () => answer, window: {}, location: {}, console, setInterval() {}, setTimeout() {}, confirm: () => true });
  await elements["tt-power"].onclick();
  return { log: elements["tt-log"].value, last: elements["tt-last"].textContent };
}

test("a power cycle says that the board is away for a while, in the log and beside the button", async () => {
  const p = await powerCycled({ ok: true });
  // "power-cycle: done" is what the user docs say the log shows (fpgas.online-docs user/boards/reset.md)
  assert.match(p.log, /UTC: power-cycle: done\. The power was cut and restored; the board should be back in about two minutes\.\n$/);
  assert.match(p.last, /UTC: power-cycle: done\. .*about two minutes\.$/);
});

test("a refused power cycle says why beside the button", async () => {
  const p = await powerCycled({ ok: false, status: 429, json: async () => ({ error: "switched a moment ago" }) });
  assert.match(p.last, /UTC: power-cycle refused \(HTTP 429\): switched a moment ago$/);
});

// --- the designs and the upload

// as much of an element as board.js uses for the designs
class El {
  constructor(tag) { Object.assign(this, { tag, children: [], className: "", hidden: false, disabled: false, text: "" }); }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.children.push(node); }
  set innerHTML(html) { assert.equal(html, "", "the page builds its lists from elements"); this.children = []; }
  set textContent(text) { this.text = text; }
  get textContent() { return this.text + this.children.map((child) => child.textContent).join(" "); }
  all(tag) { return this.children.flatMap((child) => [...(child.tag === tag ? [child] : []), ...child.all(tag)]); }
  querySelectorAll(tag) { return this.all(tag); }
}

// an FPGA board's page; `designs` is the site's answer to /designs, `fields` what stands in the upload form,
// `refusal` the site's answer to a load, if it refuses it
async function designsPage(designs, fields = {}, refusal = null, window = {}) {
  const elements = Object.fromEntries(
    ["tt-gallery-list", "tt-upload-list", "tt-gallery-msg", "tt-running"].map((id) => [id, new El(id)]));
  const form = { elements: { name: { value: "mine" }, file: { files: [{ size: 104090 }] }, clock_hz: { value: "" }, ...fields }, resets: 0, reset() { this.resets++; } };
  Object.assign(elements, {
    "ttsite-board": { dataset: {} }, "tt-log": { value: "" }, "tt-last": {},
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
    if (url.endsWith("/designs")) { sent.push("designs"); return { ok: true, json: async () => designs }; }
    sent.push([url, options.body instanceof FormData ? options.body.keys : JSON.parse(options.body)]);
    if (refusal && url.endsWith("/enable")) return refusal();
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
  assert.equal(p.el("tt-gallery-msg").textContent, "mine is running, with a clock of 12000000 Hz");
  const none = await designsPage(ONE);
  await none.submit();
  assert.deepEqual(none.sent[1], ["/api/board/fpga-1/designs/mine/enable", {}], "the board clocks it at 100 Hz, as the page says");
  assert.equal(none.el("tt-gallery-msg").textContent, "mine is running");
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
  for (const [refusal, why] of [[refused, "another task is running"], [dead, "Could not reach the Pi: Error: no network"]]) {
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

test("an upload that runs is not called a failure when the Commander cannot read its list again", async () => {
  const ttCommander = { refreshDesigns: async () => { throw new Error("HTTP 504"); } };
  const p = await designsPage(ONE, {}, null, { ttCommander });
  await p.submit();
  assert.equal(p.el("tt-gallery-msg").textContent, "mine is running");
  assert.equal(p.form.resets, 1);
  assert.match(p.el("tt-log").value, /HTTP 504/);
});
