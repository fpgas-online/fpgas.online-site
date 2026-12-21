"""pib URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/4.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import include, path
from django.views.generic.base import RedirectView
from management.views.fpgas import deploy_hold_json, pis, registry_json
from management.views.machine import machine, machine_json

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', view=RedirectView.as_view(url="/fpgas/")),
    path('fpgas/', include('pibfpgas.urls')),
    path('snmp/', include('snmp_switch.urls')),
    path('pistat/', include('pistat.urls')),
    path('pibup/', include('pibup.urls')),
    # the Raspberry Pi dashboard is the fleet's front page (#94)
    path('fleet/', pis, name='fleet-list'),
    # the same hosts for programs; the page above may change its layout, this is the contract
    path('fleet/registry.json', registry_json, name='fleet-registry-json'),
    # whether a deploy is in progress, for programs (site issue 277)
    path('fleet/deploy-hold.json', deploy_hold_json, name='fleet-deploy-hold-json'),
    # each host's own page (#93), management's as the dashboard is; the fleet app keeps the label input download
    path('fleet/<str:serial>/', machine, name='fleet-detail'),
    # the same host for programs (the fpgas.online MCP); the page above may change its layout, this is the contract
    path('fleet/<str:serial>/machine.json', machine_json, name='fleet-machine-json'),
    path('fleet/', include('fleet.urls')),
    path('management/', include('management.urls')),
]
