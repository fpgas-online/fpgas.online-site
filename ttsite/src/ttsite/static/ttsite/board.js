// SPDX-License-Identifier: Apache-2.0
// board page glue: mount Commander, status pill, pistat log, power-cycle.
// reads #ttsite-board's dataset: data-slug data-kind data-shuttle data-ws-path
// data-api-base data-status-url data-pistat-groups data-commander-js, and data-port data-switch: the switch
// port the board's Pi is registered on now (for Reset), looked up by the server at each page load.
// The VGA library panel's rules and drawing are library.js (window.ttsiteLibrary), loaded before this module.
function mount() {
  const root = document.getElementById('ttsite-board');
  if (!root) return;
  const d = root.dataset;
  const log = document.getElementById('tt-log');
  const appendLog = (t) => {
    if (!log) return;
    // UTC, as the camera's clock beside it
    const line = new Date().toISOString().slice(11, 19) + ' UTC: ' + t;
    log.value += line + '\n';
    log.scrollTop = log.scrollHeight;
  };
  // beside the three buttons at the top: the answer to this visitor's last press of one, until the next. The log has
  // everybody's lines. ttsite.css keeps a fixed height for it, so that nothing below moves.
  const answer = (text) => { document.getElementById('tt-last').textContent = text; };
  // Django's CSRF cookie: every POST from this page (the gallery, the upload, the library, the Commander) sends it
  const csrf = () => (document.cookie.match(/(?:^|; )csrftoken=([^;]+)/) || [])[1] || '';

  // status pill from /board/<slug>/status.json (5 s server cache; poll every 10 s)
  const pill = document.getElementById('tt-status');
  let idleState = '';  // what the Pi's daemon says of its idle display: "loaded" while that pattern runs
  let sayRunning = () => {};  // the designs' "Running now" line, once there are designs
  // the fleet's word on the Pi, beside a daemon that did not answer: when it last checked in, in UTC as the log
  const piWords = (pi) => {
    if (!pi || !pi.last_seen) return '';
    const at = new Date(pi.last_seen);
    if (isNaN(at)) return '';
    const when = at.toISOString().slice(11, 19) + ' UTC';
    return pi.checked_in ? `its Raspberry Pi still checks in: last at ${when}`
      : `its Raspberry Pi last checked in at ${when}`;
  };
  async function refreshStatus() {
    try {
      const r = await fetch(d.statusUrl, { cache: 'no-store' });
      const s = await r.json();
      // another viewer's question to the Pi is still open: keep what the pill says, and ask again soon
      if (s.error === 'pending') { setTimeout(refreshStatus, 2000); return; }
      idleState = (s.reachable && s.idle_display && s.idle_display.state) || '';
      sayRunning();
      let cls = 'tt-pill--offline';
      let text = 'Pi offline';
      if (s.reachable && s.board && s.board.present) {
        cls = 'tt-pill--ok';
        text = 'board present' + (s.clients ? ` · ${s.clients} viewer${s.clients === 1 ? '' : 's'}` : '');
      } else if (s.reachable) {
        cls = 'tt-pill--noboard';
        text = 'board not detected';
      } else if (s.pi && s.pi.checked_in) {
        // the Pi checks in with the fleet: only the board's service on it did not answer (site issue 329)
        cls = 'tt-pill--noboard';
        text = 'board service not answering';
      }
      if (s.config_error) text += ' · config error';
      pill.className = 'tt-pill ' + cls;
      pill.textContent = text;
      pill.title = [s.error, piWords(s.pi)].filter(Boolean).join('; ');
    } catch (e) {
      pill.className = 'tt-pill tt-pill--unknown';
      pill.textContent = 'status unavailable';
    }
  }
  if (pill && d.statusUrl) {
    refreshStatus();
    setInterval(refreshStatus, 10000);
  }

  // the two tabs: the Commander, and a terminal on the board's Pi (the site's wssh page, in a frame). The terminal is
  // an ssh session, so it is opened when its tab is first shown, not with the page. The other tab leaves it running.
  const shellPanel = document.getElementById('tt-shell-panel');
  const shell = document.getElementById('tt-shell');
  let shellOpen = false;
  function openShell(byVisitor) {
    const frame = document.createElement('iframe');
    if (byVisitor) frame.onload = () => frame.focus();  // who asked for it can type at once
    frame.title = "Linux shell on the board's Raspberry Pi";
    frame.src = shellPanel.dataset.src;
    shell.replaceChildren(frame);  // the frame before it goes, and its session with it
    shellOpen = true;
  }
  if (shellPanel && shell) {
    const commanderPanel = document.getElementById('tt-commander-panel');
    const toCommander = document.getElementById('tt-show-commander');
    const toShell = document.getElementById('tt-show-shell');
    const show = (wantShell) => {
      shellPanel.hidden = !wantShell;
      commanderPanel.hidden = wantShell;
      toShell.setAttribute('aria-pressed', String(wantShell));
      toCommander.setAttribute('aria-pressed', String(!wantShell));
      if (wantShell && !shellOpen) openShell(true);
    };
    toCommander.onclick = () => show(false);
    toShell.onclick = () => show(true);
    document.getElementById('tt-shell-restart').onclick = () => openShell(true);
  }

  // The picture is the live view's (js/whep-live.js) or, without one, the player's: both start again. Whether the page
  // has either. A live view that has had a picture brings it back itself, and starts the player only at its live edge;
  // otherwise the player is given its source again, video.js's set-source path, which starts a live stream at its live
  // edge: load() is not that path and left a paused player's old playhead (site issue 333).
  function restartVideo(toLive) {
    const v = document.getElementById('tt-video');
    const player = v && v.player;
    const live = window.whepLive ? window.whepLive.restart('tt-video', toLive) : false;
    if (player && !live) {
      const sources = player.currentSources ? player.currentSources() : [];
      if (sources && sources.length) player.src(sources);
    }
    return Boolean(player) || live;
  }

  // pistat status log: subscribe to every group the board is known by
  (d.pistatGroups || '').split(' ').filter(Boolean).forEach((g) => {
    const url = (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws/pistat/' + g + '/';
    let delay = 5000;  // doubled up to a minute while the site does not answer; back to 5 s once a connection lasts
    const connect = () => {
      const ws = new WebSocket(url);
      let opened = 0;
      ws.onopen = () => { opened = Date.now(); };
      ws.onmessage = (e) => {
        let data;
        try {
          data = JSON.parse(e.data);
        } catch {
          appendLog(e.data);
          return;
        }
        appendLog(data.message);
        // the boot stage the Pi's fleet agent reports after a restart; a visitor's line has no status
        if (data.status === 'ssh-up' && shellOpen) openShell();
        if (data.status === 'cam-streaming') restartVideo(false);
      };
      ws.onclose = () => {
        if (opened && Date.now() - opened >= 30000) delay = 5000;
        setTimeout(connect, delay);
        delay = Math.min(delay * 2, 60000);
      };
    };
    connect();
  });

  // A board whose Pi restarts or checks it: the same page is read every so often, and loaded again once it says
  // something else. Not while a power cycle is being asked for, whose answer would be lost with the page.
  let cutting = false;
  const notice = document.getElementById('tt-no-controls');
  if (notice && notice.dataset.waiting) {
    setInterval(async () => {
      if (cutting) return;
      let now;
      try {
        const r = await fetch(location.pathname, { cache: 'no-store' });
        if (r.status === 404) return location.reload();  // another Pi took its place: no such page any more
        if (!r.ok) return;  // the site itself restarts: the next look finds it
        now = new DOMParser().parseFromString(await r.text(), 'text/html').getElementById('tt-no-controls');
      } catch {
        return;  // no answer just now
      }
      if (cutting) return;
      if (!now || now.dataset.waiting !== notice.dataset.waiting) location.reload();
      else notice.replaceChildren(...now.childNodes);  // the same, with the time that has passed
    }, Number(notice.dataset.again) * 1000);
  }
  // what a visitor would lose if the page were loaded again: the shell they have open, its tab shown or not, or a file they chose
  const inUse = () => {
    const upload = document.getElementById('tt-upload');
    return Boolean(shellOpen || (upload && upload.elements.file.files.length));
  };

  // power-cycle via the existing snmp_switch toggle endpoint
  const power = document.getElementById('tt-power');
  if (power && d.port) {
    power.onclick = async () => {
      if (!confirm('Power-cycle this board? Everyone using it will be interrupted, and the files on its Raspberry Pi, uploads included, will be lost.')) return;
      cutting = true;
      appendLog('power-cycle requested');
      answer('Cutting the power…');
      try {
        // snmp_switch builds "<oid>.<port>", so the port must go over as a string;
        // the switch goes with it: the site has more than one
        const r = await fetch('/snmp/toggle', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ port: d.port, switch: Number(d.switch) }),
        });
        if (r.ok) {
          // {"<port>": ["off", "pending"]}: the gateway switches the power back on by itself after a pause, and says
          // so in this page's log ("snmp: set power on at ..."); ["off", "on"]: the request itself switched it on.
          // A cut and an on are said only from exactly those (site issue 313): anything else, an answer that is not
          // JSON or has no entry for this board's port included, says that it is not known whether the power was cut
          let body;
          let shown = '(not JSON)';
          try {
            body = await r.json();
            shown = JSON.stringify(body);
          } catch {
            body = undefined;
          }
          const states = body !== null && typeof body === 'object' ? body[d.port] : undefined;
          const exactly = (off, on) => Array.isArray(states) && states.length === 2 && states[0] === off && states[1] === on;
          if (!exactly('off', 'pending') && !exactly('off', 'on')) {
            if (Array.isArray(states) && states[0] === 'on') {
              appendLog('power-cycle: the switch did not cut the power: ' + shown);
              answer('The power-cycle did not work: the switch did not cut the power.');
            } else {
              appendLog('power-cycle: the site\'s answer was ' + shown + ', which says neither that the power was cut nor that it was restored.');
              answer('Not known whether the power was cut: the site\'s answer was ' + shown + '. Press the button again only if the board has not come back in five minutes.');
            }
            return;
          }
          const pending = exactly('off', 'pending');
          // what the page offers was decided when it was loaded. Two minutes for the Pi to start and three for the
          // check; a page loaded before they are over loads itself again until the board is back (ttsite/board.html)
          const done = pending
            ? 'The power is cut, and comes back on by itself in a few seconds. The board then starts and is checked, which takes about five minutes. This page loads again then.'
            : 'The power was cut and restored. The board starts and is checked, which takes about five minutes. This page loads again then.';
          setTimeout(() => {
            if (inUse()) answer('The board should be ready. Load this page again when you have finished here.');
            else location.reload();
          }, 5 * 60 * 1000);
          appendLog((pending ? 'power-cycle: the power is cut. ' : 'power-cycle: done. ') + done);
          answer(done);
        } else {
          // a refusal (not a board this site offers, power-cycled a moment
          // ago, switch not answering) says why as JSON {"error": ...}
          let why = '';
          let reason = '';
          try {
            const refusal = await r.json();
            why = refusal.error || '';
            reason = refusal.reason || '';
          } catch {
            // not JSON (an nginx error page): the status is all there is
          }
          appendLog(`power-cycle refused (HTTP ${r.status})` + (why ? ': ' + why : ''));
          // a 429 says why: "held", the hold after the port's power was switched; "locked", it is being switched now
          if (r.status === 429 && reason === 'held') {
            answer('Not done: this board\'s power was switched a moment ago. Press the button again only if the board has not come back in five minutes.');
          } else if (r.status === 429 && reason === 'locked') {
            answer('Not done: this board\'s power is being switched at this moment. Press the button again only if the board has not come back in five minutes.');
          } else {
            answer('The power-cycle did not work: ' + (why || 'HTTP ' + r.status));
          }
        }
      } catch (e) {
        appendLog('power-cycle: failed: ' + e);
        answer('The site did not answer: the power may or may not have been cut.');
      } finally {
        cutting = false;
      }
    };
  }
  // the pings themselves come into the status log by its socket, for everyone with the page open
  const ping = document.getElementById('tt-ping');
  if (ping) {
    ping.onclick = async () => {
      ping.disabled = true;  // each takes a few seconds of one of the site's few workers
      appendLog('ping requested');
      answer("Asking the board's Raspberry Pi…");
      try {
        const r = await fetch('/pistat/ping/' + ping.dataset.host, { method: 'POST' });
        if (!r.ok) {
          appendLog(`ping refused (HTTP ${r.status})`);
          answer(r.status === 404 ? 'Not asked: the site does not offer this board just now.' : `The site did not ask: HTTP ${r.status}.`);
          return;
        }
        // `ping`'s own lines: one "64 bytes from ..." for each answer
        const answered = (await r.json()).stdouts.some((line) => line.includes(' bytes from '));
        answer(answered ? "The board's Raspberry Pi answered." : "The board's Raspberry Pi did not answer.");
      } catch (e) {
        appendLog('ping: failed: ' + e);
        answer('The ping failed: the site gave no answer that can be read.');
      } finally {
        ping.disabled = false;
      }
    };
  }
  const vreset = document.getElementById('refresh-tt-video');
  if (vreset) {
    vreset.onclick = () => {
      answer(restartVideo(true) ? 'The video starts again: the picture is back in a few seconds if the camera sends one.'
        : 'The video has not started yet: load this page again.');
    };
  }

  // Commander embed
  const mountEl = document.getElementById('tt-commander');
  if (mountEl && d.commanderJs && d.wsPath) {
    import(d.commanderJs)
      .then(({ mountCommander }) => {
        window.ttCommander = mountCommander(mountEl, {
          transport: {
            kind: 'websocket',
            url: (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + d.wsPath,
          },
          board: { slug: d.slug, kind: d.kind, shuttle: d.shuttle || undefined },
          apiBase: d.apiBase,
          csrfToken: csrf,
        });
        appendLog('Commander mounted');
      })
      .catch((e) => {
        mountEl.textContent = 'Could not load the Commander bundle: ' + e;
      });
  }

  // FPGA boards: demo gallery + upload (independent of the Commander bundle)
  const gallery = document.getElementById('tt-gallery');
  if (gallery) {
    const MAX_BITSTREAM_BYTES = 262144; // keep in sync with daemon.MAX_BITSTREAM_BYTES server-side
    const api = gallery.dataset.apiBase;
    const list = document.getElementById('tt-gallery-list');  // the ready-made designs
    const uploads = document.getElementById('tt-upload-list');  // what visitors uploaded
    const running = document.getElementById('tt-running');
    const IDLE_NAME = 'idle_display';  // the daemon's name for the pattern it loads itself; library.py has it too
    const clearLists = () => { list.innerHTML = ''; uploads.innerHTML = ''; running.hidden = true; };
    const msg = document.getElementById('tt-gallery-msg');
    // ttsite.css keeps it in view whichever button below it was pressed. `watch`: with a way to the camera, which is
    // far above the designs and shows what the one just loaded does.
    const showMsg = (text, isError, watch) => {
      msg.hidden = !text;
      msg.textContent = (text || '') + (watch ? ' ' : '');
      msg.className = 'tt-msg' + (isError ? ' tt-msg--error' : '');
      if (!watch) return;
      const a = document.createElement('a'); a.href = '#tt-camera'; a.textContent = 'Watch the camera'; a.className = 'tt-design-link';
      msg.appendChild(a);
    };
    const fmtErr = (b) => (b && b.error ? b.error + (b.detail ? ' — ' + b.detail : '') : 'unexpected error');
    // nginx/Django error pages (413, 502, 504, 403, 405, ...) aren't JSON: fall back to the status line
    const readJson = async (r) => { try { return await r.json(); } catch { return null; } };
    // no answer in time, or none that can be read: the Pi may have done what it was asked
    const noAnswer = (r) => r.status === 502 || r.status === 504;
    const unreadable = ', and the list of designs could not be read either. Load this page again to see what the board has.';
    const errMsg = (b, r) => (b ? fmtErr(b) : 'HTTP ' + r.status + ' ' + r.statusText);
    // only render Docs/Source links whose URL we trust enough to point a click at
    const safeUrl = (u) => (typeof u === 'string' && /^https:\/\//i.test(u.trim()) ? u.trim() : null);
    // disable the buttons enabled now; the returned function re-enables only those, so "Running" stays disabled
    const holdButtons = (nodes) => {
      const held = Array.from(nodes).filter((btn) => !btn.disabled);
      held.forEach((btn) => { btn.disabled = true; });
      return () => held.forEach((btn) => { btn.disabled = false; });
    };
    const holdRuns = () => holdButtons([list, uploads].flatMap((ul) => [...ul.querySelectorAll('button')]));
    // the VGA library panel, when the page has one (TTSITE_LIBRARY_BASE_URL set) and library.js loaded
    const librarySection = document.getElementById('tt-library');
    const libraryBody = document.getElementById('tt-library-body');
    let lastDesigns = null;
    let panel = null;
    if (librarySection && libraryBody && window.ttsiteLibrary) {
      let release = null;
      panel = window.ttsiteLibrary.createPanel({
        container: libraryBody,
        doc: document,
        fetch: (url, init) => fetch(url, init),
        apiBase: api,
        csrf,
        showMsg,  // one answer in one place: what it says of a design that another has replaced would be wrong
        setHidden: (hidden) => { librarySection.hidden = hidden; },
        // a library load disables every Run button too; as in enable(), a re-rendered gallery has fresh buttons
        setBusy: (on) => {
          if (on) { release = holdButtons(document.querySelectorAll('#tt-gallery-list button, #tt-upload-list button, #tt-upload button')); }
          else if (release) { release(); release = null; }
        },
        // the gallery titles an enabled library entry from the index
        onIndex: () => { if (lastDesigns) render(lastDesigns); },
        onLoaded: async (result, title) => {
          appendLog('VGA library design ' + title + ' loaded' + (result.pushed ? ' (fetched from the archive)' : ''));
          await loadDesigns();
          await (window.ttCommander && window.ttCommander.refreshDesigns ? window.ttCommander.refreshDesigns() : Promise.resolve());
        },
        onFailed: loadDesigns,
      });
      panel.loadIndex();
    }
    // Resolves to whether the lists show what the board has now; if not, they are empty and the message says why.
    async function loadDesigns() {
      try {
        const r = await fetch(api + '/designs', { cache: 'no-store' });
        const b = await readJson(r);
        if (!r.ok) { clearLists(); showMsg(errMsg(b, r), true); return false; }
        render(b);
        return true;
      } catch (e) { clearLists(); showMsg('Could not reach the Pi: ' + e, true); return false; }
    }
    function render(b) {
      lastDesigns = b;
      if (panel) panel.setDesigns(b);
      clearLists();
      // a library entry cached on the Pi shows here only while it is enabled; the panel lists the rest
      const items = (b.designs || []).filter((design) => design.source !== 'library' || b.enabled === design.name);
      const isUpload = (design) => design.source === 'upload';
      draw(list, items.filter((design) => !isUpload(design)), b.enabled, 'No ready-made designs on this board.');
      draw(uploads, items.filter(isUpload), b.enabled, 'No uploads on this board now.');
      // what runs and is in neither list has no "Running" button to show it
      sayRunning = () => {
        // after a restart the boot check's pattern runs and the Pi knows no design by name; its status does say so
        const idle = b.enabled === IDLE_NAME || (!b.enabled && idleState === 'loaded');
        const text = idle
          ? "Running now: the idle display, a moving pattern that the board's Raspberry Pi loads while nobody uses the board. Run a design to replace it."
          : b.enabled ? 'Running now: ' + b.enabled + ', which is not in the lists below.' : 'Press Run on a design to start it.';
        if (running.textContent !== text) running.textContent = text;
      };
      sayRunning();
      running.hidden = items.some((design) => design.name === b.enabled);
    }
    function draw(into, items, enabled, none) {
      if (!items.length) {
        const li = document.createElement('li'); li.className = 'tt-design'; li.textContent = none;
        into.appendChild(li);
        return;
      }
      items.forEach((design) => {
        const li = document.createElement('li');
        const isRunning = enabled === design.name;
        li.className = 'tt-design' + (isRunning ? ' tt-design--enabled' : '');
        // /designs carries no metadata for a library entry: its title comes from the site's index
        const title = design.source === 'library' && panel ? panel.title(design.name) : null;
        const h = document.createElement('h4'); h.textContent = title || design.title || design.name;
        const source = ['demo', 'upload', 'library'].includes(design.source) ? design.source : 'other';
        const badge = document.createElement('span'); badge.className = 'tt-badge tt-badge--' + source; badge.textContent = design.source;
        h.appendChild(badge);
        const p = document.createElement('p'); p.textContent = (design.author ? 'by ' + design.author + ' — ' : '') + (design.description || '');
        p.hidden = !p.textContent;  // an upload comes with a name only
        const run = document.createElement('button'); run.className = 'tt-btn'; run.type = 'button';
        run.textContent = isRunning ? 'Running' : 'Run';
        run.disabled = isRunning;
        run.onclick = () => enable(design.name, design.clock_hz);
        // what the camera shows while it runs; no such line for an upload, or from a Pi with an older package
        const camera = document.createElement('p'); camera.className = 'tt-design-camera';
        camera.textContent = design.camera ? 'On the camera: ' + design.camera : '';
        camera.hidden = !design.camera;
        li.append(h, p, camera, run);
        [['Docs', design.docs_url], ['Source', design.repo_url]].forEach(([label, url]) => {
          const safe = safeUrl(url);
          if (!safe) return;
          const a = document.createElement('a'); a.href = safe; a.target = '_blank'; a.rel = 'noopener'; a.textContent = label + ' ↗'; a.className = 'tt-design-link';
          li.appendChild(a);
        });
        into.appendChild(li);
      });
    }
    // Run a design. Resolves to "" when it runs, else to why it does not, which the page then shows.
    async function enable(name, clockHz, failed = (why) => why) {
      const refused = async (why, perhaps = '') => {
        // the lists are as they are now, also after a refusal; first, as it has a message of its own
        const listed = await loadDesigns();
        showMsg(failed(why + (listed ? perhaps : unreadable)), true);
        return why;
      };
      showMsg('Loading ' + name + '…', false);
      const releaseButtons = holdRuns();
      if (panel) panel.busy(true);
      try {
        let r;
        try {
          r = await fetch(api + '/designs/' + encodeURIComponent(name) + '/enable', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
            body: JSON.stringify(clockHz ? { clock_hz: clockHz } : {}),
          });
        } catch (e) {
          return await refused('Could not reach the Pi: ' + e);
        }
        const b = await readJson(r);
        const unsure = noAnswer(r) ? '. It may be loaded all the same: the list shows what runs.' : '';
        if (!r.ok) return await refused(errMsg(b, r), unsure);
        showMsg(name + ' is running' + (clockHz ? ', with a clock of ' + clockHz + ' Hz' : ''), false, true);
        appendLog('design ' + name + ' loaded');
        await loadDesigns();
        // its own list of the designs: the design runs whether or not that can be read again
        try {
          if (window.ttCommander && window.ttCommander.refreshDesigns) await window.ttCommander.refreshDesigns();
        } catch (e) {
          appendLog("the Commander's list of designs was not read again: " + e);
        }
        return '';
      } finally {
        // if loadDesigns() re-rendered, these are stale/detached nodes and this is a no-op;
        // the fresh render already disabled the (new) currently-running design's button
        releaseButtons();
        if (panel) panel.busy(false);
      }
    }
    const form = document.getElementById('tt-upload');
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      const fileInput = form.elements.file;
      const file = fileInput && fileInput.files && fileInput.files[0];
      if (file && file.size > MAX_BITSTREAM_BYTES) {
        showMsg('Bitstream too large: ' + file.size + ' bytes (limit ' + MAX_BITSTREAM_BYTES + ')', true);
        return;
      }
      const fd = new FormData(form);
      fd.delete('csrfmiddlewaretoken');
      // the clock goes with the load, not with the file: the Pi keeps none for an upload, and a load without one is
      // clocked at 100 Hz by the board's SDK (its BitStream's default; a name with a section in the SDK's config.ini
      // gets that). The field's own limits (daemon.CLOCK_HZ_MAX) are checked by the browser before this runs.
      fd.delete('clock_hz');
      const clockHz = form.elements.clock_hz.value ? Number(form.elements.clock_hz.value) : null;
      showMsg('Uploading…', false);
      // snapshot the buttons: after enable() re-renders, these are detached nodes and
      // re-enabling them is a no-op, so the fresh 'Running' button stays disabled
      const releaseUpload = holdRuns();
      if (panel) panel.busy(true);
      // an upload replaces an older one of its name, and the list does not tell the two apart
      const again = ((lastDesigns && lastDesigns.designs) || []).some((design) => design.name === form.elements.name.value);
      const arrived = again
        ? '. The board may have this file or the older one of the same name: upload it again to be sure.'
        : '. The file may have arrived all the same: it is in the list of uploads then.';
      const failed = async (why, perhaps = '') => {  // in this order, as in enable()
        const listed = await loadDesigns();
        showMsg(why + (listed ? perhaps : unreadable), true);
      };
      try {
        const r = await fetch(api + '/bitstream', { method: 'POST', headers: { 'X-CSRFToken': csrf() }, body: fd });
        const b = await readJson(r);
        if (!r.ok) { await failed(errMsg(b, r), noAnswer(r) ? arrived : ''); return; }
        const evicted = b.evicted || [];
        showMsg('Uploaded ' + b.name + ' (' + b.size + ' bytes)' + (evicted.length ? '; evicted ' + evicted.join(', ') : ''), false);
        appendLog('uploaded ' + b.name);
        // the file is on the Pi from here on: enable() reloads the lists whether or not the board takes it, and the
        // form keeps what was typed until the board has
        const why = await enable(b.name, clockHz, (reason) => `Uploaded ${b.name}, but it could not be loaded: ${reason}`);
        if (!why) form.reset();
      } catch (e) {
        await failed('Upload failed: ' + e, arrived);
      } finally {
        releaseUpload();
        if (panel) panel.busy(false);
      }
    };
    loadDesigns();
  }
}

mount();

window.ttsiteBoard = { mount };
