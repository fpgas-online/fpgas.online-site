// Behaviour tests for pibfpgas/static/js/camera-shape.js, run with `node --test`.
//
// The script is loaded into a vm context with a small document: one .camera
// box holding the video.js <video> and whep-live.js's live <video>. Media
// events do not bubble, so the tests deliver them as a browser does, to the
// box's capture-phase listeners with the <video> as the target.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const SCRIPT = join(here, "..", "..", "pibfpgas", "src", "pibfpgas", "static", "js", "camera-shape.js");

function page({ readyState = "interactive" } = {}) {
    const box = { style: {}, listeners: [], addEventListener(type, fn, capture) { this.listeners.push({ type, fn, capture }); } };
    const video = (w, h) => ({ tagName: "VIDEO", videoWidth: w, videoHeight: h, closest: (sel) => (sel === ".camera" ? box : null) });
    const docListeners = {};
    const document = {
        readyState,
        querySelectorAll: (sel) => (sel === ".camera" ? [box] : []),
        addEventListener: (type, fn) => { docListeners[type] = fn; },
    };
    vm.runInNewContext(readFileSync(SCRIPT, "utf8"), { document });
    const fire = (type, target) => {
        for (const l of box.listeners) if (l.type === type) l.fn({ type, target });
    };
    return { box, video, fire, docListeners };
}

test("the box listens in the capture phase, because media events do not bubble", () => {
    const { box } = page();
    const types = box.listeners.map((l) => l.type).sort();
    assert.deepEqual(types, ["loadedmetadata", "resize"]);
    assert.ok(box.listeners.every((l) => l.capture === true));
});

test("the box takes the shape of the picture its player learns", () => {
    const { box, video, fire } = page();
    fire("loadedmetadata", video(640, 540));
    assert.equal(box.style.aspectRatio, "640 / 540");
    fire("resize", video(1920, 1080));  // a camera that sends another shape
    assert.equal(box.style.aspectRatio, "1920 / 1080");
});

test("a player that does not know its size yet leaves the page's 32:27", () => {
    const { box, video, fire } = page();
    fire("loadedmetadata", video(0, 0));
    fire("resize", { tagName: "DIV", videoWidth: 4, videoHeight: 3, closest: () => box });
    assert.equal(box.style.aspectRatio, undefined);
});

test("a page still loading is set up when its DOM is parsed", () => {
    const { box, docListeners } = page({ readyState: "loading" });
    assert.equal(box.listeners.length, 0);
    docListeners.DOMContentLoaded();
    assert.equal(box.listeners.length, 2);
});
