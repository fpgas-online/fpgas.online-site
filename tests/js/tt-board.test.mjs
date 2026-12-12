// Behaviour tests for ttsite's board.js: the Ping button, the status pill, the status log, the power button, the shell's tab. Run with `node --test`; the page is a small fake.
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
