// dcws.js
// Django-Channels Web Socket

// PiID: the switch port (the page's element ids); PiSwitch: the switch, null
// at a flat site; PiName: the Pi's hostname (pi-sw2-p46, or pi9), which names
// its status log group, which the fleet consumer sends the Pi's boot stages
// to, and its ping.
function PiStatus(PiID, PiSwitch, PiName) {

    // What /snmp/status and /snmp/toggle need to find the port: on the
    // per-port-VLAN scheme (welland) the switch index as well as the port;
    // on the legacy single-switch scheme (ps1) PiSwitch is null and only the
    // port is sent.
    function poe_body(){
        const body = { port: PiID };
        if (PiSwitch !== null && PiSwitch !== undefined) {
            body.switch = PiSwitch;
        }
        return JSON.stringify(body);
    };

    // The PoE endpoints answer JSON: {"state": ...} on success, {"error": ...}
    // with a 4xx/5xx otherwise. Put either in the status box, so a refused
    // power cycle no longer looks like a successful one. The box says what a
    // power cycle means for a visitor; the answer itself is in the console.
    // Whether a power cycle's answer for the port ({"<port>": [off, on]}) is exactly [off, on]: the words for a cut
    // and an on are said only from the answer's own fields (site issue 310).
    function said(answer, off, on){
        return Array.isArray(answer) && answer.length === 2 && answer[0] === off && answer[1] === on;
    };

    function show_poe_result(what, tell = function(){}){
        return function(response){
            return response.json().then(function(body){
                // an answer that is not an object (JSON null, a number, a list) has no state, no entry and no error:
                // it is read as an empty one, and shown as it came (site issue 318)
                const json = body !== null && typeof body === 'object' && !Array.isArray(body) ? body : {};
                const why = json.error !== undefined ? json.error : JSON.stringify(body);
                if (!response.ok) {
                    addTextAndScrollToBottom(what + ' failed (' + response.status + '): ' + why);
                    // a 429 says why (fpgas.online-poe): "held", the hold after the port's power was switched (a Reset,
                    // or the management pages); "locked", it is being switched at this moment. After a Reset another
                    // cut would cut the board's start short.
                    if (response.status === 429 && json.reason === 'held') {
                        tell('Not done: this board\'s power was switched a moment ago, by a Reset or from the management '
                            + 'pages. The status log shows what happened; press Reset again only if the board has not come '
                            + 'back in three minutes.');
                    } else if (response.status === 429 && json.reason === 'locked') {
                        tell('Not done: this board\'s power is being switched at this moment. The status log shows what '
                            + 'happens; press Reset again only if the board has not come back in three minutes.');
                    } else {
                        tell('The ' + what + ' did not work: ' + why);
                    }
                } else if (json.state !== undefined) {
                    addTextAndScrollToBottom(what + ': PoE ' + json.state);
                } else if (said(json[PiID], 'off', 'pending')) {
                    // /snmp/toggle answers {"<port>": ["off", "pending"]} where the gateway switches the power back
                    // on by itself after a pause (fpgas.online-poe's finisher): the status log then says
                    // "snmp: set power on at ..." from the gateway, or that the switch did not confirm it.
                    addTextAndScrollToBottom(what + ': the power is cut, and comes back on by itself in a few seconds; '
                        + 'this log says when. The board then starts again and is checked before it can be used, which takes '
                        + 'one and a half to three minutes, by board. The terminal and the camera connect again by themselves; '
                        + 'if one does not, use its button under "Only this page".');
                    tell('The power is cut, and comes back on by itself in a few seconds. The board then starts again and '
                        + 'is checked before it can be used, which takes one and a half to three minutes, by board.');
                    restarting('Restarting: its power was cut');
                } else if (said(json[PiID], 'off', 'on')) {
                    // /snmp/toggle answers {"<port>": ["off", "on"]} where the request itself switched it back on
                    addTextAndScrollToBottom(what + ': the power was cut and restored. The board starts again and is '
                        + 'checked before it can be used, which takes one and a half to three minutes, by board. The terminal and the camera '
                        + 'connect again by themselves; if one does not, use its button under "Only this page".');
                    tell('The power was cut and restored. The board starts again and is checked before it can be used, '
                        + 'which takes one and a half to three minutes, by board.');
                    restarting('Restarting: its power was cut');
                } else if (what === 'reset') {
                    // anything else says neither that the power was cut nor that it was restored (site issue 310),
                    // an answer with no entry for this board's port included (issue 314)
                    const shown = JSON.stringify(json[PiID] !== undefined ? json[PiID] : body);
                    addTextAndScrollToBottom(what + ': the switch\'s answer was ' + shown
                        + ', which says neither that the power was cut nor that it was restored.');
                    tell('Not known whether the power was cut: the switch\'s answer was ' + shown
                        + '. Press Reset again only if the board has not come back in three minutes.');
                }
                console.log(body);
            });
        };
    };

    // Beside a button, the answer to pressing it: the log is far below the buttons on a phone, and holds everybody's
    // lines (#216 point 7, for this page).
    function answer(button){
        return function(text){ document.getElementById(button + '-answer').textContent = text; };
    };

    function addTextAndScrollToBottom(newText){
        const o = document.getElementById("log"+PiID);
        // UTC, as the camera's clock and the terminal's prompt beside it
        o.value += (new Date().toISOString().slice(11, 19) + ' UTC: ' + newText + '\n');
        o.scrollTop = o.scrollHeight; // Scroll to bottom
    };

    // The picture is the live view's (js/whep-live.js) or, without one, this player's: both start again. A live view
    // that has had a picture brings it back itself, and starts this player only at its live edge (site issue 333).
    // Otherwise the player is given its source again: video.js's set-source path, which starts a live stream at its
    // live edge; load() is not that path, and left a paused player's old playhead.
    function refresh_video_player(toLive){
        const id = "video-player"+PiID;
        const player = document.getElementById(id).player;
        const live = window.whepLive ? window.whepLive.restart(id, toLive) : false;
        if (player && !live) {
            const sources = player.currentSources ? player.currentSources() : [];
            if (sources && sources.length) { player.src(sources); }
        }
        return Boolean(player) || live;
    };

    // The terminal logs in again by loading its frame again: the frame's address holds the host, the user and the
    // title, and webssh logs in from it as it loads (webssh 1.6.3, static/js/main.js:850-853); the old page's socket
    // closes as it goes, and with it the gateway's ssh connection to the old boot. wssh.connect() is not enough: it
    // does nothing unless webssh's socket has closed (main.js:756), and a power cut closes nothing, so after a Reset
    // the page kept the old boot's screen (site issue 282 point 1). The button always does this; ssh-up does it only
    // after this page saw the board restart (wssh_back).
    //
    // webssh keeps its logins in one table per client address, and two logins from one address that start together
    // can lose one of them: its page shows the form and "Websocket authentication failed." (webssh/handler.py:
    // 499-557, site issue 284). ssh-up reaches every open page at once, so after a restart each page waits a random
    // part of RELOAD_SPREAD_MS first; and a frame that shows webssh's error is loaded again after RETRY_MS and a
    // random part of RELOAD_SPREAD_MS, at most RETRIES times, and then the visitor is told what to press. A retry
    // does not race: a login with its terminal open stays in its address's table (handler.py:551, as None), so a
    // later login from that address joins the table instead of starting another.
    const RELOAD_SPREAD_MS = 5000;
    const RETRY_MS = 4000;
    const RETRIES = 2;
    const WATCH_MS = 30000;  // a login takes 1 to 3 s (the gateway's wssh journal, 22 Dec 2026)
    let reloadTimer = null;
    let watchTimer = null;
    let retries = 0;
    let loadListener = false;  // one listener for the frame's loads, added at the first
    let awaitingLoad = false;  // the next load is one this page started: watch its login

    function wssh_reload(spread){
        clearTimeout(reloadTimer);
        clearTimeout(watchTimer);
        reloadTimer = null;
        retries = 0;
        if (spread) {
            reloadTimer = setTimeout(load_terminal, Math.random() * RELOAD_SPREAD_MS);
        } else {
            load_terminal();
        }
    };

    function load_terminal(){
        reloadTimer = null;
        clearTimeout(watchTimer);
        watchTimer = null;
        const frame = document.getElementById("wssh_if");
        if (!loadListener) {
            loadListener = true;
            frame.addEventListener('load', function(){
                if (awaitingLoad) {
                    awaitingLoad = false;
                    watch_login(frame, 0, false);
                }
            });
        }
        awaitingLoad = true;  // loads pressed in quick succession are watched once: a load ends them all
        frame.src = frame.src;
    };

    // What webssh's page shows: its terminal (an xterm in #terminal), its error (#status, with its form shown again:
    // static/js/main.js log_status), or neither yet. "unknown" when the frame cannot be read.
    function login_state(frame){
        let doc;
        try {
            doc = frame.contentDocument;
        } catch (error) {
            return 'unknown';
        }
        if (!doc) {
            return 'unknown';
        }
        if (doc.querySelector('#terminal .xterm') !== null) {
            return 'in';
        }
        const status = doc.getElementById('status');
        const form = doc.querySelector('.form-container');
        if (status !== null && status.textContent.trim() !== '' && form !== null && form.style.display !== 'none') {
            return 'failed';
        }
        return 'waiting';
    };

    // `seenIn`: the last look found a terminal. A refused login opens one for a moment (webssh's sock.onopen, then
    // its onclose disposes it and shows the error: main.js), so a terminal counts only when two looks a second
    // apart find it.
    function watch_login(frame, waited, seenIn){
        clearTimeout(watchTimer);
        watchTimer = null;
        const state = login_state(frame);
        if (state === 'in' && !seenIn) {
            watchTimer = setTimeout(function(){ watch_login(frame, waited + 1000, true); }, 1000);
        } else if (state === 'failed') {
            if (retries < RETRIES) {
                retries++;
                addTextAndScrollToBottom('terminal: it did not log in again; trying again (' + retries + ' of '
                    + RETRIES + ')');
                reloadTimer = setTimeout(load_terminal, RETRY_MS + Math.random() * RELOAD_SPREAD_MS);
            } else {
                addTextAndScrollToBottom('terminal: it did not log in again');
                answer('page')('The terminal did not log in again: press "Reconnect the terminal".');
            }
        } else if (state === 'waiting' && waited < WATCH_MS) {
            watchTimer = setTimeout(function(){ watch_login(frame, waited + 1000, false); }, 1000);
        }
    };

    // ssh-up comes after each start of ssh.service (fpgas.online-setup-pi onpi/fleet/stage-dropins/ssh-up.conf binds
    // its stage to ssh.service): a restart of sshd on a running board sends it as well, and must not end the
    // visitors' terminals. So the frame is loaded again only when this page saw the board go down in the last
    // DOWN_MS (a Reset, "offline", the start of a boot: went_down), whatever the line says by then; otherwise
    // wssh.connect(), which logs a frame in whose login failed while the board was down and leaves a live one alone.
    // A broker's restart (offline, then online within seconds) shortens the window to AFTER_BLIP_MS rather than
    // ending it: in a real boot the Pi's agent may be back online before sshd is up.
    const DOWN_MS = 600000;
    const AFTER_BLIP_MS = 120000;
    let downTimer = null;

    function went_down(ms = DOWN_MS){
        clearTimeout(downTimer);
        downTimer = setTimeout(function(){ downTimer = null; }, ms);
    };

    function wssh_back(){
        if (downTimer !== null) {
            clearTimeout(downTimer);
            downTimer = null;
            wssh_reload(true);
        } else {
            document.getElementById("wssh_if").contentWindow.wssh.connect();
        }
    };

    // The line under the title says how the board stands (#boot-check, which the server writes as the page loads).
    // It follows the board while this page is open: from a power cut or a new boot it says the board is restarting
    // and its last step, and when the boot check reports it is the server's line again, as a reload would show it
    // (site issue 282 point 2). The stages are the Pi's (fpgas.online-setup-pi onpi/fleet), which fleet.consumer
    // sends here as `status`.
    const BOOT_STARTS = new Set(["network-online", "pi-identified"]);  // once a boot: a running board sends neither
    const SETTLE_MS = 300000;  // the server's line again when no step has come for this long
    const BLIP_MS = 60000;  // "offline" is shown only when no "online" follows within this
    let since = null;  // what the board is doing and since when, while this page says it; null: the server's line
    let settleTimer = null;
    let offlineTimer = null;
    let asked = 0;  // the server's line last asked for: an older answer, or one after a new state began, is dropped
    // Right after a boot check reports, the site may not offer the board yet: it goes by the Pi's own word as well,
    // which can come up to a minute later (an earlier boot's will taken for this one's: site issue 286). So a "not
    // offered" answer within CHECKED_MS of the report, or one the page cannot read, is asked again every RECHECK_MS,
    // and the line says what the page knows (the check finished) until the site's own line comes, or CHECKED_MS pass
    // and it says what the site says.
    // The report carries no result, so the line does not say the check passed.
    const CHECKED_MS = 120000;
    const RECHECK_MS = 5000;
    let recheckTimer = null;

    function utc_now(){
        return new Date().toISOString().slice(11, 19);
    };

    function state_line(){
        return document.getElementById("boot-check");
    };

    function show_state(last, settle_ms = SETTLE_MS){
        const line = state_line();
        if (line === null || since === null) {
            return;
        }
        // a step's time is when this page heard of it, not when it happened (site issue 311): a boot's first step comes
        // when its agent starts. An offline says when the Pi was last heard from, when the site says (follow_board)
        line.textContent = since + (last ? '; last step: ' + last + ', heard at ' + utc_now() + ' UTC' : '')
            + '. This line says when it is ready again.';
        clearTimeout(settleTimer);
        settleTimer = setTimeout(server_state, settle_ms);
    };

    function restarting(what){
        went_down();
        clearTimeout(offlineTimer);
        offlineTimer = null;
        clearTimeout(recheckTimer);
        recheckTimer = null;
        if (since === null || !since.startsWith('Restarting')) {
            since = what + ' at ' + utc_now() + ' UTC';
        }
        show_state();
    };
    // What the gateway said of the port's power in its last cut, while the line says it (follow_power): the times
    // the switch answered, "HH:MM:SS". `due`: when the gateway switches the power back on by itself; `on`: when it
    // did; `failed`: when the switch did not confirm that on. null: the line goes by the page's own clock.
    let powerCut = null;
    function epoch_clock(epoch){
        return (typeof epoch === 'number' && isFinite(epoch) && epoch > 0)
            ? new Date(epoch * 1000).toISOString().slice(11, 19) : null;
    };
    function cut_words(){
        const cut = powerCut;
        return 'Restarting: its power was cut at ' + cut.at + ' UTC' + (
            cut.on ? ' and switched on again at ' + cut.on + ' UTC'
            : cut.failed ? '; the switch did not confirm switching it back on at ' + cut.failed
                + ' UTC, and the site tries again'
            : cut.due ? ', and comes back on by itself at ' + cut.due + ' UTC' : '');
    };
    // `power`: what fpgas.online-poe says happened to the port's power, on its power cycle lines ({"event": "off",
    // "at", "due"}, {"event": "on", "at", "by"}, {"event": "on-failed", "at"}: poe's README, "What a board page can
    // state of a power cycle"). Every page open on the board gets it, so each says when the power was cut, by the
    // switch's answer and not by when the line reached it (site issue 304), and that it comes back on by itself, and
    // when (issue 305). An on is said only from the gateway's line that it happened.
    function follow_power(power){
        const at = epoch_clock(power.at);
        if (at === null) {
            return;
        }
        if (power.event === 'off') {
            went_down();
            clearTimeout(offlineTimer);
            offlineTimer = null;
            clearTimeout(recheckTimer);
            recheckTimer = null;
            powerCut = { at: at, due: epoch_clock(power.due) };
            since = cut_words();
            show_state();
            // the camera's live view: its "no picture" box says the power was cut, and when (js/whep-live.js)
            if (window.whepLive && window.whepLive.cut) { window.whepLive.cut("video-player"+PiID, at); }
        } else if ((power.event === 'on' || power.event === 'on-failed') && powerCut !== null) {
            // powerCut is set only with the line it words, which nothing else replaces while it is set: restarting()
            // keeps a "Restarting" line, "Offline" comes only from the server's line (since === null), and
            // server_state() forgets both together. So an on is said only on the line of the cut this page saw.
            if (power.event === 'on') {
                powerCut.on = at;
            } else {
                powerCut.failed = at;
            }
            since = cut_words();
            show_state();
        }
    };

    // `checked`: the boot check has just reported (fpga-verified), so a "not offered" answer is asked again for a while.
    function server_state(checked = false){
        clearTimeout(settleTimer);
        settleTimer = null;
        clearTimeout(offlineTimer);
        offlineTimer = null;
        clearTimeout(recheckTimer);
        recheckTimer = null;
        since = null;
        powerCut = null;
        const line = state_line();
        if (line === null) {
            return;
        }
        const mine = ++asked;
        const current = function(){ return mine === asked && since === null; };
        let rechecks = checked ? CHECKED_MS / RECHECK_MS : 0;
        const finished = checked ? utc_now() : null;
        const say = function(text){
            if (current()) {
                line.textContent = text + ' (' + utc_now() + ' UTC): load this page again'
                    + (text.startsWith('The board is not offered') ? ' to see why.' : '.');
            }
        };
        // within the two minutes after a report, an answer that is not the site's line is asked again
        const again = function(){
            if (rechecks <= 0) {
                return false;
            }
            if (current()) {
                rechecks--;
                line.textContent = 'Its boot check finished at ' + finished + " UTC; this line shows the board's "
                    + 'state within two minutes.';
                recheckTimer = setTimeout(ask, RECHECK_MS);
            }
            return true;
        };
        const ask = function(){
          recheckTimer = null;
          fetch(window.location.pathname + window.location.search, { cache: 'no-store' })
          .then(function(response){
            if (response.status === 404) {  // the page of a board that is not offered just now (away.py)
                if (!again()) {
                    say('The board is not offered just now');
                }
                return;
            }
            if (!response.ok) {
                if (!again()) {
                    say("Could not read the board's state");
                }
                return;
            }
            return response.text().then(function(html){
                const fresh = new DOMParser().parseFromString(html, 'text/html').getElementById('boot-check');
                if (fresh === null) {
                    if (!again()) {
                        say("Could not read the board's state");
                    }
                } else if (current()) {
                    line.innerHTML = fresh.innerHTML;
                }
            });
          })
          .catch(function(){
              if (!again()) {
                  say("Could not read the board's state");
              }
          });
        };
        ask();
    };

    // `cause`: the gateway's lease record says why the port's lease was released. "power-cycle" is published only
    // when the switch confirmed the port off (fpgas.online-poe snmp_switch/views.py, release_lease), by the gateway's
    // release script, and the site takes only the causes it knows (fleet.services.LEASE_CAUSES); a visitor's line
    // carries no status (pistat.consumers). So every page open on the board says "Restarting" from the power cut,
    // not only the page that pressed Reset.
    // `heard`: with an offline, when the Pi last spoke (ISO 8601, fleet.consumer._bridge), which the page cannot know:
    // the will comes about 90 s later (site issue 311). Without it (a site from before), the line says when it noticed.
    function follow_board(status, cause, heard){
        if (status === 'lease' && cause === 'power-cycle') {
            restarting('Restarting: its power was cut');
        } else if (status === 'fpga-verified') {
            server_state(true);
        } else if (status.startsWith('offline')) {
            went_down();
            const last = typeof heard === 'string' && !isNaN(Date.parse(heard))
                ? new Date(heard).toISOString().slice(11, 19) : null;
            const offline = last !== null ? 'Offline: its Raspberry Pi was last heard from at ' + last + ' UTC'
                : 'Offline: its Raspberry Pi stopped answering; noticed at ' + utc_now() + ' UTC';
            // a deploy restarts the site's broker, and every Pi is offline and online again within seconds,
            // without a restart: "Offline" only when that is not what this is
            if (since === null && offlineTimer === null) {
                offlineTimer = setTimeout(function(){
                    offlineTimer = null;
                    since = offline;
                    show_state();
                }, BLIP_MS);
            } else if (since !== null) {
                // a new offline carries its own last-heard time; with none, the first notice stands
                if (since.startsWith('Offline') && last !== null) {
                    since = offline;
                }
                show_state(status);
            }
        } else if (status === 'online' && since === null) {
            if (offlineTimer !== null && downTimer !== null) {
                went_down(AFTER_BLIP_MS);
            }
            clearTimeout(offlineTimer);  // back within BLIP_MS: nothing to say
            offlineTimer = null;
        } else if (status === 'online' && since.startsWith('Offline')) {
            show_state(status, BLIP_MS);  // the server's line again soon, unless a boot starts
        } else if (BOOT_STARTS.has(status) && (since === null || !since.startsWith('Restarting'))) {
            restarting('Restarting: its Raspberry Pi was first heard from again');
        } else if (since !== null && status !== 'lease' && status !== 'port') {
            if (since.startsWith('Restarting')) {
                went_down();  // a boot's step: its ssh-up may come more than DOWN_MS after the Reset
            }
            show_state(status);
        }
    };

    function pi_ping(){

        // the replies come by the log's socket, to everyone with the page open
        const tell = answer('ping');
        addTextAndScrollToBottom('ping: asking the Raspberry Pi');
        tell('Asking its Raspberry Pi…');
        fetch('/pistat/ping/'+PiName, {
          method: 'POST',
          }
        )
          .then(function(response){
            if (!response.ok) {
                addTextAndScrollToBottom('ping failed (' + response.status + ')' + (response.status === 404
                    ? ': the board is not offered just now. Load this page again: it says why, and when it is back.' : ''));
                tell(response.status === 404 ? 'Not asked: the board is not offered just now.'
                    : 'The site did not ask: HTTP ' + response.status + '.');
                return;
            }
            return response.json().then(function(json){
                console.log(json);
                // `ping`'s own lines: one "64 bytes from ..." for each answer
                tell(json.stdouts.some((line) => line.includes(' bytes from '))
                    ? 'Its Raspberry Pi answered.' : 'Its Raspberry Pi did not answer.');
            });
          })
          .catch(function(error){
            addTextAndScrollToBottom('ping failed: ' + error);
            tell('The ping failed: the site gave no answer that can be read.');
          });
    };

    // The log socket reconnects by itself: 1 s after it drops, doubling up
    // to 30 s while the server stays unreachable. The delay only goes back
    // to 1 s once a connection has stayed up for 30 s, so a server that
    // accepts and then drops every socket gets the backoff too, not one
    // reconnect (and one SNMP status query) a second. Messages sent while
    // it is down are queued and go out when it is back.
    let logSocket = null;
    let retryTimer = null;
    let retryDelay = 1000;
    let stableTimer = null;
    const pending = [];
    // The heartbeat (site issue 308). A socket can die without closing (a laptop that slept, a network that changed):
    // the browser then neither closes it nor tells the page, and browsers do not show the server's pings to a page.
    // So while its socket is open the page sends {"heartbeat": n}, and the site answers it to this page only
    // (pistat.consumers). A heartbeat goes HEARTBEAT_MS after the last answer, and a socket that has not answered
    // within ANSWER_MS is taken as dead: the page says so in its log and connects again, with the backoff. A dead
    // socket is so noticed at most HEARTBEAT_MS + ANSWER_MS (35 s) after its last answer. An answer takes
    // milliseconds, so ANSWER_MS leaves room for a busy site or a slow phone; and a board takes one and a half to three
    // minutes to start again, so a socket that dies at a Reset is replaced while its boot's steps are still to come.
    const HEARTBEAT_MS = 25000;
    const ANSWER_MS = 10000;
    let beatTimer = null;  // the next heartbeat
    let answerTimer = null;  // the end of the wait for the last one's answer
    let beat = 0;  // the last heartbeat's number
    let heardAt = null;  // when the socket was last heard from (opened, or answered a heartbeat): "HH:MM:SS"
    function stop_heartbeat(){
        clearTimeout(beatTimer);
        beatTimer = null;
        clearTimeout(answerTimer);
        answerTimer = null;
    };
    function next_heartbeat(socket){
        stop_heartbeat();
        heardAt = utc_now();
        beatTimer = setTimeout(function(){
            beatTimer = null;
            if (socket !== logSocket || socket.readyState !== WebSocket.OPEN) {
                return;
            }
            beat = (beat + 1) % 2147483648;
            socket.send(JSON.stringify({ 'heartbeat': beat }));
            answerTimer = setTimeout(function(){ answerTimer = null; dead(socket); }, ANSWER_MS);
        }, HEARTBEAT_MS);
    };
    // `socket` did not answer its heartbeat: never silently, the page says so and connects again, once, with the
    // backoff. It is no longer logSocket, so its own close, when it comes, does nothing.
    function dead(socket){
        if (socket !== logSocket) {
            return;
        }
        stop_heartbeat();
        clearTimeout(stableTimer);
        logSocket = null;
        socket.close();
        addTextAndScrollToBottom('status log: no answer from the site since ' + heardAt + ' UTC; connecting again in '
            + retryDelay / 1000 + ' s. Lines sent in between may be missing.');
        retryTimer = setTimeout(connect, retryDelay);
        retryDelay = Math.min(retryDelay * 2, 30000);
    };
    // Waiting for the log's socket to open (when_open): each is called once, by onopen or at its cap.
    const openWaiters = [];
    // The longest a Reset waits for the socket to open before it is sent anyway: a site whose socket does not open
    // still gets its Reset, and this page then misses the gateway's lines, as before.
    const OPEN_WAIT_MS = 3000;
    function socket_open(){
        return logSocket !== null && logSocket.readyState === WebSocket.OPEN;
    };
    // `fn` once the log's socket is open (at once if it is), or after OPEN_WAIT_MS. The server joins a socket to the
    // board's group before it accepts it (pistat.consumers), so from onopen on the socket gets every line sent to the
    // board's page.
    function when_open(fn){
        if (socket_open()) {
            fn();
            return;
        }
        let done = false;
        const go = function(){
            if (!done) {
                done = true;
                clearTimeout(cap);
                fn();
            }
        };
        const cap = setTimeout(go, OPEN_WAIT_MS);
        openWaiters.push(go);
    };

    function send(message){
        const payload = JSON.stringify({ 'message': message });
        if (logSocket !== null && logSocket.readyState === WebSocket.OPEN) {
            logSocket.send(payload);
        } else {
            pending.push(payload);
        }
    };

    function connect(){

        clearTimeout(retryTimer);
        retryTimer = null;
        clearTimeout(stableTimer);
        stop_heartbeat();
        if (logSocket !== null) {
            // Replaced on purpose: its onclose sees it is no longer
            // logSocket and does not schedule a reconnect of its own.
            logSocket.close();
        }

        const socket = new WebSocket(
            'WSS://'
            + window.location.host
            + '/ws/pistat/'
            + PiName
            + '/'
        );
        logSocket = socket;

        socket.onopen = function(e) {
            if (socket !== logSocket) {
                return;
            }
            stableTimer = setTimeout(function() { retryDelay = 1000; }, 30000);
            next_heartbeat(socket);
            addTextAndScrollToBottom("socket connected");
            // show PoE on/off status on page (re)load.
            check_status();
            while (pending.length > 0) {
                socket.send(pending.shift());
            }
            while (openWaiters.length > 0) {
                openWaiters.shift()();
            }
        };

        socket.onclose = function(e) {
            if (socket !== logSocket) {
                return;
            }
            clearTimeout(stableTimer);
            stop_heartbeat();
            const errortext = 'socket closed, reconnecting in ' + retryDelay / 1000 + ' s.';
            console.error(errortext);
            addTextAndScrollToBottom(errortext);
            retryTimer = setTimeout(connect, retryDelay);
            retryDelay = Math.min(retryDelay * 2, 30000);
        };

        socket.onmessage = function(e) {
            const data = JSON.parse(e.data);
            if (data.heartbeat !== undefined) {  // the site's answer to this page's heartbeat: not a line of the log
                if (socket === logSocket && data.heartbeat === beat && answerTimer !== null) {
                    next_heartbeat(socket);
                }
                return;
            }
            addTextAndScrollToBottom(data.message);

            // reconnect UI clients to the server(s)
            // `status` is a boot stage the Pi's fleet agent reported
            // (fpgas.online-setup-pi onpi/fleet); a visitor's line has none
            if (data.status == "ssh-up") {
                try {
                    wssh_back();
                } catch (error) {  // a page without a terminal: the rest of the line's work still happens
                    console.error(error);
                }
            };
            if (data.status == "cam-streaming") {
                   refresh_video_player(false);
            };
            if (typeof data.status === 'string') {
                follow_board(data.status, data.cause, data.heard);
            };
            if (data.power !== null && typeof data.power === 'object') {
                follow_power(data.power);
            };
        };

    };

    function check_status(){

        // for this page's own log: every page asks as it loads
        addTextAndScrollToBottom('checking status: '+PiID);

        fetch('/snmp/status', {
          method: 'POST',
          headers: { "Content-type": "application/json; charset=UTF-8" },
          body: poe_body()
          }
        )
          .then(show_poe_result('status'))
          .catch((error) => addTextAndScrollToBottom('status failed: ' + error));
    };

    document.getElementById('reconnect'+PiID).onclick = function(e) {
        connect();
        answer('page')('The status log is connecting again.');
    };

    document.getElementById('reset'+PiID).onclick = function(e) {

        e.preventDefault();

        if (!confirm("Reset this board? Everyone using it will be interrupted, and the files on its Raspberry Pi, "
                     + "uploads included, will be lost.")) {
            return;
        }

        // A socket that is open is kept: replacing it leaves the board's group for a moment, and the gateway's
        // "snmp: set power off" line, sent about half a second after the Reset, then reached every page but this
        // one (site issue 302). One that is not open is made again now, rather than whenever the backoff would
        // next retry, and the Reset waits for it to open (at most OPEN_WAIT_MS), so none of the lines are missed.
        if (!socket_open()) {
            connect();
        }

        // to everyone with the page open: their terminal is about to go
        send('pressed Reset');
        const tell = answer('reset');
        tell('Cutting the power…');

        when_open(function(){
            fetch('/snmp/toggle', {
              method: 'POST',
              headers: { "Content-type": "application/json; charset=UTF-8" },
              body: poe_body()
              }
            )
              .then(show_poe_result('reset', tell))
              .catch(function(error){
                addTextAndScrollToBottom('reset failed: ' + error);
                tell('The site gave no answer that can be read: the power may or may not have been cut.');
              });
        });
    };

    document.getElementById('status'+PiID).onclick = function(e) {
        e.preventDefault();
        check_status();
    };

    document.getElementById('log-submit'+PiID).onclick = function(e) {
        const o = document.getElementById('log-text'+PiID);
        if (o.value.trim() === '') { return; }  // nothing to say to everyone
        send(o.value);
        o.value = '';
    };

    connect();

    document.getElementById('log-text'+PiID).onkeyup = function(e) {
        if (e.key === 'Enter') {  // enter, return
            document.getElementById('log-submit'+PiID).click();
        }
    };

    document.getElementById("refresh-video-player"+PiID).onclick = function(e) {
        answer('page')(refresh_video_player(true)
            ? 'The video starts again: the picture is back in a few seconds if the camera sends one.'
            : 'The video has not started yet: load this page again.');
    };

    document.getElementById("wssh-connect").onclick = function(e) {
        try {
            wssh_reload(false);
            answer('page')('The terminal is connecting again.');
        } catch (error) {  // its frame has not loaded, or could not
            console.error(error);
            answer('page')('The terminal has not loaded: load this page again.');
        }
    };

    document.getElementById("pi-ping").onclick = function(e) {
    	pi_ping();
    };

};
