// Reset on the page of a board that is not offered (pibfpgas static/js/away.js). Run with `node --test`.
import { readFileSync } from "node:fs";
import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";

const SOURCE = readFileSync(new URL("../../pibfpgas/src/pibfpgas/static/js/away.js", import.meta.url), "utf8");
const CUT = { ok: true, status: 200, json: async () => ({ 46: ["off", "on"] }) };

// `toggle`: the site's answer to the reset; `pages`: to each look at the board's page: a state, null for a page
// without a Reset, a status, or an error
function page(toggle, pages = [], data = {}) {
  let click, look, now = 0;
  const asked = [], location = { href: "" };
  const button = {
    disabled: false, addEventListener: (_, f) => { click = f; },
    dataset: { port: "46", switch: "2", page: "/fpgas/pi-sw2-p46.html", state: "gone", again: "30", ...data },
  };
  const answer = { textContent: "" };
  const p = { asked, location, button, confirms: true, said: () => answer.textContent, press: () => click(), ticks: 0 };
  vm.runInNewContext(SOURCE, {
    AbortSignal, document: { getElementById: (id) => ({ "away-reset": button, "away-answer": answer })[id] },
    confirm: () => p.confirms, console: { error() {} }, location, Date: { now: () => now },
    setInterval: (f, ms) => { assert.equal(ms, 30000); look = f; return 1; },
    clearInterval: () => { look = null; },
    DOMParser: class { parseFromString(state) { return { getElementById: () => state && { dataset: { state } } }; } },
    fetch: async (url, options) => {
      if (url === "/snmp/toggle") { asked.push(JSON.parse(options.body)); if (toggle instanceof Error) throw toggle; return toggle; }
      assert.equal(url, "/fpgas/pi-sw2-p46.html");
      const next = await pages.shift();
      if (next instanceof Error) throw next;
      const status = typeof next === "number" ? next : 404;
      return { ok: status === 200, status, text: async () => next };
    },
  });
  p.look = async (ms = 30000) => { now += ms; await look(); };
  p.looking = () => Boolean(look);
  return p;
}

test("after a reset the page waits until the board's page says something else, and opens it", async () => {
  const p = page(CUT, ["gone", new Error("no network"), 502, "restarting"]);
  await p.press();
  assert.deepEqual(p.asked, [{ port: 46, switch: 2 }]);
  assert.match(p.said(), /about five minutes/);
  assert.equal(p.button.disabled, true);
  for (let i = 0; i < 3; i++) await p.look();
  assert.equal(p.location.href, "");
  await p.look();
  assert.deepEqual([p.location.href, p.looking()], ["/fpgas/pi-sw2-p46.html", false]);
});

test("a board that is offered, or whose page has no Reset any more, is opened", async () => {
  for (const next of [200, null]) {
    const p = page(CUT, [next]);
    await p.press();
    await p.look();
    assert.equal(p.location.href, "/fpgas/pi-sw2-p46.html");
  }
});

test("a board that does not come back is said so after a quarter of an hour", async () => {
  const p = page(CUT, ["gone", "gone"]);
  await p.press();
  await p.look();
  await p.look(15 * 60 * 1000);
  assert.match(p.said(), /has not come back/);
  assert.deepEqual([p.button.disabled, p.looking(), p.location.href], [false, false, ""]);
});

test("a reset that was not done says why, and can be pressed again", async () => {
  const refused = (status, error) => ({ ok: false, status, json: async () => ({ error }) });
  for (const [toggle, said] of [
    [refused(502, "switch: no answer"), /^The reset did not work: switch: no answer$/],
    [{ ok: false, status: 500, json: async () => null }, /^The reset did not work: null$/],
    [{ ok: false, status: 500, json: async () => ({}) }, /^The reset did not work: \{\}$/],
    [{ ...CUT, json: async () => ({ 46: ["on", "on"] }) }, /the switch did not cut the power/],
    [new Error("no network"), /may or may not have been cut/],
  ]) {
    const p = page(toggle);
    await p.press();
    assert.match(p.said(), said);
    assert.deepEqual([p.button.disabled, p.looking()], [false, false]);
  }
});

test("an answer that says neither a cut nor a restore says so, waits for nothing, and can be pressed again", async () => {
  for (const answer of [{ 46: ["off", null] }, { 46: ["off", "off"] }, { 46: [null, "pending"] }, { 46: ["off"] }, { 46: ["off", "pending", "x"] }, { 46: ["off", "on", "x"] },
                        { 46: "off" }, {}, [], null, 7]) {
    const p = page({ ...CUT, json: async () => answer }, ["restarting"]);
    await p.press();
    assert.match(p.said(), /^Not known whether the power was cut: the site's answer was .*\. Press Reset again only if/,
      JSON.stringify(answer));
    assert.doesNotMatch(p.said(), /power (is|was) cut[,.]|restored/);
    assert.deepEqual([p.button.disabled, p.looking()], [false, false], JSON.stringify(answer));
  }
});

test("an answer cut and restored says so, and waits for the board", async () => {
  const p = page(CUT, ["restarting"]);
  await p.press();
  assert.match(p.said(), /^The power was cut and restored\. If that helps/);
  assert.equal(p.button.disabled, true);
});

test("after somebody else's reset the page waits, and offers no second one into the start", async () => {
  const p = page({ ok: false, status: 429, json: async () => ({ error: "switch 2 port 46 was switched a moment ago" }) }, ["restarting"]);
  await p.press();
  assert.match(p.said(), /^Somebody reset this board a moment ago/);
  assert.equal(p.button.disabled, true);
  await p.look();
  assert.equal(p.location.href, "/fpgas/pi-sw2-p46.html");
});

test("a reset whose power comes back by itself says the power is cut, and waits for the board", async () => {
  const p = page({ ...CUT, json: async () => ({ 46: ["off", "pending"] }) }, ["restarting"]);
  await p.press();
  assert.match(p.said(), /^The power is cut, and comes back on by itself in a few seconds\. If that helps, the board is back in about five minutes/);
  assert.equal(p.button.disabled, true);
  await p.look();
  assert.equal(p.location.href, "/fpgas/pi-sw2-p46.html");
});

test("a reset refused while another is being made waits too", async () => {
  const p = page({ ok: false, status: 429, json: async () => ({ error: "switch 2 port 46 is being switched", reason: "locked" }) }, ["restarting"]);
  await p.press();
  assert.match(p.said(), /^Somebody reset this board a moment ago/);
  assert.equal(p.button.disabled, true);
});

test("one look at a time", async () => {
  let answer;
  const p = page(CUT, [new Promise((resolve) => { answer = resolve; }), 200]);
  await p.press();
  const first = p.look();
  await p.look();
  assert.equal(p.location.href, "", "the second look was not made while the first had no answer");
  answer("gone");
  await first;
  await p.look();
  assert.equal(p.location.href, "/fpgas/pi-sw2-p46.html");
});

test("nothing is sent without a yes, and a flat site has no switch to name", async () => {
  const p = page(CUT, [], { port: "9", switch: "" });
  p.confirms = false;
  await p.press();
  assert.deepEqual([p.asked, p.said()], [[], ""]);
  p.confirms = true;
  await p.press();
  assert.deepEqual(p.asked, [{ port: 9 }]);
});
