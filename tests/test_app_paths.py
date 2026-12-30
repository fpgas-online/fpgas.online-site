"""Every app of ours has its AppConfig.path in its own package, <app>/src/<app> (site issue 5).

With the repository root on sys.path (pytest's pythonpath, manage.py), the bare top-level <app>/ folder, which holds
only src/, is importable as a namespace package, and Django's guess of an app's path can land on it. Then the app's
templates, static files and management commands under <app>/src/<app>/ are not found, silently. Each app sets `path`
in its AppConfig for that reason. The apps are found at run time, so a new app of ours without one fails here."""

from pathlib import Path

from django.apps import apps

ROOT = Path(__file__).resolve().parents[1]


def where(config):
    """The files a config's module was found at: its file, or a namespace package's folders."""
    module = config.module
    places = [module.__file__] if getattr(module, "__file__", None) else list(getattr(module, "__path__", []))
    return [Path(place).resolve() for place in places]


def ours():
    """The apps whose module is in this checkout and not an installed package (a virtualenv inside the checkout
    holds those)."""
    return [config for config in apps.get_app_configs()
            if any(place.is_relative_to(ROOT) and "site-packages" not in place.parts for place in where(config))]


def test_the_check_finds_our_apps():
    names = {config.name for config in ours()}
    assert {"pibfpgas", "pistat", "ttsite"} <= names, names
    assert not {"django.contrib.admin", "daphne", "snmp_switch"} & names, names


def test_every_app_of_ours_has_its_path_in_its_own_package():
    """<app>/src/<app>, the package that holds the app's __init__.py, templates, static and commands."""
    wrong = {}
    for config in ours():
        package = ROOT / config.name / "src" / config.name
        if Path(config.path).resolve() != package.resolve() or not (package / "__init__.py").is_file():
            wrong[config.name] = config.path
    assert not wrong, f"AppConfig.path is not the app's package (set `path` in its apps.py): {wrong}"


def test_pistat_static_is_found():
    """What the wrong path cost: the board pages' /static/dcws.js was not found in the dev/test environment."""
    from django.contrib.staticfiles import finders

    assert finders.find("dcws.js"), "pistat/src/pistat/static/dcws.js not found by the static finders"
