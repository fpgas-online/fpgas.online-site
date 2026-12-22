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
    function show_poe_result(what, tell = function(){}){
        return function(response){
            return response.json().then(function(json){
                if (!response.ok) {
                    addTextAndScrollToBottom(what + ' failed (' + response.status + '): ' + json.error);
                    tell('The ' + what + ' did not work: ' + json.error);
                } else if (json.state !== undefined) {
                    addTextAndScrollToBottom(what + ': PoE ' + json.state);
                } else if (Array.isArray(json[PiID])) {
                    // /snmp/toggle answers {"<port>": ["off", "on"]}
                    addTextAndScrollToBottom(what + ': the power was cut and restored. The board is back in about two '
                        + 'minutes, and is then checked before it can be used. The terminal and the camera connect '
                        + 'again by themselves; if one does not, use its button under "Only this page".');
                    tell('The power was cut and restored. The board is back in about two minutes, and is then checked '
                        + 'before it can be used.');
                    restarting('Restarting: its power was cut');
                }
                console.log(json);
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

    // The picture is the live view's (js/whep-live.js) or, without one, this player's: both start again.
    function refresh_video_player(toLive){
        const id = "video-player"+PiID;
        const player = document.getElementById(id).player;
        if (player) { player.load(); }
        const live = window.whepLive ? window.whepLive.restart(id, toLive) : false;
        return Boolean(player) || live;
    };

    // The terminal logs in again by loading its frame again: the frame's address holds the host, the user and the
    // title, and webssh logs in from it as it loads (webssh 1.6.3, static/js/main.js:850-853); the old page's socket
    // closes as it goes, and with it the gateway's ssh connection to the old boot. Not wssh.connect(): it does nothing
    // unless webssh's socket has closed (main.js:756), and a power cut closes nothing, so after a Reset the page kept
    // the old boot's screen (site issue 282 point 1).
    function wssh_connect(){
        const frame = document.getElementById("wssh_if");
        frame.src = frame.src;
    };

    // The line under the title says how the board stands (#boot-check, which the server writes as the page loads).
    // It follows the board while this page is open: from a power cut or a new boot it says the board is restarting
    // and its last step, and when the boot check reports it is the server's line again, as a reload would show it
    // (site issue 282 point 2). The stages are the Pi's (fpgas.online-setup-pi onpi/fleet), which fleet.consumer
    // sends here as `status`.
    const BOOT_STARTS = new Set(["network-online", "pi-identified"]);  // once a boot: a running board sends neither
    let since = null;  // what the board is doing and since when, while this page says it; null: the server's line
    let settleTimer = null;

    function utc_now(){
        return new Date().toISOString().slice(11, 19);
    };

    function state_line(){
        return document.getElementById("boot-check");
    };

    function show_state(last){
        const line = state_line();
        if (line === null || since === null) {
            return;
        }
        line.textContent = since + (last ? '; last step: ' + last + ' at ' + utc_now() + ' UTC' : '')
            + '. This line says when it is ready again.';
        // the server's line again if no result comes: a deploy restarts the site's broker, and every Pi goes
        // offline and online again without a restart
        clearTimeout(settleTimer);
        settleTimer = setTimeout(server_state, 300000);
    };

    function restarting(what){
        if (since === null || !since.startsWith('Restarting')) {
            since = what + ' at ' + utc_now() + ' UTC';
        }
        show_state();
    };

    function server_state(){
        clearTimeout(settleTimer);
        settleTimer = null;
        since = null;
        const line = state_line();
        if (line === null) {
            return;
        }
        const failed = function(){
            line.textContent = "Could not read the board's state (" + utc_now() + ' UTC): load this page again.';
        };
        fetch(window.location.pathname + window.location.search, { cache: 'no-store' })
          .then(function(response){
            if (!response.ok) {
                failed();
                return;
            }
            return response.text().then(function(html){
                const fresh = new DOMParser().parseFromString(html, 'text/html').getElementById('boot-check');
                if (fresh === null) {  // the page of a board that is not offered (away.py) has no such line
                    line.textContent = 'The board is not offered just now (' + utc_now()
                        + ' UTC): load this page again to see why.';
                } else {
                    line.innerHTML = fresh.innerHTML;
                }
            });
          })
          .catch(failed);
    };

    function follow_board(status){
        if (status === 'fpga-verified') {
            server_state();
        } else if (status.startsWith('offline') && since === null) {
            since = 'Offline: its Raspberry Pi stopped answering at ' + utc_now() + ' UTC';
            show_state();
        } else if (BOOT_STARTS.has(status) && (since === null || !since.startsWith('Restarting'))) {
            restarting('Restarting: its Raspberry Pi started again');
        } else if (since !== null && status !== 'lease' && status !== 'port') {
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
            addTextAndScrollToBottom("socket connected");
            // show PoE on/off status on page (re)load.
            check_status();
            while (pending.length > 0) {
                socket.send(pending.shift());
            }
        };

        socket.onclose = function(e) {
            if (socket !== logSocket) {
                return;
            }
            clearTimeout(stableTimer);
            const errortext = 'socket closed, reconnecting in ' + retryDelay / 1000 + ' s.';
            console.error(errortext);
            addTextAndScrollToBottom(errortext);
            retryTimer = setTimeout(connect, retryDelay);
            retryDelay = Math.min(retryDelay * 2, 30000);
        };

        socket.onmessage = function(e) {
            const data = JSON.parse(e.data);
            addTextAndScrollToBottom(data.message);

            // reconnect UI clients to the server(s)
            // `status` is a boot stage the Pi's fleet agent reported
            // (fpgas.online-setup-pi onpi/fleet); a visitor's line has none
            if (data.status == "ssh-up") {
                try {
                    wssh_connect();
                } catch (error) {  // a page without a terminal: the rest of the line's work still happens
                    console.error(error);
                }
            };
            if (data.status == "cam-streaming") {
                   refresh_video_player(false);
            };
            if (typeof data.status === 'string') {
                follow_board(data.status);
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

        // A fresh socket now, rather than whenever the backoff would next
        // retry, so none of the boot messages are missed.
        connect();

        // to everyone with the page open: their terminal is about to go
        send('pressed Reset');
        const tell = answer('reset');
        tell('Cutting the power…');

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
            wssh_connect();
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
