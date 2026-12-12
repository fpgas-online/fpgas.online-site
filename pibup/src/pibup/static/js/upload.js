// upload.js: the upload form (pibup/templates/upload_form.html) without leaving the page.
//
// The form's own POST ends on another page, and leaving a board's page ends its terminal. Here the file goes by
// fetch, one at a time, and the answer stands beside the form. Asked for JSON, /pibup/upload answers
// {"host", "file", "size"}, or {"error": ...} with a 4xx or 5xx: those words are shown as they are.
(function () {
    const form = document.getElementById('upform');
    const answer = document.getElementById('upload-answer');
    const button = form.querySelector('input[type=submit]');
    const most = Number(form.dataset.maxMb);
    // the web server's limit is on the whole request: the file and what the form puts around it
    const FORM_BYTES = 4096;
    const UNKNOWN = 'The file may not have arrived whole: upload it again.';
    let sending = false;

    function size(bytes) {
        if (bytes < 1024) return bytes + ' bytes';
        if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
        return (bytes / 1024 / 1024).toFixed(1) + ' MB';
    }

    function say(text, failed) {
        answer.textContent = text;
        answer.className = failed ? 'upload-error' : '';
        answer.setAttribute('role', failed ? 'alert' : 'status');
    }

    async function send(body) {
        let response;
        try {
            response = await fetch(form.action, {
                method: 'POST', body: body, headers: { 'Accept': 'application/json' },
            });
        } catch (error) {
            console.error(error);
            throw new Error('The connection to the site broke before it answered. ' + UNKNOWN);
        }
        const said = 'The site answered ' + (response.status + ' ' + response.statusText).trim() + '.';
        if (response.status === 413) throw new Error(said + ' The file is too large.');
        if (response.status === 403) throw new Error(said + ' Reload this page and try again.');
        const type = response.headers.get('Content-Type') || '';
        if (!type.startsWith('application/json')) throw new Error(said);  // the web server's answer, not the upload's
        let json;
        try {
            json = await response.json();
        } catch (error) {
            console.error(error);
            throw new Error('The answer of the site cannot be read. ' + UNKNOWN);
        }
        if (!response.ok) throw new Error(json.error || said);
        return json;
    }

    form.addEventListener('submit', async function (e) {
        e.preventDefault();
        if (sending) return;
        const file = form.querySelector('input[type=file]').files[0];
        if (file.size > most * 1024 * 1024 - FORM_BYTES) {  // the web server would cut the connection, with no words
            say('Upload failed. ' + file.name + ' is ' + size(file.size) + ', and a file has to be smaller than ' + most
                + ' MB.', true);
            return;
        }
        // not `disabled`: that takes the focus off the button, and a keyboard user back to the top of the page
        sending = true;
        button.setAttribute('aria-disabled', 'true');
        say('Uploading ' + file.name + ' (' + size(file.size) + ')…', false);
        try {
            const done = await send(new FormData(form));
            say('Uploaded: ' + done.file + ' (' + size(done.size) + ") is on the board's Raspberry Pi now, in Uploads. "
                + 'It is not in the FPGA yet. ', false);
            answer.append(document.getElementById('upload-next').content.cloneNode(true));
        } catch (error) {
            say('Upload failed. ' + error.message, true);
        } finally {
            sending = false;
            button.removeAttribute('aria-disabled');
        }
    });
})();
