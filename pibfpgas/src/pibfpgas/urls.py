# pib/pibup/urls.py

from django.urls import path
from django.views.generic import RedirectView

from pibfpgas.views import home, one

urlpatterns = [
    path('', home, name='fpgas-index'),
    # once a page for the Tiny Tapeout board on port 21: every board has its own page, listed here (#188)
    path('tt.html', RedirectView.as_view(url='/fpgas/')),
    # a Pi's page is named by its registered hostname: pi-sw2-p46.html (pi9.html at a flat site)
    path('<str:hostname>.html', one),
]

