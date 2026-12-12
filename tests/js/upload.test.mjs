// Behaviour tests for pibup/static/js/upload.js, run with `node --test`: the script in a vm context with just the
// parts of the form it touches.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const SCRIPT = join(here, "..", "..", "pibup", "src", "pibup", "static", "js", "upload.js");
const JSON_TYPE = "application/json";

// `respond`: what the site answers, {status, statusText, type, json}, or an Error for a connection that breaks
function loadForm(respond, file = { name: "top.bit", size: 2192012 }) {
    const link = { cloneNode: () => "[How to load it]" };
    const answer = {
        textContent: "", className: "", appended: [], setAttribute() {}, append(...nodes) { this.appended.push(...nodes); },
    };
    const button = { disabled: false };
    const form = {
        action: "/pibup/upload?host=pi-sw2-p9", dataset: { maxMb: "64" },
        querySelector: (selector) => (selector === "input[type=submit]" ? button : { files: [file] }),
        querySelectorAll: () => [link],
        addEventListener: (name, handler) => { form.submit = handler; },
    };
    const page = { answer, button, fetches: [], heldWhileSending: null, prevented: false };
    const context = vm.createContext({
        document: { getElementById: (id) => ({ "upform": form, "upload-answer": answer })[id] },
        FormData: class { constructor(of) { this.of = of; } },
        console: { error() {} },
        Number, Error,
        fetch: async (url, init) => {
            page.fetches.push({ url, accept: init.headers.Accept, method: init.method, whole: init.body.of === form });
            page.heldWhileSending = button.disabled;
            if (respond instanceof Error) throw respond;
            return {
                ok: respond.status === 200, status: respond.status, statusText: respond.statusText ?? "",
                headers: { get: () => respond.type ?? JSON_TYPE }, json: async () => respond.json,
            };
        },
    });
    vm.runInContext(readFileSync(SCRIPT, "utf8"), context, { filename: SCRIPT });
    page.submit = () => form.submit({ preventDefault() { page.prevented = true; } });
    return page;
}

test("the file goes without leaving the page, and the answer says where it is and where it is not", async () => {
    const page = loadForm({ status: 200, json: { host: "pi-sw2-p9", file: "top.bit", size: 2192012 } });
    await page.submit();
    assert.ok(page.prevented);
    assert.deepEqual(page.fetches, [
        { url: "/pibup/upload?host=pi-sw2-p9", accept: JSON_TYPE, method: "POST", whole: true },
    ]);
    assert.equal(page.heldWhileSending, true);
    assert.equal(page.button.disabled, false);
    assert.match(page.answer.textContent, /top\.bit \(2\.1 MB\) is on the board's Raspberry Pi now, in Uploads/);
    assert.match(page.answer.textContent, /not in the FPGA yet/);
    assert.ok(page.answer.appended.includes("[How to load it]"));
    assert.equal(page.answer.className, "");
});

for (const [what, respond, words] of [
    ["the site's own words", { status: 502, json: { error: "pi-sw2-p9 did not answer, so nothing was uploaded." } },
        "Upload failed. pi-sw2-p9 did not answer, so nothing was uploaded."],
    ["the web server's status when it answers itself", { status: 413, statusText: "Request Entity Too Large",
        type: "text/html" }, "Upload failed. The site answered 413 Request Entity Too Large."],
    ["a connection that breaks", new TypeError("Failed to fetch"),
        "Upload failed. The connection to the site broke before it answered."],
]) {
    test(`a failure shows ${what}, and the button comes back`, async () => {
        const page = loadForm(respond);
        await page.submit();
        assert.equal(page.answer.textContent, words);
        assert.equal(page.answer.className, "upload-error");
        assert.equal(page.button.disabled, false);
        assert.deepEqual(page.answer.appended, []);
    });
}

test("a file over the limit is refused with the limit, and not sent", async () => {
    const page = loadForm({ status: 200 }, { name: "big.img", size: 65 * 1024 * 1024 });
    await page.submit();
    assert.equal(page.answer.textContent, "Upload failed. big.img is 65.0 MB, and at most 64 MB can be uploaded.");
    assert.deepEqual(page.fetches, []);
});
