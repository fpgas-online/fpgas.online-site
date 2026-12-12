# pistat - each board's status log

import json
import subprocess

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.http import Http404, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from pibfpgas.pis import offered_pi


@csrf_exempt
def ping(request, pi_name):

    # pi_name is the Pi's hostname (pi-sw2-p46, or pi9 at a flat site), which
    # is also its status log's group; its address derives from it. Anyone can
    # call this, so it only pings a Pi the board pages offer, never an
    # arbitrary address.
    pi = offered_pi(pi_name)
    if pi is None:
        raise Http404("no Pi of that name has checked in and passed its FPGA check this boot")
    pi_ip = pi.ip

    cmd = ["ping",
            "-c", "3",
            "-w", "5",
            pi_ip]

    proc = subprocess.Popen(cmd,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,stderr=subprocess.PIPE)

    layer = get_channel_layer()
    stdouts=[]
    while (line := proc.stdout.readline()) or (proc.poll() is None):
        line = line.decode().strip()
        async_to_sync(layer.group_send)(f"pistat_{pi_name}", {"type": "stat.message", "message": f"piview: {line}"})
        stdouts.append(line)

    d = {"stdouts": stdouts}

    response = HttpResponse(content_type="application/json")
    json.dump(d, response, indent=2)

    return response

