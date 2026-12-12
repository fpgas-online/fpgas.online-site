// Behaviour of the board page's "copy" buttons (pibfpgas/static/js/copy-command.js). Run by tests/test_copy_command.py.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const SCRIPT = new URL("../../pibfpgas/src/pibfpgas/static/js/copy-command.js", import.meta.url);

function load(commands, clipboard) {
    const buttons = [];
    const timers = [];
    const pres = commands.map((textContent) => ({
        textContent,
        insertAdjacentElement(where, el) { assert.equal(where, "afterend"); buttons.push(el); },
    }));
    const document = {
        readyState: "complete",
        querySelectorAll: (selector) => { assert.equal(selector, "pre.copy"); return pres; },
        createElement: () => ({ addEventListener(_type, fn) { this.click = fn; } }),
    };
    vm.runInNewContext(readFileSync(SCRIPT, "utf8"), {
        document, navigator: { clipboard }, clearTimeout() {}, setTimeout: (fn) => timers.push(fn),
    });
    return { buttons, timers };
}

const settled = () => new Promise((resolve) => setImmediate(resolve));

test("each command gets a button that copies that command", async () => {
    const copied = [];
    const { buttons, timers } = load(["ssh -4 a", " scp -4 b\n"], { writeText: async (t) => { copied.push(t); } });
    assert.deepEqual(buttons.map((b) => b.textContent), ["copy", "copy"]);
    buttons[1].click();
    await settled();
    assert.deepEqual(copied, ["scp -4 b"]);
    assert.deepEqual(buttons.map((b) => b.textContent), ["copy", "copied"]);
    timers.at(-1)();
    assert.equal(buttons[1].textContent, "copy");
});

test("a refused copy is said, not passed off as done", async () => {
    const { buttons } = load(["ssh"], { writeText: async () => { throw new Error("denied"); } });
    buttons[0].click();
    await settled();
    assert.match(buttons[0].textContent, /^not copied/);
});

test("no button where the browser has no clipboard", () => {
    assert.equal(load(["ssh"], undefined).buttons.length, 0);
});
