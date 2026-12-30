import os

from django.apps import AppConfig


class PistatConfig(AppConfig):
    name = "pistat"
    verbose_name = "Pi status"
    # Explicit path: same src/-layout namespace-package issue as the other apps (site issue 5) -- without it,
    # pistat/src/pistat/static and any management command would be invisible in the dev/test environment.
    # tests/test_app_paths.py holds every app of ours to this.
    path = os.path.dirname(os.path.abspath(__file__))
