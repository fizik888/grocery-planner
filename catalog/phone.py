import os
import ipaddress
import json
import subprocess
import time
from pathlib import Path
from .paths import DEVICES_FILE
import socket
import threading
from . import server as app
from waitress import serve


DEVICES = DEVICES_FILE
CLI = Path(os.environ["ProgramFiles"]) / "Tailscale" / "tailscale.exe"
lock = threading.Lock()
expires = 0
peers = {}
self_id = None


def identify(addr):
    global expires, peers, self_id
    try:
        ip = ipaddress.ip_address(addr)
        with lock:
            if time.monotonic() >= expires:
                status = json.loads(subprocess.check_output(
                    [CLI, "status", "--json"], timeout=5,
                    creationflags=subprocess.CREATE_NO_WINDOW))
                if status["BackendState"] != "Running":
                    return False
                self_id = status["Self"]["ID"]
                nodes = [status["Self"], *(status.get("Peer") or {}).values()]
                peers = {ipaddress.ip_address(a): n["ID"] for n in nodes
                         for a in n.get("TailscaleIPs") or []}
                expires = time.monotonic() + 10
            allowed = json.loads(DEVICES.read_text(encoding="utf-8-sig"))
            node = peers.get(ip)
            if not node:
                info = json.loads(subprocess.check_output(
                    [CLI, "whois", "--json", str(ip)], timeout=5,
                    creationflags=subprocess.CREATE_NO_WINDOW, stderr=subprocess.DEVNULL))
                node = info["Node"]["StableID"]
                peers[ip] = node
            if node and isinstance(allowed, dict):
                return node, node in allowed
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return False


def site(environ, start_response):
    if environ["SERVER_PORT"] == "5000":
        environ["silpo.local"] = True
    else:
        identity = (environ["REMOTE_ADDR"] == "127.0.0.1"
                    and environ.get("HTTP_X_FORWARDED_PROTO") == "https"
                    and identify(environ.get("HTTP_X_FORWARDED_FOR", "")))
        if not identity:
            start_response("403 Forbidden", [("Content-Type", "text/plain"), ("Cache-Control", "no-store")])
            return [b"Device not allowed"]
        node, owner = identity
        if owner:
            environ["silpo.allowed_device"] = True
            if node == self_id:
                environ["silpo.local"] = True
            else:
                environ["silpo.device"] = node
        else:
            environ["silpo.visitor"] = node
    return app.app(environ, start_response)


def guest_site(environ,start_response):
    environ["silpo.public"]=True
    return app.app(environ,start_response)


def main():
    app.init()
    listen = "127.0.0.1:5011"
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", 5000)) != 0:
            listen += " 127.0.0.1:5000"
            threading.Thread(target=app.update_on_start, daemon=True).start()
    # Only the loopback Serve proxy supplies the source address. Reject chains.
    threading.Thread(target=serve, args=(guest_site,), kwargs=dict(
        listen="127.0.0.1:5012",threads=4,max_request_body_size=65536,
        clear_untrusted_proxy_headers=True),daemon=True).start()
    serve(site, listen=listen, threads=6, clear_untrusted_proxy_headers=False)
