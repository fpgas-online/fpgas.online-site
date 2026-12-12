// The live view (pibfpgas static/js/whep-live.js): it starts again when a page asks for it. Run with `node --test`;
// the page and the reader are small fakes.
import { readFileSync } from "node:fs";
import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";

const SOURCE = readFileSync(new URL("../../pibfpgas/src/pibfpgas/static/js/whep-live.js", import.meta.url), "utf8");

// a board page with one HLS player and its live view; `readers` are the WebRTC readers made so far
function page() {
  const readers = [];
  const element = () => {
    const classes = new Set();
    const heard = {};
    return {
      style: {}, dataset: {}, hidden: false, children: [], closest: () => null,
      appendChild(child) { this.children.push(child); },
      addEventListener(name, f) { heard[name] = f; },
      click() { heard.click(); },
      play: () => Promise.resolve(),
      classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), contains: (c) => classes.has(c) },
    };
  };
  const hls = Object.assign(element(), { id: "video-player7", parentElement: element() });
  const wrap = Object.assign(element(), { dataset: { hlsId: "video-player7", whepUrl: "/cam/pi/whep" } });
  const window = { location: { href: "https://example.test/fpgas/pi.html" }, addEventListener() {} };
  vm.runInNewContext(SOURCE, {
    window, URL, getComputedStyle: () => ({ position: "relative" }),
    document: {
      readyState: "complete", head: element(), createElement: element,
      getElementById: (id) => (id === hls.id ? hls : null), querySelectorAll: () => [wrap],
    },
    MediaMTXWebRTCReader: class {
      constructor(conf) { Object.assign(this, { conf, closed: false }); readers.push(this); }
      close() { this.closed = true; }
    },
  });
  const track = (reader, name) => reader.conf.onTrack({ receiver: {}, streams: [name] });
  return { readers, track, hls, window, video: wrap.children[0], rewind: wrap.children[1], live: () => wrap.classList.contains("whep-active") };
}

test("a live view that gave up is started again by the page", () => {
  const p = page();
  p.track(p.readers[0], "before");
  for (let i = 0; i < 10; i++) p.readers[0].conf.onError();
  assert.deepEqual([p.live(), p.readers[0].closed], [false, true], "the board was away for too long");
  assert.equal(p.window.whepLive.restart("video-player7"), true);
  assert.equal(p.readers.length, 2);
  p.track(p.readers[1], "after");
  assert.deepEqual([p.live(), p.video.srcObject, p.hls.style.display], [true, "after", "none"]);
});

test("a frozen live picture is replaced, and the old reader says nothing any more", () => {
  const p = page();
  p.track(p.readers[0], "frozen");
  p.window.whepLive.restart("video-player7");
  assert.deepEqual([p.readers[0].closed, p.live()], [true, false], "the other player until there is a new picture");
  p.track(p.readers[1], "new");
  p.readers[0].conf.onError();
  p.track(p.readers[0], "frozen");
  assert.deepEqual([p.live(), p.video.srcObject], [true, "new"]);
});

test("after a rewind the button leads back to the live picture", () => {
  const p = page();
  p.track(p.readers[0], "a");
  p.rewind.click();
  assert.equal(p.live(), false);
  p.window.whepLive.restart("video-player7");
  p.track(p.readers[1], "b");
  assert.equal(p.live(), true);
});

test("a board that is back leaves a visitor in the rewind", () => {
  const p = page();
  p.track(p.readers[0], "a");
  p.rewind.click();
  p.window.whepLive.restart("video-player7", false);
  p.track(p.readers[1], "b");
  assert.equal(p.live(), false);
});

test("a page without a live view, or one that never had a picture, is told so", () => {
  const p = page();
  assert.equal(p.window.whepLive.restart("video-player8"), false);
  assert.equal(p.window.whepLive.restart("video-player7"), false);
  assert.equal(p.readers.length, 2, "and it tries again all the same");
});
