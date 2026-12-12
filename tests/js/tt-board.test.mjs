// Behaviour tests for ttsite's board.js: the Ping button, the status pill, the status log's connection. Run with `node --test`; the page is a small fake.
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
    "tt-ping": { dataset: { host: "pi-sw2-p35" }, disabled: false },
  };
  const asked = [];
  const document = { readyState: "complete", cookie: "", addEventListener() {}, getElementById: (id) => elements[id] || null };
  const fetch = async (url, options) => {
    asked.push([url, options.method, elements["tt-ping"].disabled]);
    return answer();
  };
  vm.runInNewContext(SOURCE, { document, fetch, window: {}, location: {}, console, setInterval() {}, setTimeout() {}, confirm: () => true });
  return { asked, button: elements["tt-ping"], log: () => elements["tt-log"].value };
}

test("Ping asks for the board's Pi once at a time and says so in the log", async () => {
  const p = page(() => ({ ok: true }));
  await p.button.onclick();
  assert.deepEqual(p.asked, [["/pistat/ping/pi-sw2-p35", "POST", true]], "the button is off while it runs");
  assert.equal(p.button.disabled, false);
  assert.match(p.log(), /UTC: ping requested\n$/);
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
