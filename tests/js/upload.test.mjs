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
    const next = { content: { cloneNode: () => "[How to load it]" } };
    const answer = {
        textContent: "", className: "", appended: [], setAttribute() {}, append(...nodes) { this.appended.push(...nodes); },
    };
    const button = {
        attributes: {}, setAttribute(name, value) { this.attributes[name] = value; },
        removeAttribute(name) { delete this.attributes[name]; },
    };
    const form = {
        action: "/pibup/upload?host=pi-sw2-p9", dataset: { maxMb: "64" },
        querySelector: (selector) => (selector === "input[type=submit]" ? button : { files: [file] }),
        addEventListener: (name, handler) => { form.submit = handler; },
    };
    const page = { answer, button, fetches: [], heldWhileSending: null, prevented: false };
    const context = vm.createContext({
        document: { getElementById: (id) => ({ "upform": form, "upload-answer": answer, "upload-next": next })[id] },
        FormData: class { constructor(of) { this.of = of; } },
        console: { error() {} },
        Number, Error,
        fetch: async (url, init) => {
            page.fetches.push({ url, accept: init.headers.Accept, method: init.method, whole: init.body.of === form });
            page.heldWhileSending = button.attributes["aria-disabled"];
            if (page.meanwhile) await page.meanwhile();
            if (respond instanceof Error) throw respond;
            return {
                ok: respond.status === 200, status: respond.status, statusText: respond.statusText ?? "",
                headers: { get: () => respond.type ?? JSON_TYPE }, json: async () => respond.json ?? JSON.parse("{"),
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
    assert.equal(page.heldWhileSending, "true");
    assert.deepEqual(page.button.attributes, {});
    assert.ok(!("disabled" in page.button));  // it would lose the keyboard's focus
    assert.match(page.answer.textContent, /top\.bit \(2\.1 MB\) is on the board's Raspberry Pi now, in Uploads/);
    assert.match(page.answer.textContent, /not in the FPGA yet/);
    assert.ok(page.answer.appended.includes("[How to load it]"));
    assert.equal(page.answer.className, "");
});

for (const [what, respond, words] of [
    ["the site's own words", { status: 502, json: { error: "The board did not answer, so nothing was uploaded." } },
        "Upload failed. The board did not answer, so nothing was uploaded."],
    ["the web server's status when it answers itself", { status: 413, statusText: "Request Entity Too Large",
        type: "text/html" }, "Upload failed. The site answered 413 Request Entity Too Large. The file is too large."],
    ["what to do when the page is too old to send", { status: 403, statusText: "Forbidden", type: "text/html" },
        "Upload failed. The site answered 403 Forbidden. Reload this page and try again."],
    ["the status when the site gives no words", { status: 500, statusText: "Internal Server Error", json: {} },
        "Upload failed. The site answered 500 Internal Server Error."],
    ["an answer that cannot be read, where the file may be there", { status: 200 },
        "Upload failed. The answer of the site cannot be read. The file may not have arrived whole: upload it again."],
    ["a connection that breaks", new TypeError("Failed to fetch"),
        "Upload failed. The connection to the site broke before it answered. "
        + "The file may not have arrived whole: upload it again."],
]) {
    test(`a failure shows ${what}, and the button comes back`, async () => {
        const page = loadForm(respond);
        await page.submit();
        assert.equal(page.answer.textContent, words);
        assert.equal(page.answer.className, "upload-error");
        assert.deepEqual(page.button.attributes, {});
        assert.deepEqual(page.answer.appended, []);
    });
}

for (const [size, shown] of [[65 * 1024 * 1024, "65.0"], [64 * 1024 * 1024, "64.0"]]) {  // the form's own bytes count
    test(`a file of ${shown} MB is refused with the limit, and not sent`, async () => {
        const page = loadForm({ status: 200 }, { name: "big.img", size });
        await page.submit();
        assert.equal(page.answer.textContent,
            `Upload failed. big.img is ${shown} MB, and a file has to be smaller than 64 MB.`);
        assert.deepEqual(page.fetches, []);
    });
}

test("pressing the button again while a file goes sends nothing more", async () => {
    const page = loadForm({ status: 200, json: { host: "pi9", file: "top.bit", size: 1 } });
    page.meanwhile = () => { page.meanwhile = null; return page.submit(); };
    await page.submit();
    assert.equal(page.fetches.length, 1);
});
