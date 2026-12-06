"""Run only in a disposable Docker network namespace with NET_ADMIN."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import os
import json
from pathlib import Path
import socket
import subprocess
import sys
import threading

if os.environ.get("FQ_FIREWALL_TEST") != "isolated-container" or not Path("/.dockerenv").exists():
    raise SystemExit("Run in the disposable firewall test container, never on the deployment host")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


for port in (18080, 28080, 8080):
    server = HTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

policy = Path("/policy.nft").read_text().replace("__PREVIEW_UIDS__", "1005, 20000-21000")
Path("/tmp/preview.nft").write_text(policy)
subprocess.run(["bash", "/apply.sh", "/tmp/preview.nft"], check=True)
# Applying twice must atomically replace our table, without duplicate rules.
subprocess.run(["bash", "/apply.sh", "/tmp/preview.nft"], check=True)

probe = """
import errno,socket,sys
host,port,allowed=sys.argv[1],int(sys.argv[2]),sys.argv[3]=='yes'
try:
    with socket.create_connection((host,port),timeout=3):
        assert allowed, 'Unexpected connection allowed'
except OSError as error:
    if allowed: raise
    assert error.errno in (errno.EACCES,errno.EPERM,errno.EHOSTUNREACH), f'Expected firewall rejection, got {error}'
"""
def rejected_packets():
    rules = json.loads(subprocess.check_output(["nft", "-j", "list", "table", "inet", "franquiliza_preview"]))
    return sum(expression.get("counter", {}).get("packets", 0)
               for item in rules["nftables"] for expression in item.get("rule", {}).get("expr", []))

for uid, host, port, allowed in (
    (0, "127.0.0.1", 18080, "yes"),
    (1004, "127.0.0.1", 18080, "yes"),
    (1005, "127.0.0.1", 28080, "yes"),
    (1005, "127.0.0.1", 18080, "no"),
    (1005, "127.0.0.1", 8080, "no"),
    (20000, "127.0.0.1", 18080, "no"),
    (1005, "192.168.0.1", 443, "no"),
    (1005, "100.104.36.103", 443, "no"),
    (1005, "169.254.169.254", 80, "no"),
    (1005, "::1", 18080, "no"),
):
    before = rejected_packets()
    subprocess.run([sys.executable, "-c", probe, host, str(port), allowed], user=uid, check=True)
    if allowed == "no":
        assert rejected_packets() > before, f"Request to {host}:{port} did not hit a reject rule"

# DNS is necessary before package/registry/runner requests; test the host stub exception.
dns = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
dns.bind(("127.0.0.53", 53))
def answer_dns():
    data, address = dns.recvfrom(128)
    dns.sendto(data, address)
threading.Thread(target=answer_dns, daemon=True).start()
subprocess.run([sys.executable, "-c", "import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.settimeout(3); s.sendto(b'dns',('127.0.0.53',53)); assert s.recv(128)==b'dns'"], user=1005, check=True)

# Root resolves the target because the disposable container's DNS server differs
# from Ubuntu's host stub. The restricted user still performs the public TLS request.
address = socket.getaddrinfo("api.github.com", 443, socket.AF_INET)[0][4][0]
# Read the private bind mount before dropping privileges for the HTTPS request.
subprocess.run(
    [sys.executable, "-", address],
    input=Path("/public_https_probe.py").read_bytes(),
    user=1005,
    check=True,
)
print("Firewall smoke passed: private/host/sub-UID denial, preview origin, public HTTPS and local DNS")
