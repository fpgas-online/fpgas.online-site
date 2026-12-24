"use strict";

/*
 * WHEP live view with HLS rewind fallback.
 *
 * For every <div class="whep-live" data-whep-url="/cam/<host>/whep"
 * data-hls-id="<video element id>"> this builds a bare <video> fed by
 * MediaMTXWebRTCReader (mediamtx-reader.js) and swaps it with the existing
 * video.js HLS player:
 *
 *  - live (default): WHEP video visible (~0.3 s behind the camera), HLS
 *    player hidden and paused. A "rewind" button swaps to...
 *  - rewind: the video.js liveui player with its seekable DVR window
 *    (~5 s behind live). A "live" button swaps back.
 *
 * If WHEP never delivers a track (mediamtx not deployed, UDP+TCP media
 * port unreachable, codec unsupported) the HLS player simply stays -- the
 * reader keeps retrying in the background and promotes the live view when
 * it succeeds, unless the user explicitly chose rewind.
 *
 * A page starts the live view again with whepLive.restart(id of the HLS
 * player): after a visitor's button, and when the Pi reports that its camera
 * streams again, by when the reader may have given up.
 * The second then says toLive = false, which leaves a visitor in the rewind.
 *
 * When the camera goes (site issue 333): once the live view has had a picture,
 * a live view that delivers no new frame for STALL_MS, or whose connection
 * fails, or that a page restarts, is covered by "Camera reconnecting: no
 * picture since HH:MM:SS UTC" (the time of its last new frame); the page adds
 * the cause with whepLive.cut(id, "HH:MM:SS") when its status socket says the
 * power was cut, and only then. It never falls back to the second player as
 * it was: that player, paused behind the live view since the page opened,
 * would resume where it paused and play the old fragments of its 600 s window
 * as if live (at 6426bbe it replayed 19:01:02 to 19:01:40 after a cut at
 * 19:01:41). The second player is started afresh at its live edge
 * (player.src) and replaces the box only once its playlist grows; the box goes
 * when either view shows a picture that moves. A visitor's own rewind is left
 * as it is: the box covers only the live view the visitor asked for.
 *
 * The second player is only ever started with player.src(), video.js's
 * set-source path, which puts a live stream at its live edge: never play() on
 * a paused live player, which resumes where it paused.
 *
 * video.js must NOT front the WHEP MediaStream: its srcObject handling is
 * broken, hence the bare <video> (see fpgas.online-cam
 * docs/2026-08-31-low-latency-research.md).
 */

