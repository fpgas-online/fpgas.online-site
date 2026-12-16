"use strict";

/*
 * The camera box takes the shape of the picture.
 *
 * The board page's .camera box starts at the shape the cameras send, 32:27
 * (640x540 and 1280x1080 both are), from the page's style sheet. When a
 * <video> inside it - the video.js player or whep-live.js's live view - learns
 * its picture's size, the box takes that size's shape, so a camera that sends
 * another shape fills the box too and no black bars are left above and below.
 * Media events do not bubble, so the box listens in the capture phase.
 */
(function () {
  function shape(event) {
    const video = event.target;
    if (!video || video.tagName !== "VIDEO" || !video.videoWidth || !video.videoHeight) return;
    const box = video.closest(".camera");
    if (box) box.style.aspectRatio = `${video.videoWidth} / ${video.videoHeight}`;
  }

  function attach() {
    for (const box of document.querySelectorAll(".camera")) {
      box.addEventListener("loadedmetadata", shape, true);
      box.addEventListener("resize", shape, true);
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", attach);
  else attach();
})();
