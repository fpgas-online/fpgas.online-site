// Behaviour tests for ttsite's board.js: the Ping button. Run with `node --test`; the page is a small fake.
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
