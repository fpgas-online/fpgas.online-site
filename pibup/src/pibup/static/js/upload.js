// upload.js: the upload form (pibup/templates/upload_form.html) without leaving the page.
//
// The form's own POST ends on another page, and leaving a board's page ends its terminal. Here the file goes by
// fetch, the button is held meanwhile, and the answer stands beside the form. Asked for JSON, /pibup/upload answers
// {"host", "file", "size"}, or {"error": ...} with a 4xx or 5xx: those words are shown as they are.
(function () {
    const form = document.getElementById('upform');
    const answer = document.getElementById('upload-answer');
    const button = form.querySelector('input[type=submit]');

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
            throw new Error('The connection to the site broke before it answered.');
        }
        const type = response.headers.get('Content-Type') || '';
        if (!type.startsWith('application/json')) {  // the web server's own answer, not the upload's
            throw new Error('The site answered ' + (response.status + ' ' + response.statusText).trim() + '.');
        }
        const json = await response.json();
        if (!response.ok) throw new Error(json.error);
        return json;
    }

    form.addEventListener('submit', async function (e) {
        e.preventDefault();
        const file = form.querySelector('input[type=file]').files[0];
        const most = Number(form.dataset.maxMb);
        if (file.size > most * 1024 * 1024) {  // the web server would cut the connection, with no words
            say('Upload failed. ' + file.name + ' is ' + size(file.size) + ', and at most ' + most
                + ' MB can be uploaded.', true);
            return;
        }
        button.disabled = true;
        say('Uploading ' + file.name + ' (' + size(file.size) + ')…', false);
        try {
            const done = await send(new FormData(form));
            say('Uploaded: ' + done.file + ' (' + size(done.size) + ") is on the board's Raspberry Pi now, in Uploads. "
                + 'It is not in the FPGA yet. ', false);
            form.querySelectorAll('a.load-link').forEach(function (link) {
                answer.append(link.cloneNode(true), ' ');
            });
        } catch (error) {
            say('Upload failed. ' + error.message, true);
        } finally {
            button.disabled = false;
        }
    });
})();
