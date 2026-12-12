"use strict";

/*
 * A "copy" button beside every command a board page shows (<pre class="copy">).
 *
 * The commands are plain text without this script; the button is added only
 * where it can work. It says "copied" for two seconds, or that the browser
 * refused, so a visitor never pastes something else by mistake.
 */

(function () {
  const SAID_MS = 2000;

  function add(pre) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "copy-command";
    button.textContent = "copy";
    let back = null;
    const say = (text) => {
      button.textContent = text;
      clearTimeout(back);
      back = setTimeout(() => { button.textContent = "copy"; }, SAID_MS);
    };
    button.addEventListener("click", () => {
      navigator.clipboard.writeText(pre.textContent.trim())
        .then(() => say("copied"), () => say("not copied: select the text"));
    });
    pre.insertAdjacentElement("afterend", button);
  }

  function start() {
    // only on an https page (or localhost) does a browser have a clipboard to write to
    if (!navigator.clipboard) return;
    document.querySelectorAll("pre.copy").forEach(add);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
