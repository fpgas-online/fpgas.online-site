"use strict";

/*
 * Reset on the page of a board that is not offered and does not come back by
 * itself (visitor/away.html, the states gone, stuck and failed).
 *
 * <button id="away-reset" data-port data-switch data-page data-state
 * data-again>: the switch port ("" for the switch at a flat site), the
 * address of the board's page, the state this page was made for and the
 * seconds between two looks. After the power was cut that page is read again
 * until it says something else, and then opened: that is the page of a board
 * that restarts, usually, which waits by itself. The answer stands in
 * #away-answer.
 */
(function () {
  const GIVE_UP_MS = 15 * 60 * 1000; // as long as the site waits for a restart (fleet.services.RESTART_WITHIN)
  const LOOK_MS = 20 * 1000; // a look that takes longer has failed

  const button = document.getElementById("away-reset");
  if (!button) return;
  const says = (text) => { document.getElementById("away-answer").textContent = text; };

  // whether the board's page is another one now; a site that does not answer has not changed
  async function changed() {
    let r;
    let html;
    try {
      r = await fetch(button.dataset.page, { cache: "no-store", signal: AbortSignal.timeout(LOOK_MS) });
      html = await r.text();
    } catch {
      return false;
    }
    if (r.ok) return true; // the board is offered
    if (r.status !== 404) return false;
    const now = new DOMParser().parseFromString(html, "text/html").getElementById("away-reset");
    return !now || now.dataset.state !== button.dataset.state;
  }

  function wait() {
    const until = Date.now() + GIVE_UP_MS;
    let looking = false;
    const timer = setInterval(async () => {
      if (looking) return;
      looking = true;
      const other = await changed();
      looking = false;
      if (other) {
        clearInterval(timer);
        location.href = button.dataset.page;
      } else if (Date.now() >= until) {
        clearInterval(timer);
        button.disabled = false;
        says("The board has not come back. Somebody at the site has to look at it: please use another board.");
      }
    }, Number(button.dataset.again) * 1000);
  }

  button.addEventListener("click", async () => {
    if (!confirm("Reset this board? Everyone using it will be interrupted, and the files on its Raspberry Pi, uploads included, will be lost.")) return;
    button.disabled = true;
    says("Cutting the power…");
    const port = { port: Number(button.dataset.port) };
    if (button.dataset.switch !== "") port.switch = Number(button.dataset.switch);
    let r;
    let answer;
    try {
      r = await fetch("/snmp/toggle", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(port),
      });
      answer = await r.json();
    } catch (e) {
      console.error(e);
      button.disabled = false;
      says("The site gave no answer that can be read: the power may or may not have been cut.");
      return;
    }
    if (r.status === 429) {
      // somebody else's reset: another one now would cut the start short
      says("Somebody reset this board a moment ago. This page goes on by itself when the board answers.");
      wait();
      return;
    }
    if (!r.ok) {
      console.error(r.status, answer);
      button.disabled = false;
      // a refusal says why as {"error": ...}; any other body is shown as it came (site issue 318)
      const why = answer !== null && typeof answer === "object" && answer.error !== undefined ? answer.error : JSON.stringify(answer);
      says(`The reset did not work: ${why}`);
      return;
    }
    // the two states the switch reported for the port, after "off" and after "on": a cut and an on are said only from
    // exactly ["off", "pending"] (the gateway switches it back on by itself after a pause) or ["off", "on"] (site issue 310)
    const states = answer !== null && typeof answer === "object" ? Object.values(answer)[0] : undefined;
    const exactly = (off, on) => Array.isArray(states) && states.length === 2 && states[0] === off && states[1] === on;
    if (exactly("off", "pending")) {
      says("The power is cut, and comes back on by itself in a few seconds. If that helps, the board is back in about five minutes, its check included. This page goes on by itself when the board answers.");
      wait();
      return;
    }
    if (exactly("off", "on")) {
      says("The power was cut and restored. If that helps, the board is back in about five minutes, its check included. This page goes on by itself when the board answers.");
      wait();
      return;
    }
    console.error(answer);
    button.disabled = false;
    if (Array.isArray(states) && states[0] === "on") {
      says("The reset did not work: the switch did not cut the power.");
      return;
    }
    says(`Not known whether the power was cut: the site's answer was ${JSON.stringify(answer)}. Press Reset again only if the board has not come back in five minutes.`);
  });
})();
