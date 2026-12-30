"use strict";

/*
 * WHEP live view with HLS rewind fallback.
 *
 * For every <div class="whep-live" data-whep-url="/cam/<host>/whep"
 * data-hls-id="<video element id>"> this builds a bare <video> fed by
 * MediaMTXWebRTCReader (mediamtx-reader.js) and swaps it with the existing
 * video.js HLS player:
 *
 *  - live (default): WHEP video visible (at the camera's live edge; how far
 *    behind it is measured, on a test pipeline, by the "latency" job of
 *    fpgas.online-cam's CI), HLS player hidden and paused. A "rewind"
 *    button swaps to...
 *  - rewind: the video.js liveui player, which can seek back within the
 *    HLS playlist (as long as the stream server's hls_playlist_length,
 *    fpgas.online-infra roles/stream_server pib.conf.j2) and plays further
 *    behind the camera than the live view: video.js starts three target
 *    durations behind the newest fragment (pib.conf.j2 says why its
 *    hls_fragment is what it is), and the same "latency" job measures this
 *    leg too, on a test pipeline. A "live" button swaps back.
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
    @media (max-width: 800px) {  /* a finger (site issue 349): 44 px high, as the board page's other buttons */
      .whep-btn { min-height: 44px; padding: 8px 14px; font-size: 14px; }
    }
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
  // The second player, once it is the picture, whose playlist has not grown for this long has lost the camera too:
  // fragments are about 0.9 s (fpgas.online-infra stream_server pib.conf.j2, hls_fragment 900ms).
  const SECOND_STALL_MS = 6000;
  // The second player's seek behind the box: its source again when the seek has not landed this long after it began,
  // or when, landed, it has not played on this long after it landed (site issue 335, Z1: one budget for both left a
  // seek that landed after about 8 s never shown).
  const SEEK_RETRY_MS = 10000;
  // A first track whose picture has not moved this long after it came gives way to the second player (site issue 335,
  // note 1), whether or not any packet came: it is shown again by itself once its picture moves.
  const FIRST_FRAME_MS = 10000;
  // Answers in a row from the receiver's getStats with no frame count (or failures) before the <video>'s own counter
  // is used instead.
  const STATS_MISSES = 3;
  // Answers with no inbound video entry at all (before the first packet) before they count as misses: 20 s of checks.
  const EMPTY_MISSES = 20;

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
    // The live view is judged by its video receiver's count of frames decoded (getStats, inbound-rtp framesDecoded;
    // framesReceived where there is no such count): it counts whether the view is shown or not, in a hidden tab too.
    // getStats answers with a promise, so each check asks and uses the answer to an earlier question, with the time it
    // was asked; an answer to a question asked before a loss or a new track says nothing. Without getStats, or after
    // STATS_MISSES answers with no count, by the <video>'s own counter, which a browser may stop in a hidden tab: a
    // hidden tab is then not judged.
    let receiver = null;
    let asked = 0; // questions put to the receiver
    let staleTo = 0; // answers to questions up to this one say nothing
    let answer = null; // {n, at, id}: the newest usable answer, the count and when it was asked for
    let misses = 0; // answers in a row with no count, or failures
    let unsettled = 0; // questions not yet answered: a getStats that never answers counts as missing too
    let empties = 0; // answers with no video entry at all, since the track came and before its first count
    let counted = false; // the receiver has answered with a count: an empty report from then on is a miss
    let noStats = false;
    let frames = null; // the frame count at the last check, and when it last moved
    let movedAt = null;
    let judgeFrom = null; // without receiver stats: when the tab was last seen hidden
    let gaveWay = false; // a first track gave way (FIRST_FRAME_MS): the reader's next ones are shown once they move
    let moves = 0; // checks in a row at which the count moved: a picture is back only after 2
    let liveOk = false; // the live view's track moves: "live" may be offered
    let gone = null; // while the live view has no picture: {box, since, cut, first, started, timer}
    // After a loss, the second player found live is the picture (site issue 333 review): the live view's failures do
    // not bring the box back while it plays, a new track of the live view is judged behind it and shown only once it
    // moves, and a second player whose playlist stops growing brings the box back. A new power cut is a new loss.
    let onSecond = null; // {end, seenAt, timer}: its seekable end and when that last grew
    let pausedByUs = false; // the second player was paused behind the live view by this script, not by a visitor

    function offerLive() {
      if (!wrap.classList.contains("whep-active")) liveBtn.hidden = !liveOk;
    }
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
        liveBtn.hidden = !liveOk; // only offer "live" if its picture moves
        // the player this script paused starts again from its live edge; one a visitor paused stays paused
        if (p && p.paused() && pausedByUs) fresh(p);
        pausedByUs = false;
      }
    }

    // The live view's picture is gone: the box over it, the live view kept where the visitor wanted it, and the
    // second player tried afresh in the background. A cause only from the page (cut), and the box's words are given
    // to a screen reader once: a cause learned later is written with the live region off. `since`: when the picture
    // was last seen to move, by whichever view showed it.
    function words() {
      return `Camera reconnecting: no picture since ${utc(gone.since)} UTC` +
        (gone.cut ? `; the board's power was cut at ${gone.cut} UTC` : "");
    }
    function lose(cut, since) {
      if (!everTrack || !wantLive) return;
      if (onSecond) {
        if (!cut) return; // the second player is the picture: the live view's failures change nothing
        since = onSecond.seenAt;
        leaveSecond();
      }
      if (gone) {
        if (cut && !gone.cut) {
          gone.cut = cut;
          gone.box.setAttribute("aria-live", "off");
          gone.box.textContent = words();
        }
        return;
      }
      // an answer already here that the last check has not used: frames up to its moment
      if (answer && frames !== null && answer.n !== frames) movedAt = answer.at;
      // frames counted before the box count for nothing: a picture is back only once the count moves from here, by
      // the answer to a question asked from now on
      frames = haveTrack && !byStats() ? frameCount() : null;
      staleTo = asked;
      answer = null;
      moves = 0;
      gone = { box: document.createElement("div"),
               since: since !== undefined && since !== null ? since : movedAt === null ? Date.now() : movedAt,
               cut: cut || null, first: null, started: false, seek: null, timer: null };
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
    function seekableEnd(p) {
      const range = p && p.seekable ? p.seekable() : null;
      return range && range.length ? range.end(range.length - 1) : null;
    }
    // The second player behind the box: started afresh once video.js has set it up, then shown once its playlist
    // grows, at its live edge. It must be started (src() and play()) before its growth is read: in real Chrome a
    // paused live player was seen to keep refreshing its playlist only if it had played; ones paused before their
    // first play loaded the playlist once and stopped (3 runs against 4 in site PR 334's browser check, 25 Dec 2026;
    // site issue 335).
    function second() {
      if (!gone) return;
      gone.timer = null;
      const p = hlsPlayer();
      if (p && !gone.started) {
        gone.started = true;
        pausedByUs = false;
        fresh(p);
      } else if (p) {
        const end = seekableEnd(p);
        if (end !== null && gone.first === null) {
          gone.first = end;
        } else if (end !== null && end > gone.first + GROWN_S && !gone.seek) {
          // new video: to its live edge, still behind the box (until the seek lands it shows its old frame)
          const seek = { from: null, landed: false, seeked: false, at: Date.now(), onSeeked: null };
          seek.onSeeked = () => { seek.seeked = true; };
          gone.seek = seek;
          if (p.one) p.one("seeked", seek.onSeeked);
          if (p.liveTracker && p.liveTracker.seekToLiveEdge) p.liveTracker.seekToLiveEdge();
          gone.timer = setTimeout(second, FRAME_CHECK_MS);
          return;
        } else if (gone.seek && !gone.seek.landed && !(p.seeking && p.seeking())) {
          // landed: where it landed (null if that cannot be read: never shown, started afresh), and its own
          // SEEK_RETRY_MS to play on from there
          gone.seek.landed = true;
          gone.seek.from = p.currentTime ? p.currentTime() : null;
          gone.seek.at = Date.now();
        } else if (gone.seek && Date.now() - gone.seek.at >= SEEK_RETRY_MS) {
          // a seek that never lands, or a player that never plays on from where it landed: its source again, and
          // the seek's listener gone with it (Z3)
          if (p.off && gone.seek.onSeeked) p.off("seeked", gone.seek.onSeeked);
          gone.seek = null;
          gone.first = null;
          fresh(p);
        } else if (gone.seek && !(p.seeking && p.seeking())) {
          const at = p.currentTime ? p.currentTime() : null;
          // shown once it plays on from where its seek landed, or, paused (play() refused), once a seek has landed
          // and drawn its frame; never while the seek is on its way, nor on the frame src() loaded
          if (gone.seek.from !== null && at !== null && (at > gone.seek.from + GROWN_S || (p.paused() && gone.seek.seeked))) {
            found();
            show(false);
            onSecond = { end: seekableEnd(p), seenAt: Date.now(), timer: setTimeout(watchSecond, SECOND_CHECK_MS) };
            return;
          }
        }
      }
      gone.timer = setTimeout(second, gone.seek ? FRAME_CHECK_MS : SECOND_CHECK_MS);
    }
    // While the second player is the picture: a playlist that has stopped growing is a picture lost again.
    function watchSecond() {
      if (!onSecond) return;
      const now = Date.now();
      const end = seekableEnd(hlsPlayer());
      if (end !== null && end > onSecond.end + GROWN_S) {
        onSecond.end = end;
        onSecond.seenAt = now;
      } else if (now - onSecond.seenAt >= SECOND_STALL_MS) {
        const since = onSecond.seenAt;
        leaveSecond();
        lose(null, since);
        return;
      }
      onSecond.timer = setTimeout(watchSecond, SECOND_CHECK_MS);
    }
    function leaveSecond() {
      if (!onSecond) return;
      clearTimeout(onSecond.timer);
      onSecond = null;
    }
    function frameCount() {
      const quality = video.getVideoPlaybackQuality ? video.getVideoPlaybackQuality() : null;
      return quality && typeof quality.totalVideoFrames === "number" ? quality.totalVideoFrames : video.currentTime;
    }
    const byStats = () => Boolean(receiver && receiver.getStats) && !noStats;
    function miss(from) {
      if (from !== receiver || ++misses < STATS_MISSES) return;
      noStats = true; // the <video>'s own counter from here
      answer = null;
      frames = null;
    }
    function ask() {
      if (unsettled >= STATS_MISSES) {
        miss(receiver);
        if (noStats) return;
      }
      const id = ++asked;
      const at = Date.now();
      const from = receiver;
      unsettled += 1;
      receiver.getStats().then((report) => {
        if (from !== receiver) return;
        unsettled -= 1;
        if (noStats) return; // given up: the <video>'s counter is on another scale
        let n = null;
        let entry = false;
        report.forEach((s) => {
          if (s.type !== "inbound-rtp" || (s.kind || s.mediaType) !== "video") return;
          entry = true;
          const count = typeof s.framesDecoded === "number" ? s.framesDecoded : s.framesReceived;
          if (typeof count === "number") n = count;
        });
        // no video entry yet: no packet has come (ontrack comes before the connection); not a miss until
        // EMPTY_MISSES such answers, so a slow connection does not give stats up
        if (!entry && !counted && ++empties < EMPTY_MISSES) return;
        if (n === null) {
          miss(from);
          return;
        }
        misses = 0;
        counted = true;
        if (id > staleTo && (!answer || id > answer.id)) answer = { n, at, id };
      }, () => {
        if (from !== receiver) return;
        unsettled -= 1;
        miss(from);
      });
    }
    // {n, at}: a frame count and when it was taken; null when no usable answer has come since the last check
    function sample() {
      if (!byStats()) return { n: frameCount(), at: Date.now() };
      const got = answer;
      answer = null;
      ask();
      return got;
    }
    // A first track whose picture has never moved is no lost picture (lose() leaves it), but shown it is black: after
    // FIRST_FRAME_MS from the track (movedAt is set by onTrack) the second player instead, with no box (site issue 335,
    // note 1). Also while getStats has no count to give: a track that never gets a packet (ICE that never connects).
    function firstGivesWay(now) {
      if (!everTrack && wantLive && !gone && !onSecond && wrap.classList.contains("whep-active")
          && now - Math.max(movedAt, judgeFrom || 0) >= FIRST_FRAME_MS) {
        gaveWay = true;
        show(false);
      }
    }
    // Every FRAME_CHECK_MS while the live view has its track: a count that has not moved for STALL_MS is a lost
    // picture, and one that moves at 2 checks in a row is a picture back.
    function check() {
      const now = Date.now();
      if (!haveTrack) {
        frames = null;
        moves = 0;
        return;
      }
      if (!byStats() && document.visibilityState === "hidden") {
        frames = null;
        moves = 0;
        judgeFrom = now;
        return;
      }
      const got = sample();
      if (!got) {
        firstGivesWay(now);
        return;
      }
      if (frames === null) {
        frames = got.n;
        if (movedAt === null) movedAt = got.at;
        return;
      }
      if (got.n !== frames) {
        // no new frame after the moment of this count: after a stall, "since" is within one check after the last
        // frame; a box raised at once (a power cut) knows frames only up to its last answer, within one check before
        frames = got.n;
        movedAt = got.at;
        moves += 1;
        if (moves < 2) return;
        everTrack = true; // the live view has shown a picture: its loss is "no picture since"
        if (!liveOk) {
          liveOk = true;
          offerLive();
        }
        if (wantLive && gone) {
          found();
          show(true);
        } else if (wantLive && onSecond) {
          leaveSecond(); // the live view's new track moves: it is the picture again
          show(true);
        } else if (wantLive && !wrap.classList.contains("whep-active")) {
          show(true); // a first track that gave way to the second player (FIRST_FRAME_MS) moves after all
        }
        return;
      }
      moves = 0;
      if (now - Math.max(movedAt, judgeFrom || 0) < STALL_MS) return;
      if (liveOk) {
        liveOk = false;
        offerLive();
      }
      if (!everTrack) {
        firstGivesWay(now);
        return;
      }
      if (wantLive && !onSecond && !gone) lose(null);
    }
    setInterval(check, FRAME_CHECK_MS);

    rewindBtn.addEventListener("click", () => { wantLive = false; leaveSecond(); found(); show(false); });
    liveBtn.addEventListener("click", () => { wantLive = true; leaveSecond(); show(true); });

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
          // A first track that ends in an error without its picture ever moving has given way too: the reader ends
          // an attempt that never connects 10 s after its answer, just before FIRST_FRAME_MS, and its retries' black
          // tracks stay behind the second player until one moves (site issue 343).
          if (haveTrack && !everTrack) gaveWay = true;
          haveTrack = false;
          frames = null;
          moves = 0;
          if (liveOk) {
            liveOk = false;
            offerLive();
          }
          if (onSecond) {
            // the second player is the picture: a failed trial changes nothing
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
          // the picture is the video track's: a stream with sound has an audio track as well, maybe in its own stream
          if (evt.track && evt.track.kind && evt.track.kind !== "video") return;
          video.srcObject = evt.streams[0];
          receiver = evt.receiver || null;
          staleTo = asked;
          answer = null;
          misses = 0;
          unsettled = 0;
          empties = 0;
          counted = false;
          noStats = false;
          haveTrack = true; // everTrack only once its picture moves: a black track was never a picture
          // a new track has its full STALL_MS from now; behind the box or the second player it is shown only once
          // its frames move
          frames = null;
          moves = 0;
          movedAt = Date.now();
          judgeFrom = null;
          // a reader's retry after a first track gave way: no black view for FIRST_FRAME_MS on each retry (check()
          // shows it once its picture moves)
          if (gone || onSecond || (gaveWay && !everTrack)) return;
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
      liveOk = false;
      offerLive();
      if (toLive) wantLive = true;
      if (onSecond && wantLive) {
        // the second player is the picture: it stays until the new reader's track moves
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