(function () {
  const CSS = `
    .whep-live { position: relative; display: none; }
    .whep-live.whep-active { display: block; }
    .whep-live video { display: block; width: 100%; height: 100%; background: #000; }
    .whep-btn { position: absolute; z-index: 10; top: 6px; right: 6px;
      padding: 2px 8px; font-size: 12px; cursor: pointer;
      background: rgba(0,0,0,.65); color: #fff; border: 1px solid #888;
      border-radius: 3px; }
    .whep-goto-live { position: absolute; z-index: 10; top: 6px; right: 6px; }
    .whep-gone { position: absolute; z-index: 5; inset: 0; box-sizing: border-box; display: flex;
      align-items: center; justify-content: center; padding: 8px; text-align: center;
      background: #222; color: #ddd; font: 16px sans-serif; }
  `;
  // A live view whose frame counter has not moved for this long has lost its picture: the camera sends 6 frames a
  // second by default (fpgas.online-cam gst-libcam.sh), the NeTV2 grabbers 10.
  const STALL_MS = 3000;
  const FRAME_CHECK_MS = 1000;
  // While the box is up, how often the second player's seekable end is read: two reads that differ mean its playlist
  // grows, so it is live; the gateway keeps a dead camera's last playlist, unchanged (site issue 333).
  const SECOND_CHECK_MS = 2000;
  const GROWN_S = 0.5;

  function utc(ms) {
    return new Date(ms).toISOString().slice(11, 19);
  }

  const views = new Map(); // id of the HLS player -> start its live view again
  const cuts = new Map(); // id of the HLS player -> say that the board's power was cut, at "HH:MM:SS" UTC

  function setup(wrap) {
    const hlsEl = document.getElementById(wrap.dataset.hlsId);
    // NB: a top-level `class` in a classic script is a lexical global,
    // not a window property, so probe with typeof.
    if (!hlsEl || typeof MediaMTXWebRTCReader === "undefined") return;
    // video.js replaces the <video> with a wrapping <div class="video-js">
    // once initialised; hide/show that container, whichever it is by now.
    const hlsBox = () => hlsEl.closest(".video-js") || hlsEl;
    const hlsPlayer = () =>
      (window.videojs && window.videojs.getPlayer && window.videojs.getPlayer(hlsEl.id)) || null;
    // the player's sources as the page wrote them (video.js gives its wrapper the <video>'s id and data-setup)
    function sources(p) {
      const el = document.getElementById(wrap.dataset.hlsId) || hlsEl;
      try {
        const given = JSON.parse(el.dataset.setup).sources;
        if (given && given[0] && given[0].src) return given;
      } catch (e) { /* no data-setup: video.js's own record */ }
      return p.currentSources ? p.currentSources() : null;
    }
    // The second player from its live edge: never play() on a paused live player, which resumes where it paused.
    function fresh(p) {
      const given = sources(p);
      if (given && given.length) p.src(given);
      const playing = p.play();
      if (playing && playing.catch) playing.catch(() => { /* autoplay refused: its Play button shows */ });
    }

    const video = document.createElement("video");
    video.muted = true;
    video.autoplay = true;
    video.playsInline = true;
    wrap.appendChild(video);

    const rewindBtn = document.createElement("button");
    rewindBtn.className = "whep-btn";
    rewindBtn.textContent = "\u23ea rewind";
    rewindBtn.title = "Switch to the buffered player (seekable, more delay)";
    wrap.appendChild(rewindBtn);

    const liveBtn = document.createElement("button");
    liveBtn.className = "whep-btn whep-goto-live";
    liveBtn.textContent = "\u26a1 live";
    liveBtn.title = "Switch to the low-latency live view";
    liveBtn.hidden = true;
    // needs a positioned ancestor over the video.js box
    const hlsParent = hlsBox().parentElement;
    if (hlsParent && getComputedStyle(hlsParent).position === "static") {
      hlsParent.style.position = "relative";
    }
    if (hlsParent) hlsParent.appendChild(liveBtn);

    let haveTrack = false;
    let everTrack = false;
    let wantLive = true; // user intent; rewind button flips it
    let frames = null; // the live view's frame counter at its last check, and when it last moved
    let movedAt = null;
    let moves = 0; // checks in a row at which the frame counter moved: a picture is back only after 2
    let gone = null; // while the live view has no picture: {box, since, cut, first, started, timer}
    // After a loss, the second player found live is the picture (site issue 333 review): the live view's failures do
    // not bring the box back while it plays; a new track of the live view is shown on trial, and the second player
    // comes back, from its live edge, if that track does not move for STALL_MS. A new power cut is a new loss.
    let onSecond = false;
    let pausedByUs = false; // the second player was paused behind the live view by this script, not by a visitor

    function show(live) {
      const p = hlsPlayer();
      if (live && haveTrack) {
        wrap.classList.add("whep-active");
        hlsBox().style.display = "none";
        liveBtn.hidden = true;
        if (p && !p.paused()) {
          p.pause(); // stop background segment fetches
          pausedByUs = true;
        }
        video.play().catch(() => {});
      } else {
        wrap.classList.remove("whep-active");
        hlsBox().style.display = "";
        liveBtn.hidden = !haveTrack; // only offer "live" if it works
        // the player this script paused starts again from its live edge; one a visitor paused stays paused
        if (p && p.paused() && pausedByUs) fresh(p);
        pausedByUs = false;
      }
    }

    // The live view's picture is gone: the box over it, the live view kept where the visitor wanted it, and the
    // second player tried afresh in the background. A cause only from the page (cut), and the box's words are given
    // to a screen reader once: a cause learned later is written with the live region off.
    function words() {
      return `Camera reconnecting: no picture since ${utc(gone.since)} UTC` +
        (gone.cut ? `; the board's power was cut at ${gone.cut} UTC` : "");
    }
    function lose(cut) {
      if (!everTrack || !wantLive) return;
      if (onSecond) {
        if (!cut) return; // the second player is the picture: the live view's failures change nothing
        onSecond = false;
      }
      if (gone) {
        if (cut && !gone.cut) {
          gone.cut = cut;
          gone.box.setAttribute("aria-live", "off");
          gone.box.textContent = words();
        }
        return;
      }
      // frames decoded before the box count for nothing: a picture is back only once the counter moves from here
      frames = haveTrack ? frameCount() : null;
      moves = 0;
      gone = { box: document.createElement("div"), since: movedAt === null ? Date.now() : movedAt,
               cut: cut || null, first: null, started: false, timer: null };
      // "no-picture" as no-picture.js's own box: the same element to a reader of the page (e2e-tests issue 104)
      gone.box.className = "no-picture whep-gone";
      gone.box.setAttribute("role", "status");
      gone.box.textContent = words();
      wrap.appendChild(gone.box);
      wrap.classList.add("whep-active");
      hlsBox().style.display = "none";
      liveBtn.hidden = true;
      second();
    }
    function found() {
      if (!gone) return;
      clearTimeout(gone.timer);
      gone.box.remove();
      gone = null;
    }
    // The second player behind the box: started afresh once video.js has set it up, then shown once its playlist
    // grows, at its live edge.
    function second() {
      if (!gone) return;
      gone.timer = null;
      const p = hlsPlayer();
      if (p && !gone.started) {
        gone.started = true;
        pausedByUs = false;
        fresh(p);
      } else if (p) {
        const range = p.seekable ? p.seekable() : null;
        const end = range && range.length ? range.end(range.length - 1) : null;
        if (end !== null && gone.first === null) {
          gone.first = end;
        } else if (end !== null && end > gone.first + GROWN_S) {
          found();
          onSecond = true;
          if (p.liveTracker && p.liveTracker.seekToLiveEdge) p.liveTracker.seekToLiveEdge();
          show(false);
          return;
        }
      }
      gone.timer = setTimeout(second, SECOND_CHECK_MS);
    }
    function frameCount() {
      const quality = video.getVideoPlaybackQuality ? video.getVideoPlaybackQuality() : null;
      return quality && typeof quality.totalVideoFrames === "number" ? quality.totalVideoFrames : video.currentTime;
    }
    // Every FRAME_CHECK_MS while the live view is what the visitor asked for and has its track: a frame counter that
    // has not moved for STALL_MS is a lost picture, and one that moves at 2 checks in a row is a picture back. A hidden
    // tab is not judged: a browser may stop decoding there.
    function check() {
      const now = Date.now();
      if (document.visibilityState === "hidden" || !haveTrack || !wantLive) {
        frames = null;
        moves = 0;
        if (document.visibilityState === "hidden") movedAt = now;
        return;
      }
      const count = frameCount();
      if (frames === null) {
        frames = count;
        if (movedAt === null) movedAt = now;
        return;
      }
      if (count !== frames) {
        frames = count;
        movedAt = now;
        moves += 1;
        if (moves >= 2 && gone) {
          found();
          show(true);
        } else if (moves >= 2 && onSecond) {
          onSecond = false; // the live view's new track moves: it is the picture again
          show(true);
        }
        return;
      }
      moves = 0;
      if (now - movedAt < STALL_MS) return;
      if (onSecond) {
        if (wrap.classList.contains("whep-active")) show(false); // the trial track does not move: back to the second
      } else if (!gone) {
        lose(null);
      }
    }
    setInterval(check, FRAME_CHECK_MS);

    rewindBtn.addEventListener("click", () => { wantLive = false; onSecond = false; found(); show(false); });
    liveBtn.addEventListener("click", () => { wantLive = true; onSecond = false; show(true); });

    let errors = 0;
    let reader = null;
    let turn = 0; // a reader that was replaced says nothing any more
    function connect() {
      const mine = ++turn;
      errors = 0;
      reader = new MediaMTXWebRTCReader({
        url: new URL(wrap.dataset.whepUrl, window.location.href).toString(),
        onError: () => {
          if (mine !== turn) return;
          // reader retries by itself every few seconds; meanwhile fall back.
          // On hosts that never serve WHEP (no mediamtx) stop retrying
          // eventually instead of polling a 404 forever.
          haveTrack = false;
          frames = null;
          if (onSecond) {
            if (wrap.classList.contains("whep-active")) show(false); // a trial track failed: the second player
          } else if (everTrack && wantLive) {
            lose(null); // a view that worked keeps retrying: the camera comes back
          } else {
            show(false);
          }
          if (++errors >= 10 && !everTrack) reader.close();
        },
        onTrack: (evt) => {
          if (mine !== turn) return;
          errors = 0;
          try {
            // keep the receive jitter buffer small: this is a static scene
            // and the whole point is minimal glass-to-glass delay
            evt.receiver.jitterBufferTarget = 50;
          } catch (e) { /* not supported everywhere */ }
          video.srcObject = evt.streams[0];
          haveTrack = everTrack = true;
          // a new track has its full STALL_MS from now; the box, if up, goes once its frames move
          frames = null;
          moves = 0;
          movedAt = Date.now();
          if (gone) return;
          show(wantLive);
        },
      });
    }
    connect();
    views.set(wrap.dataset.hlsId, (toLive) => {
      reader.close();
      haveTrack = false;
      frames = null;
      moves = 0;
      if (toLive) wantLive = true;
      if (onSecond && wantLive) {
        // the second player is the picture: it stays until the new reader's track moves
        if (wrap.classList.contains("whep-active")) show(false);
      } else if (everTrack && wantLive) {
        lose(null); // the box until the new reader's picture moves, never the second player as it was
      } else if (!wantLive) {
        // the visitor's rewind: left where it is
      } else {
        show(false); // the HLS player, until the new reader has a track
      }
      connect();
      return everTrack;
    });
    cuts.set(wrap.dataset.hlsId, (at) => lose(at));
    window.addEventListener("beforeunload", () => reader.close());
  }

  window.whepLive = {
    /** Start the live view beside that HLS player again. Whether it ever had a picture: a site may not serve one. */
    restart(hlsId, toLive = true) {
      const again = views.get(hlsId);
      return again ? again(toLive) : false;
    },
    /** The page's status socket says the board's power was cut at `at` ("HH:MM:SS", UTC). */
    cut(hlsId, at) {
      const said = cuts.get(hlsId);
      if (said) said(at);
    },
  };

  function start() {
    const style = document.createElement("style");
    style.textContent = CSS;
    document.head.appendChild(style);
    document.querySelectorAll(".whep-live[data-whep-url]").forEach(setup);
  }
  // As soon as the DOM is parsed -- NOT window "load": that waits for every
  // iframe and third-party script (the web terminal, readthedocs' jquery),
  // and a stuck media element can hold it for ever. setup() looks the
  // video.js player up lazily, so it need not exist yet.
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
