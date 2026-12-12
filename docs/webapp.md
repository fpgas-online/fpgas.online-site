---
type: landing
owner: fpgas.online-site maintainers
reader: someone who runs a site
review: 2027-01-12
---

# The web application

The web application is one Django project that serves a site's board pages, Tiny Tapeout pages and management pages.
The playbooks of fpgas.online-infra install it on the site's gateway, behind nginx.

(applications)=
(camera-streams)=
- [The parts of the web application](webapp/parts.md): what answers a request, how a board gets onto the site, and how the video travels.

(url-map)=
- [The URLs of the web application](webapp/urls.md): what each URL does and what serves it, for each host name.

(deployment)=
- [What a deploy does to the web application](webapp/deploy.md): what is installed and written on the gateway, and what restarts.

(what-a-user-sees)=
- [The board page on welland and ps1](https://docs.fpgas.online/en/latest/user/boards/board-page.html): what a visitor sees, under User documentation.
