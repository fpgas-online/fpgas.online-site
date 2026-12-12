# pib/pibup/urls.py

from django.urls import path
from django.views.generic import RedirectView

from pibfpgas.views import home, one

urlpatterns = [
    path('', home),
    # the page of the one Tiny Tapeout board there used to be: each has its own page, which the list links
    path('tt.html', RedirectView.as_view(url='/fpgas/')),
    # a Pi's page is named by its registered hostname: pi-sw2-p46.html (pi9.html at a flat site)
    path('<str:hostname>.html', one),
]

