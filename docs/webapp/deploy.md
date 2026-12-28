---
type: explanation
owner: fpgas.online-site maintainers
reader: someone who deploys a site
review: 2027-01-12
---

# What a deploy does to the web application

This page explains what the `site` and `ttsite` roles of fpgas.online-infra install and write on the gateway, and what
restarts. The commands and the checks are on
[Deploying to a gateway](https://docs.fpgas.online/en/latest/setup/gateway/deploy.html). The programs named here are
explained on [The parts of the web application](parts.md).

## A merge is not a deploy

Merging a pull request changes no gateway. The code arrives when someone runs the playbook: the `site` role then
installs whatever `main` holds at that moment. No workflow in fpgas.online-site starts a deploy.

A merge in fpgas.online-poe, rpi-hwid or python-netgear-switch-library does not arrive that way. A gateway installs the
versions that the tests of this repository ran with, and only those: they are in `gateway-requirements.txt`, each package
at one version, fpgas.online-poe at one commit. The role takes the file and the site from the same commit.

## Taking a newer package

To bring a change in fpgas.online-poe to the gateways, after its merge there:

1. In a branch of this repository, run `uv lock --upgrade-package fpgas-online-poe`. For another package, give its name.
2. Run `uv run python scripts/gateway_requirements.py`. It writes `gateway-requirements.txt`.
3. Commit `uv.lock` and `gateway-requirements.txt`, and open a pull request. The tests now run with the new version, and
   fail when the two files do not agree.
4. Merge it, and run the playbook.

`uv lock --upgrade` takes the newest of every package instead.

To try a branch on a gateway without a merge, give the playbook a variable:

| Variable | Example | What it installs |
|---|---|---|
| `site_version` | `my-branch`, or a commit | That branch of this repository, and the packages in its `gateway-requirements.txt` |
| `site_poe_package_override` | `fpgas-online-poe @ git+https://github.com/fpgas-online/fpgas.online-poe.git@my-branch` | That branch of fpgas.online-poe instead of the commit in the file |

The packages that a poe branch needs must be in `gateway-requirements.txt` already, or the run stops at `pip check`.
The next run without the variable puts `main` and its file back.

## What can stop the run

These checks in the `site` role stop the run:

- `site_timezone` is missing, or names a time zone the gateway does not know.
- `site_place`, `site_place_short` or `site_contact_emails` is not of the form the pages need. Each may be left out.
- The commit has no `gateway-requirements.txt`, `pip check` finds a package that does not fit, or what is installed
  afterwards is not what the file says. The role never installs the newest version instead.
  When `pip check` fails, the venv has already been changed. The services are not restarted, and the next complete
  run puts it right.
- The two repositories do not fit. If fpgas.online-poe lacks the limits on switch ports that the site needs,
  `manage.py migrate` fails with `pibfpgas.E001`.

## What the `site` role installs

| What | Where | When |
|---|---|---|
| fpgas.online-site and every package in `gateway-requirements.txt` | `/srv/www/pib/venv` | each one that is missing, has another version or commit, or has a changed file; a package that the file does not name is removed |
| The same, where the gateway defines `switches`: for `fpgas-switch-setup`, the tool that sets up the switches | `/opt/fpgas-switch/venv` | the same |
| The project files, such as `settings.py` and `urls.py`, copied out of the installed package | `/srv/www/pib/pib/` | when they changed |
| `manage.py` | `/srv/www/pib/` | when it changed |
| The database tables, by `manage.py migrate` | `/srv/www/pib/db.sqlite3` | when there is a migration |
| The static files, by `manage.py collectstatic` | `/srv/www/static` | when they changed; old files stay |
| redis and nginx | Debian packages | once |
| One nginx file for each app, and the host's own | `/etc/nginx/includes/`, `/etc/nginx/sites-enabled/` | when they changed |
| The systemd units | `/etc/systemd/system/` | when they changed |
| The HTTPS certificate | `/etc/letsencrypt/` | once; certbot renews it ([Certificates and the web at welland](https://docs.fpgas.online/en/latest/setup/gateway/certificates.html)) |

The role puts no boards into the database: each Pi [registers itself](parts.md#how-a-board-gets-onto-the-site). The role
installs `fleet-consumer.service` where the gateway defines `fleet_broker`, and `switch-poller.service` where it also
defines `switches`.

## Where the settings live

`settings.py` comes from the package and is replaced, so an edit to it on the gateway is lost. At its end it reads
`local_settings.py`, which holds what belongs to this gateway.

The role creates `local_settings.py` once and then manages single lines in it. A line the role manages goes back to the
inventory's value on every run. Any other line stays, so a setting added by hand survives a deploy.

| Where | Settings | When |
|---|---|---|
| `/srv/www/pib/pib/local_settings.py`, from `site` | `DEBUG`, `SECRET_KEY`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `DOMAIN_NAME`, `PI_PW`, `STATIC_ROOT`, `MANAGEMENT_TIME_ZONE`, `UNDER_CONSTRUCTION`, `SITE_PLACE`, `SITE_PLACE_SHORT`, `SITE_CONTACT_EMAILS` | always |
| the same file, from `site` | `FLEET_MQTT`: the broker's address, the login of the gateway's own services (`username`, `password`), and the fleet consumer's client id. The switch poller reads it too | `fleet_broker` is true |
| `/etc/fpgas-mqtt/` | The gateway services' broker login, from `mqtt_credentials`: the password, made once and readable by root only, and the options files `mosquitto_pub` and `mosquitto_sub` read it from. The broker sends an anonymous client, as every Pi is, nothing, and takes from it only Pi records (issue 258) | `fleet_broker` is true |
| `/etc/fpgas-online-fleet-consumer-id` | The source of `FLEET_MQTT`'s client id: made once on the gateway, readable by root only, and never changed by the role. The consumer does not start without one (issue 258) | `fleet_broker` is true |
| `/srv/www/pib/pib/local_settings.py`, from `site` | `SWITCH_POLLER_SITE`, `SNMP_SWITCH_LEASE_RELEASE` | `fleet_broker` is true and `switches` is defined |
| `/srv/www/pib/pib/local_settings.py`, from `site` | `SNMP_SWITCH_OWED_ON_FINISHER`: `True` where the inventory's `site_snmp_switch_owed_on_finisher` says a Reset may leave its power-on to the switch poller, otherwise `False`. A value that is neither `true` nor `false`, or `true` on a host where the poller does not run, stops the run with an error that names the variable. That run writes none of `SWITCH_POLLER_SITE`, `SNMP_SWITCH_LEASE_RELEASE` and this line | `fleet_broker` is true and `switches` is defined |
| `/srv/www/pib/pib/local_settings.py`, from `site` | `FLEET_WATCHDOG_CONFIG`: where the fleet watchdog's own configuration file is. The site reads it to say whether a deploy is in progress, at `/fleet/deploy-hold.json`. Empty in `pib/settings.py`, and that page is then 404. | `switches` is defined; otherwise the line is taken out |
| the same file, from `ttsite` | `TTSITE_HOST`, `TTSITE_COMMANDER_VERSION`, `TTSITE_COMMANDER_LEGACY_VERSION`, `TTSITE_LIBRARY_BASE_URL` | `tt_boards` is defined |
| `/srv/www/pib/.secret_key` | The source of `SECRET_KEY`: made once on the gateway, and never changed by the role | always |
| `/etc/environment` | `FPGAS_NETCONSOLE_DIR` | always |
| `/etc/environment` | `FPGAS_SETUP_PORT` | `setup_port` is defined; otherwise the line is taken out |
| `/etc/environment` | The single switch's `SNMP_SWITCH_*` values | `switch.mpi_port` is defined |
| `/etc/fpgas/poe.env` | The switches and their SNMP communities, readable by root only | `switches` is defined |

## What the `ttsite` role adds

The `ttsite` role runs after `site`, on a gateway that defines `tt_boards`. It installs into the same Django project:

- It writes the catalogue to `/etc/fpgas-online/tt-boards.yaml` and loads it into the database. A board taken out of the
  inventory goes out of the database too.
- It writes the four `TTSITE_` settings above.
- It downloads the Commander and its older version for old board firmware, each at the version and SHA-256 the inventory
  names. They go under `/srv/www/static/tt-commander/`, with a directory for each version.
- It writes the nginx files for `tinytapeout.fpgas.online` and gets its certificate.

## What restarts

| Part | What a deploy does to it |
|---|---|
| gunicorn and daphne | Restarts them when a package, a project file or a setting changed |
| uvicorn | Restarts it with gunicorn. `uvicorn.service` runs the same project on port 8084, and nginx sends nothing there. |
| `fleet-consumer` and `switch-poller` | Restarts them when a package or one of their settings changed, where they are installed |
| nginx | Reloads it when one of its files changed: open connections and video go on. Restarts it when its Debian packages are installed. |
| nginx-rtmp | Restarts `nginx-rtmp.service`, the RTMP server, an nginx of its own, when its configuration, its unit or the nginx packages changed. It is never reloaded. The Pis send their camera streams again within seconds. |
| webssh | Restarts `wssh.service` when its unit changed. Open terminals close. |
| mediamtx | Restarts it when its version, its configuration or its unit changed |
| mosquitto | Restarts it when its configuration changed |
| redis | Does not restart it |

The restarts come late in the run, after most of the other web roles. Until then the old code serves pages, over a
database that `migrate` has already changed. If a later task fails first, the restarts do not happen. The old code then
stays in memory until the next complete run, which restarts them even if it finds nothing to install.

An edit by hand to `local_settings.py` takes effect only after a restart of gunicorn and daphne. Where they run,
`fleet-consumer` and `switch-poller` read the same file when they start.

A restart of daphne closes the status connection of every open page. The page connects again by itself.
